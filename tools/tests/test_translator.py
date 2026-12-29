#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""translator.py 单元测试"""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from subtitle_app.srt_utils import SubtitleBlock


def setUpModule():
    # 所有真实 translate_only 调用均隔离生产备份（包括单文件运行）。
    directory = tempfile.TemporaryDirectory(prefix="subtitle_test_backup_")
    unittest.addModuleCleanup(directory.cleanup)
    backup_patch = patch("subtitle_app.translator._BACKUP_DIR", Path(directory.name))
    backup_patch.start()
    unittest.addModuleCleanup(backup_patch.stop)


def _make_block(index=1, start=1.0, end=3.0, text="Hello world"):
    return SubtitleBlock(index=index, start=start, end=end, text=text)


def _make_srt(path: Path, blocks=None):
    """写入一个简单的 SRT 文件供测试"""
    if blocks is None:
        blocks = [_make_block(1, 1.0, 3.0, "Hello world"),
                  _make_block(2, 4.0, 6.0, "This is a test")]
    from subtitle_app.srt_utils import write_srt
    write_srt(path, blocks, [b.text for b in blocks])
    return path


class TestTranslateStage(unittest.TestCase):
    """translate_stage 入口函数"""

    def test_translate_stage_calls_translate_only(self):
        with tempfile.TemporaryDirectory() as d:
            # 准备一个 SRT 文件
            srt_path = Path(d) / "test.srt"
            _make_srt(srt_path)
            item = Path(d) / "test.mp4"
            item.write_text("dummy")

            result = {
                "source_srt": srt_path,
                "output_dir": Path(d),
                "item": item,
                "idx": 0, "total": 1,
                "detected_lang": "en",
                "_ffmpeg": "ffmpeg.exe",
            }
            opts = {"work_dir": d, "language": "en"}

            posts = []
            with patch("subtitle_app.translator.translate_only") as mock_to:
                from subtitle_app.translator import translate_stage
                translate_stage(result, opts, posts.append)

            # 验证 post 调用了 status
            self.assertEqual(len(posts), 1)
            self.assertEqual(posts[0]["type"], "translate_status")
            self.assertEqual(posts[0]["file"], "test.mp4")

            # 验证 translate_only 被调用
            mock_to.assert_called_once()
            args, kwargs = mock_to.call_args
            self.assertEqual(args[0], srt_path)  # source_srt
            self.assertEqual(args[1], Path(d))   # output_dir
            self.assertEqual(args[2], item)      # item
            self.assertEqual(args[3], 0)         # idx
            self.assertEqual(args[4], 1)         # total
            # opts 合并了 _detected_lang 和 _ffmpeg
            merged_opts = args[5]
            self.assertEqual(merged_opts["language"], "en")
            self.assertEqual(merged_opts["_detected_lang"], "en")
            self.assertEqual(merged_opts["_ffmpeg"], "ffmpeg.exe")


class TestEmbedCancellation(unittest.TestCase):
    def setUp(self):
        from subtitle_app.pipeline import SubtitleWorker
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = _make_srt(self.root / "movie.en.srt")
        self.media = self.root / "movie.mp4"
        self.media.write_bytes(b"original video")
        self.worker = SubtitleWorker()
        self.opts = {"work_dir": str(self.root), "language": "en", "translate_enabled": False,
                     "_ffmpeg": "mock-ffmpeg", "pause_before_embed": True,
                     "_is_stopped": lambda: self.worker.stop_requested}
        self.posts = []

    def run_translation(self, post=None):
        from subtitle_app.translator import translate_only
        translate_only(self.source, self.root, self.media, 1, 1, self.opts, post or self.posts.append)

    def assert_cancelled_files_preserved(self, embed):
        embed.assert_not_called()
        self.assertEqual(self.media.read_bytes(), b"original video")
        self.assertTrue(self.source.exists())
        self.assertFalse((self.root / "movie.srt").exists())
        self.assertFalse(any(e["type"] == "output_path" for e in self.posts))
        from subtitle_app.srt_utils import IGNORE_FILE
        self.assertFalse((self.root / IGNORE_FILE).exists())

    def test_worker_stop_interrupts_pending_confirmation(self):
        from subtitle_app.translator import PauseResponse
        entered = threading.Event()
        response = PauseResponse()
        errors = []
        def post(event):
            self.posts.append(event)
            if event["type"] == "pause_before_embed":
                entered.set()
        def run():
            try:
                self.run_translation(post)
            except Exception as exc:
                errors.append(exc)
        with patch("subtitle_app.translator.PauseResponse", return_value=response), \
                patch("subtitle_app.translator.embed_subtitles_to_video") as embed:
            self.worker.thread = threading.Thread(target=run, daemon=True)
            self.worker.thread.start()
            try:
                self.assertTrue(entered.wait(2))
                self.worker.stop()
                self.worker.thread.join(timeout=1)
                self.assertFalse(self.worker.thread.is_alive())
                self.assertEqual(errors, [])
                self.assertTrue(response.cancelled)
                self.assertTrue(response.event.is_set())
                self.assert_cancelled_files_preserved(embed)
            finally:
                self.worker.stop_requested = True
                response.event.set()
                self.worker.thread.join(timeout=2)

    def test_stop_wins_over_simultaneous_confirmation_and_timeout(self):
        from subtitle_app.translator import PauseResponse
        for confirmed in (False, True):
            with self.subTest(confirmed=confirmed):
                self.worker.stop_requested = False
                response = PauseResponse()
                response.event = MagicMock()
                def wait(timeout):
                    self.assertLessEqual(timeout, 0.2)
                    self.worker.stop_requested = True
                    return confirmed
                response.event.wait.side_effect = wait
                with patch("subtitle_app.translator.PauseResponse", return_value=response), \
                        patch("subtitle_app.translator.embed_subtitles_to_video") as embed:
                    self.run_translation()
                    self.assertTrue(response.cancelled)
                    self.assert_cancelled_files_preserved(embed)

    def test_confirmation_skip_and_timeout_keep_existing_behavior(self):
        from subtitle_app.translator import PauseResponse
        for action in ("embed", "skip", "timeout"):
            with self.subTest(action=action):
                response = PauseResponse()
                response.event = MagicMock()
                response.event.wait.return_value = action != "timeout"
                if action == "skip":
                    response.action = "skip"
                with patch("subtitle_app.translator.PauseResponse", return_value=response), \
                        patch("subtitle_app.translator.time.monotonic", side_effect=[0, 3600]), \
                        patch("subtitle_app.translator.embed_subtitles_to_video", return_value=(None, False)) as embed:
                    self.run_translation()
                    self.assertEqual(embed.call_count, 0 if action == "skip" else 1)
                self.assertFalse(response.cancelled)
                self.assertTrue((self.root / "movie.srt").exists())
                self.assertEqual(self.media.read_bytes(), b"original video")

    def test_failed_embed_keeps_confirmed_edits(self):
        edited = "1\n00:00:01,000 --> 00:00:02,000\nedited\n"
        existing = self.root / "movie.pause_modified.srt"
        existing.write_text("existing")

        def confirm(event):
            if event["type"] == "pause_before_embed":
                event["response"].modified_text = edited
                event["response"].event.set()

        with patch("subtitle_app.translator.embed_subtitles_to_video", return_value=(None, False)), \
                patch("subtitle_app.translator._BACKUP_DIR", self.root / "backup"):
            self.run_translation(confirm)
        self.assertEqual((self.root / "movie.srt").read_text(), edited)
        self.assertEqual((self.root / "backup/movie.edited.srt").read_text(), edited)
        self.assertEqual(existing.read_text(), "existing")
        self.assertTrue(self.media.exists())

    def test_skip_embeds_nothing_but_publishes_edits_and_refreshes_preview(self):
        edited = "1\n00:00:01,000 --> 00:00:02,000\nEdited.\n"

        def post(event):
            self.posts.append(event)
            if event["type"] == "pause_before_embed":
                event["response"].action = "skip"
                event["response"].modified_text = edited
                event["response"].event.set()

        with patch("subtitle_app.translator.embed_subtitles_to_video") as embed:
            self.run_translation(post)
        embed.assert_not_called()
        self.assertEqual((self.root / "movie.srt").read_text(encoding="utf-8"), edited)
        self.assertEqual([e["message"] for e in self.posts if e["type"] == "preview"][-1], edited)
        self.assertTrue(self.media.exists())

    def test_changed_inputs_and_disappearing_mkv_prevent_cleanup_and_completion(self):
        for mode in ("subtitle", "media", "output", "cleanup"):
            with self.subTest(mode=mode):
                self.opts["pause_before_embed"] = False
                self.posts.clear()
                mkv = self.root / "movie.mkv"
                mkv.write_bytes(b"verified output")

                def post(event):
                    self.posts.append(event)
                    if mode == "subtitle" and event["type"] == "preview":
                        self.source.write_bytes(b"new edited subtitle")
                    if event["type"] == "output_path":
                        if mode == "media":
                            self.media.write_bytes(b"new original")
                        if mode == "output":
                            mkv.unlink()
                    if mode == "cleanup" and "翻译临时字幕已删除" in event.get("message", ""):
                        mkv.write_bytes(b"replaced")

                with patch("subtitle_app.translator.embed_subtitles_to_video", return_value=(mkv, True)), \
                        self.assertRaisesRegex((RuntimeError, OSError), "停止清理"):
                    self.run_translation(post)
                self.assertTrue(self.media.exists())
                self.assertTrue(self.source.exists())
                self.assertFalse(any(e["type"] == "file_completed" for e in self.posts))
                if mode == "subtitle":
                    self.assertEqual(self.source.read_bytes(), b"new edited subtitle")
                    _make_srt(self.source)
                if mode == "media":
                    self.assertEqual(self.media.read_bytes(), b"new original")

    def test_changed_output_at_post_embed_checkpoint_keeps_all_sources(self):
        from subtitle_app.srt_utils import IGNORE_FILE

        self.opts["pause_before_embed"] = False
        for changed in ("video", "subtitle"):
            with self.subTest(changed=changed):
                _make_srt(self.source)
                self.media.write_bytes(b"original video")
                self.posts.clear()
                mkv = self.root / "movie.mkv"
                changed_path = None
                swapped = False

                def embed(video, subtitle, *args, **kwargs):
                    nonlocal changed_path
                    mkv.write_bytes(b"verified")
                    changed_path = mkv if changed == "video" else subtitle
                    return mkv, True

                def checkpoint():
                    nonlocal swapped
                    if changed_path and not swapped:
                        changed_path.write_bytes(b"new external edits")
                        swapped = True
                    return False

                self.opts["_is_stopped"] = checkpoint
                with patch("subtitle_app.translator.embed_subtitles_to_video", side_effect=embed), \
                        self.assertRaisesRegex(RuntimeError, "停止清理"):
                    self.run_translation()
                self.assertEqual(changed_path.read_bytes(), b"new external edits")
                self.assertTrue(self.source.exists())
                self.assertEqual(self.media.read_bytes(), b"original video")
                self.assertFalse((self.root / IGNORE_FILE).exists())
                self.assertFalse(any(e["type"] in {"file_completed", "output_path"} for e in self.posts))

    def test_subtitle_input_embeds_only_with_verified_output_and_backups(self):
        from subtitle_app.translator import translate_only
        from subtitle_app.srt_utils import IGNORE_FILE, load_json
        for trusted in (False, True):
            with self.subTest(trusted=trusted), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                source = _make_srt(root / "clip.en.srt")
                video = root / "clip.mp4"
                video.write_bytes(b"source")
                output = root / "clip.mkv"

                def write_mkv(*args, **kwargs):
                    output.write_bytes(b"output")
                    return output, trusted

                opts = {"work_dir": d, "language": "en", "translate_enabled": False, "_ffmpeg": "mock"}
                events = []
                with patch("subtitle_app.translator.embed_subtitles_to_video",
                           side_effect=write_mkv) as embed:
                    translate_only(source, root, source, 1, 1, opts, events.append)
                embed.assert_called_once()
                self.assertEqual(embed.call_args.args[0], video)
                self.assertEqual(output.read_bytes(), b"output")
                self.assertEqual(video.exists(), not trusted)
                saved = Path(next(e["path"] for e in events if e["type"] == "output_path"))
                self.assertEqual(saved, output if trusted else source)
                self.assertTrue(saved.is_file())
                self.assertEqual(load_json(root / IGNORE_FILE)["outputs"][str(source)]["path"], str(saved))

    def test_stop_during_embed_or_before_cleanup_preserves_sources(self):
        for stop_at in ("embed", "output", "cleanup"):
            with self.subTest(stop_at=stop_at):
                self.worker.stop_requested = False
                self.posts.clear()
                self.opts["pause_before_embed"] = False
                mkv = self.root / "movie.mkv"
                mkv.write_bytes(b"trusted test output")
                def embed(*args, **kwargs):
                    if stop_at == "embed":
                        self.worker.stop_requested = True
                    return mkv, True
                def post(event):
                    self.posts.append(event)
                    if stop_at == "output" and event["type"] == "output_path":
                        self.worker.stop_requested = True
                    if stop_at == "cleanup" and "翻译临时字幕已删除" in event.get("message", ""):
                        self.worker.stop_requested = True
                with patch("subtitle_app.translator.embed_subtitles_to_video", side_effect=embed):
                    self.run_translation(post)
                self.assertTrue(self.worker.stop_requested)
                self.assertEqual(self.media.read_bytes(), b"original video")
                self.assertTrue(self.source.exists())
                from subtitle_app.srt_utils import IGNORE_FILE
                self.assertFalse((self.root / IGNORE_FILE).exists())


class TestTranslateOnlyEarlyReturn(unittest.TestCase):
    """translate_only 的早期返回路径"""

    def test_early_returns(self):
        """两个 is_stopped 检查点：translate 前直接返回 / parse 后返回"""
        from subtitle_app.translator import translate_only
        # 第一个检查点为真 → 直接返回，无 post
        with tempfile.TemporaryDirectory() as d:
            srt_path = Path(d) / "test.srt"
            _make_srt(srt_path)
            item = Path(d) / "test.mp4"
            item.write_text("dummy")
            opts = {"work_dir": d, "language": "en", "translate_enabled": False,
                    "_is_stopped": MagicMock(return_value=True)}
            posts = []
            translate_only(srt_path, Path(d), item, 0, 1, opts, posts.append)
            self.assertEqual(len(posts), 0)
        # 第一个为假、parse 后第二个为真 → 只有 log
        with tempfile.TemporaryDirectory() as d:
            srt_path = Path(d) / "test.srt"
            _make_srt(srt_path)
            item = Path(d) / "test.mp4"
            item.write_text("dummy")
            opts = {"work_dir": d, "language": "en", "translate_enabled": False,
                    "_is_stopped": MagicMock(side_effect=[False, True])}
            posts = []
            translate_only(srt_path, Path(d), item, 0, 1, opts, posts.append)
            self.assertGreater(len(posts), 0)
            self.assertEqual(posts[0]["type"], "log")


class TestTranslateOnlyPassthrough(unittest.TestCase):
    """translate_only 不翻译（翻译禁用）"""

    @patch("subtitle_app.translator._prune_backups")
    def test_backup_retention_uses_task_snapshot(self, prune_backups):
        """备份份数来自任务参数，而非运行中可变化的全局配置。"""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            srt_path = _make_srt(d / "test.srt")
            item = d / "test.mp3"
            item.write_text("dummy")

            from subtitle_app.translator import translate_only
            translate_only(srt_path, d, item, 0, 1, {
                "work_dir": str(d), "language": "en", "translate_enabled": False,
                "backup_max_files": 7,
            }, lambda event: None)

            self.assertEqual(prune_backups.call_count, 2)
            self.assertTrue(all(call.args[1] == 7 for call in prune_backups.call_args_list))


class TestTranslateOnlyWithTranslation(unittest.TestCase):
    """translate_only 翻译路径"""

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.d = Path(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()

    def _run(self, srt_texts=None, detected_lang="en", translation_only=False,
             is_chinese_source=False, mkv_ok=None):
        """辅助：执行 translate_only 并返回 posts"""
        srt_path = self.d / "test.srt"
        blocks = [SubtitleBlock(index=i + 1, start=float(i * 3), end=float(i * 3 + 2),
                                text=t) for i, t in enumerate(srt_texts or ["Hello world", "Test"])]
        from subtitle_app.srt_utils import write_srt
        write_srt(srt_path, blocks, [b.text for b in blocks])

        item = self.d / "test.mp4"
        item.write_text("dummy")

        language = "zh" if is_chinese_source else "en"
        opts = {
            "work_dir": str(self.d),
            "language": language,
            "translate_enabled": True,
            "translation_only": translation_only,
            "_detected_lang": detected_lang,
            "_ffmpeg": "ffmpeg.exe" if mkv_ok is not None else None,
            "_is_stopped": lambda: False,
        }
        posts = []

        mocks = {
            "TranslationClient": MagicMock(),
            "embed_subtitles_to_video": MagicMock(return_value=(None, False)),
            # 本地翻译路径会探测/拉起 llama-server，测试中一律视为已就绪
            "ensure_running": MagicMock(return_value=(True, "ok", False)),
        }

        def mock_client_side_effect(*args, **kwargs):
            from subtitle_app.translation import TranslationClient
            real = TranslationClient(*args, **kwargs)
            real._translate_batch = MagicMock(side_effect=lambda texts, *_: [
                {"id": i, "zh": f"{text}（中文）"} for i, text in enumerate(texts, 1)])
            real._call_api_single_plain = MagicMock(side_effect=AssertionError("意外的单句请求"))
            client = MagicMock(wraps=real)
            mocks["client"] = client
            return client

        mocks["TranslationClient"].side_effect = mock_client_side_effect

        if mkv_ok:
            mocks["embed_subtitles_to_video"] = MagicMock(
                return_value=(self.d / "test.mkv", True))

        with patch.multiple(
            "subtitle_app.translator",
            TranslationClient=mocks["TranslationClient"],
            embed_subtitles_to_video=mocks["embed_subtitles_to_video"],
            ensure_running=mocks["ensure_running"],
        ):
            from subtitle_app.translator import translate_only
            translate_only(
                srt_path, self.d, item, 0, 1, opts, posts.append,
            )

        return posts, mocks

    def test_chinese_to_foreign_keeps_source_only_in_bilingual_output(self):
        from subtitle_app.translator import translate_only
        from subtitle_app.srt_utils import parse_srt

        for lang, text in (("en", "Hello"), ("ja", "今日は")):
            for only in (False, True):
                with self.subTest(lang=lang, only=only), tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    audio = root / "sample.wav"
                    audio.touch()
                    source = _make_srt(root / "sample.zh.srt", [_make_block(text="你好")])
                    opts = dict(work_dir=folder, language="zh", target_lang=lang, translation_only=only)
                    with patch("subtitle_app.translator._translate_cues", return_value=([text], set(), 0)), \
                            patch("subtitle_app.translator.to_simplified") as simplify:
                        translate_only(source, root, audio, 1, 1, opts, [].append)
                    simplify.assert_not_called()
                    block, = parse_srt(audio.with_suffix(".srt"))
                    self.assertEqual(block.text, text if only else "你好\n" + text)
                    self.assertEqual(block.timing, parse_srt(source)[0].timing)

    def test_chinese_conversion_skips_model_and_writes_once(self):
        """无需翻译时，不启动模型，简体转换完成后只写一次临时字幕。"""
        from subtitle_app.srt_utils import write_srt
        with patch("subtitle_app.translator.write_srt", wraps=write_srt) as writer, \
                patch("subtitle_app.translator.to_simplified", return_value="汉字"):
            posts, mocks = self._run(srt_texts=["漢字"], detected_lang="zh",
                                     is_chinese_source=True)
        mocks["ensure_running"].assert_not_called()
        mocks["client"].translate_blocks.assert_not_called()
        self.assertEqual(writer.call_count, 1)
        output = next(p["path"] for p in posts if p["type"] == "output_path")
        self.assertIn("汉字", Path(output).read_text(encoding="utf-8"))

    def test_fully_resolved_subtitles_do_not_require_service(self):
        from subtitle_app.srt_utils import parse_srt, save_json, sentence_cache_key
        from subtitle_app.local_service import local_model_name
        from subtitle_app.translator import translate_only

        for mode in ("cache", "checkpoint", "glossary"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                source = _make_srt(root / "test.en.srt", [_make_block(text="Alice")])
                opts = {"work_dir": d, "language": "en", "translation_only": True}
                state = root / "test.en.translate_state.json"
                if mode == "cache":
                    key = sentence_cache_key("Alice", local_model_name(), False)
                    save_json(root / "cache/.subtitle_translation_cache.json", {key: "爱丽丝"})
                elif mode == "checkpoint":
                    save_json(state, {"model": "hy-mt3", "target_lang": "zh", "originals": {"0": "Alice"},
                                      "done": {"0": "爱丽丝"}})
                else:
                    opts["name_glossaries"] = {"zh": {"Alice": "爱丽丝"}}
                events = []
                with patch("subtitle_app.translator.ensure_running", return_value=(False, "不可用", False)) as service, \
                        patch("subtitle_app.translation.TranslationClient._translate_batch") as request:
                    translate_only(source, root, root / "test.mp3", 1, 1, opts, events.append)
                service.assert_not_called()
                request.assert_not_called()
                self.assertEqual(parse_srt(root / "test.srt")[0].text, "爱丽丝")
                self.assertEqual(events[-1]["type"], "file_completed")
                self.assertFalse(state.exists())

    def test_resume_after_crash_combines_checkpoint_and_delta_without_service(self):
        from subtitle_app.checkpoints import CheckpointJournal
        from subtitle_app.srt_utils import parse_srt, save_json
        from subtitle_app.translator import translate_only

        source = _make_srt(self.d / "test.en.srt")
        state = self.d / "test.en.translate_state.json"
        save_json(state, {"model": "hy-mt3", "target_lang": "zh",
                          "originals": {"0": "Hello world", "1": "This is a test"},
                          "done": {"0": "你好，世界"}})
        journal = CheckpointJournal(state)
        journal.start()
        journal.append({"done": {"1": "这是一项测试"}})
        self.assertTrue(journal.path.is_file())
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["done"], {"0": "你好，世界"})

        events = []
        opts = {"work_dir": str(self.d), "language": "en", "translation_only": True}
        with patch("subtitle_app.translator.ensure_running", return_value=(False, "不可用", False)) as service, \
                patch("subtitle_app.translation.TranslationClient._translate_batch") as request:
            translate_only(source, self.d, self.d / "test.mp3", 1, 1, opts, events.append)

        service.assert_not_called()
        request.assert_not_called()
        self.assertEqual([block.text for block in parse_srt(self.d / "test.srt")],
                         ["你好，世界", "这是一项测试"])
        self.assertEqual(events[-1]["type"], "file_completed")
        self.assertFalse(state.exists())
        self.assertFalse(journal.path.exists())

    def test_stop_while_loading_service_preserves_source(self):
        from subtitle_app.translator import translate_only
        source = _make_srt(self.d / "movie.en.srt")
        original = source.read_bytes()
        stopped = threading.Event()
        opts = {"work_dir": str(self.d), "language": "en", "_stop_requested": stopped.is_set}
        events = []

        def loading(stop_check, on_progress):
            self.assertFalse(stop_check())
            stopped.set()
            self.assertTrue(stop_check())
            return False, "已取消加载", False

        with patch("subtitle_app.translator.ensure_running", side_effect=loading) as service, \
                patch("subtitle_app.translation.TranslationClient._translate_batch") as batch:
            translate_only(source, self.d, self.d / "movie.mp4", 1, 1, opts, events.append)
        service.assert_called_once()
        batch.assert_not_called()
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse(any(e["type"] in {"file_completed", "output_path", "error"} for e in events))

    def test_aborted_translation_preserves_source_and_resumes(self):
        from subtitle_app.translator import translate_only
        from subtitle_app.checkpoints import CheckpointJournal
        from subtitle_app.translation import IncompleteTranslation
        from subtitle_app.srt_utils import write_srt, parse_srt

        for translation_only, collision in ((False, False), (True, False), (True, True)):
            with self.subTest(translation_only=translation_only, collision=collision), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                source = root / "test.en.srt"
                blocks = [SubtitleBlock(1, 0, 1, "Hello"), SubtitleBlock(2, 1, 2, "World")]
                write_srt(source, blocks, [b.text for b in blocks])
                original = source.read_bytes()
                transcript = root / "test.en.partial.srt"
                write_srt(transcript, blocks[:1], ["Edited transcript"])
                original_snapshot = transcript.read_bytes()
                if collision:
                    journal = CheckpointJournal(transcript)
                    journal.start()
                    journal.append({"count": 1, "tail_ms": 1000, "segments": [[1000, 2000, "More"]]})
                    saved = (transcript.read_bytes(), journal.path.read_bytes())
                video = root / "test.mp4"
                video.write_bytes(b"original")
                events = []
                bump = MagicMock()
                opts = {"work_dir": d, "language": "en", "_ffmpeg": "ffmpeg",
                        "translation_only": translation_only, "_bump_translated": bump}

                def translate(client, blocks, source_lang, is_bilingual, state_path,
                              stop_check=None, fallback_indexes=None, on_preview=None, sentence_pairs=None):
                    from subtitle_app.srt_utils import save_json
                    save_json(state_path, {
                        "model": "hy-mt3", "target_lang": "zh", "name_glossary": "",
                        "done": {"0": "你好"}, "originals": {"0": "Hello", "1": "World"},
                    })
                    raise IncompleteTranslation(["你好", "World"], 1)

                with patch("subtitle_app.translator.ensure_running", return_value=(True, "ok", False)), \
                        patch("subtitle_app.translator.embed_subtitles_to_video") as embed, \
                        patch("subtitle_app.translation.TranslationClient.translate_blocks", translate):
                    with self.assertRaises(IncompleteTranslation):
                        translate_only(source, root, video, 0, 1, opts, events.append)
                    embed.assert_not_called()
                self.assertEqual(source.read_bytes(), original)
                self.assertEqual(video.read_bytes(), b"original")
                bump.assert_not_called()
                self.assertFalse((root / "cache" / ".subtitle_ignore.json").exists())
                self.assertFalse(any(e.get("percent") == 100 for e in events))
                state = root / "test.en.translate_state.json"
                self.assertTrue(state.exists())
                partial = Path(next(e["path"] for e in events if e["type"] == "output_path"))
                self.assertTrue(partial.name.endswith(".translated.partial.srt"))
                self.assertEqual(transcript.read_bytes(), original_snapshot)
                preview = next(e for e in events if e.get("partial"))
                self.assertEqual(Path(preview["source_path"]), partial)
                self.assertEqual(preview["message"], partial.read_text(encoding="utf-8-sig"))
                if collision:
                    self.assertNotEqual(partial, transcript)
                    self.assertEqual((transcript.read_bytes(), journal.path.read_bytes()), saved)
                self.assertEqual(len(parse_srt(partial)), 2)
                self.assertIn("你好", partial.read_text(encoding="utf-8"))

                opts["_ffmpeg"] = None
                with patch("subtitle_app.translator.ensure_running", return_value=(True, "ok", False)), \
                        patch("subtitle_app.translation.TranslationClient._translate_batch",
                              return_value=[{"id": 1, "zh": "世界"}]) as retry:
                    translate_only(source, root, video, 0, 1, opts, events.append)
                self.assertEqual(retry.call_args.args[0], ["World"])
                self.assertFalse(state.exists())
                self.assertEqual(transcript.read_bytes(), original_snapshot)
                self.assertTrue(partial.exists())
                if collision:
                    self.assertEqual((transcript.read_bytes(), journal.path.read_bytes()), saved)
                bump.assert_called_once()
                self.assertIn("世界", (root / "test.srt").read_text(encoding="utf-8"))

    def test_partial_translation_continues_video_embedding(self):
        from subtitle_app.translator import translate_only
        from subtitle_app.srt_utils import write_srt, parse_srt, split_srt_blocks

        for translation_only in (False, True):
            with self.subTest(translation_only=translation_only), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                source = root / "test.en.srt"
                blocks = [SubtitleBlock(1, 0, 1, "Hello"), SubtitleBlock(2, 1, 2, "World")]
                write_srt(source, blocks, [b.text for b in blocks])
                video = root / "test.mp4"
                video.write_bytes(b"original")
                events = []
                bump = MagicMock()
                opts = {"work_dir": d, "language": "en", "_ffmpeg": "ffmpeg",
                        "translation_only": translation_only, "_bump_translated": bump}

                def translate(client, texts, context="", depth=0):
                    return [{"id": i + 1, "zh": "你好，欢迎来到这里。我们很高兴见到你，希望你在这里一切顺利。" if t == "Hello" else t}
                            for i, t in enumerate(texts)]

                def embed(video_path, subtitle_path, *args, **kwargs):
                    texts = [b.text for b in parse_srt(subtitle_path)]
                    self.assertTrue(any("你好" in t for t in texts))
                    self.assertEqual(texts[-1], "World")
                    self.assertFalse(any("World\nWorld" in t for t in texts))
                    output = root / "test.mkv"
                    output.write_bytes(b"merged")
                    return output, True

                with patch("subtitle_app.translator.ensure_running", return_value=(True, "ok", False)), \
                        patch("subtitle_app.translator.embed_subtitles_to_video", side_effect=embed) as mux, \
                        patch("subtitle_app.translation.TranslationClient._translate_batch", translate), \
                        patch("subtitle_app.translation.TranslationClient._call_api_single_plain",
                              return_value=[{"id": 1, "zh": "World"}]):
                    translate_only(source, root, video, 0, 1, opts, events.append)
                mux.assert_called_once()
                bump.assert_called_once()
                self.assertTrue((root / "test.mkv").exists())
                self.assertFalse((root / "test.en.translate_state.json").exists())
                self.assertTrue(any(e.get("level") == "WARNING" and "1/2" in e.get("message", "")
                                    and "保留原文" in e["message"] for e in events))
                self.assertTrue(any(e.get("percent") == 100 and "1 句保留原文" in e.get("detail", "")
                                    for e in events))
                preview = next(event for event in events if event["type"] == "preview")
                preview_blocks = split_srt_blocks(preview["message"])
                self.assertEqual(preview["fallback_rows"], [len(preview_blocks) - 1])
                self.assertEqual(preview_blocks[-1].splitlines()[2:], ["World"])

    def test_preview_shows_completed_batches_before_final_output(self):
        from subtitle_app.srt_utils import PREVIEW_BLOCK_LIMIT, parse_srt_text
        from subtitle_app.translator import translate_only

        source_texts = ["Hello", "已有中文"] + ["World"] * (PREVIEW_BLOCK_LIMIT - 1)
        blocks = [_make_block(i + 1, i, i + 1, text) for i, text in enumerate(source_texts)]
        source = _make_srt(self.d / "live.en.srt", blocks)
        item = self.d / "live.wav"
        events = []
        first_preview = threading.Event()

        def post(event):
            events.append(event)
            if event["type"] == "translation_preview" and "你好" in event["message"]:
                first_preview.set()

        def translate(client, texts, context="", depth=0):
            if texts == ["Hello"]:
                return [{"id": 1, "zh": "你好"}]
            self.assertEqual(texts, ["World"])
            self.assertTrue(first_preview.wait(5), "首批译文应在下一批返回前进入预览")
            return [{"id": 1, "zh": "世界"}]

        opts = {"work_dir": str(self.d), "language": "en", "translation_batch_size": 1}
        with patch("subtitle_app.translator.ensure_running", return_value=(True, "ok", False)), \
                patch("subtitle_app.translation.TranslationClient._translate_batch", translate):
            translate_only(source, self.d, item, 1, 1, opts, post)

        live = [event for event in events if event["type"] == "translation_preview"]
        self.assertEqual(len(live), 3)
        self.assertTrue(all(event["file"] == str(item) for event in live))
        previews = [parse_srt_text(event["message"]) for event in live]
        self.assertTrue(all(len(rows) == PREVIEW_BLOCK_LIMIT for rows in previews))
        self.assertEqual([block.text for block in previews[0][:3]], source_texts[:3])
        self.assertEqual([block.text for block in previews[1][:3]], ["Hello\n你好", "已有中文", "World"])
        self.assertEqual(previews[2][-1].text, "World\n世界")
        final = next(event for event in events if event["type"] == "preview")
        self.assertTrue(final["paired_preview"])
        self.assertEqual(len(parse_srt_text(final["message"])), len(source_texts))

    def test_translate_output_modes(self):
        """双语/纯译文写入对应内容；预览译文列不重复原文。"""
        from subtitle_app.srt_utils import parse_srt
        for translation_only in (False, True):
            with self.subTest(translation_only=translation_only):
                posts, mocks = self._run(srt_texts=["Helloooo", "World"],
                                         translation_only=translation_only)
                mocks["ensure_running"].assert_called_once()
                sent_blocks = mocks["client"].translate_blocks.call_args.args[0]
                self.assertEqual(sent_blocks[0].text, "Hello")
                preview = next(p["message"] for p in posts if p["type"] == "preview")
                self.assertEqual(preview.splitlines()[:4], [
                    "1", "00:00:00,000 --> 00:00:02,000", "Hello", "Hello（中文）"])
                output = next(p["path"] for p in posts if p["type"] == "output_path")
                expected = [f"{src}（中文）" if translation_only else f"{src}\n{src}（中文）"
                            for src in ("Hello", "World")]
                self.assertEqual([b.text for b in parse_srt(Path(output))], expected)

    def test_long_bilingual_preview_matches_split_output(self):
        from subtitle_app.srt_utils import parse_srt, parse_srt_text

        source = "あ、" * 23
        posts, _ = self._run(srt_texts=[source], detected_lang="ja")
        output = next(p["path"] for p in posts if p["type"] == "output_path")
        subtitles = parse_srt(Path(output))
        preview = parse_srt_text(next(p["message"] for p in posts if p["type"] == "preview"))
        self.assertGreater(len(subtitles), 1)
        self.assertEqual(subtitles, preview)
        self.assertEqual(subtitles[0].start, 0.0)
        self.assertEqual(subtitles[-1].end, 2.0)
        for previous, following in zip(subtitles, subtitles[1:]):
            self.assertEqual(previous.end, following.start)
        for block in subtitles:
            self.assertEqual(len(block.text.splitlines()), 2)
            self.assertTrue(all(len(line) <= 25 for line in block.text.splitlines()))

    def test_sentence_alignment_survives_filtered_rows_cache_and_resume(self):
        from subtitle_app.srt_utils import parse_srt, parse_srt_text, save_json
        from subtitle_app.translator import translate_only

        sentences = ["Please remember to bring your notebook.", "Our train leaves at nine in the morning."]
        # 第二句译文故意没有句号，验证切分依赖真实翻译单元。
        translations = ["请记得带上你的笔记本。", "我们的火车上午九点出发"]
        opts = {"work_dir": str(self.d), "language": "en"}
        for mode in ("new", "cache", "resume"):
            with self.subTest(mode=mode):
                source = self.d / f"{mode}.en.srt"
                source.write_text("1\n00:00:00,000 --> 00:00:01,000\n已有中文\n\n"
                                  "2\n00:00:01,000 --> 00:00:07,000\n" + " ".join(sentences), encoding="utf-8")
                if mode == "resume":
                    opts["work_dir"] = str(self.d / "empty")
                    save_json(source.with_suffix(".translate_state.json"), {
                        "model": "hy-mt3", "target_lang": "zh", "originals": dict(enumerate(sentences)),
                        "done": dict(enumerate(translations))})
                events = []
                with patch("subtitle_app.translator.ensure_running", return_value=(True, "", False)) as load, \
                        patch("subtitle_app.translation.TranslationClient._translate_batch",
                              return_value=[{"zh": t} for t in translations]) as batch:
                    translate_only(source, self.d, self.d / f"{mode}.wav", 1, 1, opts, events.append)
                self.assertEqual(load.call_count, int(mode == "new"))
                self.assertEqual(batch.call_count, int(mode == "new"))
                output = parse_srt(self.d / f"{mode}.srt")
                preview = next(e for e in events if e["type"] == "preview")
                self.assertEqual(output, parse_srt_text(preview["message"]))
                self.assertEqual(output[0].text, "已有中文")
                self.assertEqual(len(output), 5)
                for i, (src, dst) in enumerate(zip(sentences, translations)):
                    rows = output[1 + 2 * i:3 + 2 * i]
                    self.assertEqual(" ".join(row.text.splitlines()[0] for row in rows), src)
                    self.assertEqual("".join(row.text.splitlines()[1] for row in rows), dst)
                self.assertEqual(output[1].start, 1)
                self.assertEqual(output[-1].end, 7)
                self.assertTrue(all(a.end == b.start for a, b in zip(output, output[1:])))

    def test_batch_size_mode_defaults(self):
        """批大小默认读 cfg.translation.batch_size；显式传入时覆盖"""
        captured = {}

        def capture(*args, **kwargs):
            captured["kwargs"] = kwargs
            client = MagicMock()
            client.translate_blocks.return_value = ["（中文）"]
            client.get_cache_size.return_value = 0
            return client

        def run(bs_marker="absent", names=None):
            srt = self.d / "bs.srt"
            blocks = [SubtitleBlock(index=1, start=0.0, end=2.0, text="Hello")]
            from subtitle_app.srt_utils import write_srt
            write_srt(srt, blocks, ["Hello"])
            item = self.d / "bs.mp4"
            item.write_text("dummy")
            opts = {
                "work_dir": str(self.d),
                "language": "en",
                "translate_enabled": True,
                "translation_only": False,
                "_detected_lang": "en",
                "_ffmpeg": None,
                "_is_stopped": lambda: False,
            }
            if bs_marker != "absent":
                opts["translation_batch_size"] = bs_marker
            if names is not None:
                opts["name_glossaries"] = names
            from subtitle_app.translator import translate_only
            with patch.multiple(
                "subtitle_app.translator",
                TranslationClient=MagicMock(side_effect=capture),
                ensure_running=MagicMock(return_value=(True, "ok", False)),
            ):
                translate_only(srt, self.d, item, 0, 1, opts, lambda *a: None)

        from subtitle_app.config import cfg
        # 默认读 config 的 batch_size
        captured.clear()
        run()
        self.assertEqual(captured["kwargs"]["batch_size"], cfg.translation.batch_size or 20)
        # 显式传入覆盖默认
        captured.clear()
        run(bs_marker=50)
        self.assertEqual(captured["kwargs"]["batch_size"], 50)
        captured.clear()
        run(names={"zh": {"ぬね": "甲名"}, "en": {"ぬね": "Nune"}})
        self.assertEqual(captured["kwargs"]["name_translations"], {"ぬね": "甲名"})

    @patch("subtitle_app.translator.queue_video_history")
    def test_mkv_embed_success_and_fallback(self, history):
        """MKV 内嵌成功路径；失败 → 回退外挂 SRT"""
        video = self.d / "test.mp4"
        mkv = self.d / "test.mkv"
        mkv.touch()
        posts, mocks = self._run(srt_texts=["Hello", "World"], mkv_ok=True)
        mocks["embed_subtitles_to_video"].assert_called_once()
        # 应有 output_path 消息
        outputs = [p for p in posts if p["type"] == "output_path"]
        self.assertGreater(len(outputs), 0)
        self.assertEqual(Path(outputs[-1]["path"]), mkv)
        history.assert_called_once_with(self.d, video, mkv)
        history.reset_mock()
        # MKV 内嵌失败 → 回退外挂 SRT
        posts, mocks = self._run(srt_texts=["Hello", "World"], mkv_ok=False)
        history.assert_called_once_with(self.d, video, video)
        mocks["embed_subtitles_to_video"].assert_called_once()
        outputs = [p for p in posts if p["type"] == "output_path"]
        self.assertGreater(len(outputs), 0)
        # 输出路径应该是 .srt 文件
        self.assertTrue(outputs[-1]["path"].endswith(".srt"))

    @patch("subtitle_app.translator.queue_video_history", side_effect=OSError("不可写"))
    def test_history_failure_does_not_fail_subtitles(self, history):
        posts, _ = self._run()
        history.assert_called_once()
        self.assertTrue(any(p.get("level") == "WARNING" and "下载历史" in p["message"] for p in posts))
        self.assertEqual([p["path"] for p in posts if p["type"] == "file_completed"], [str(self.d / "test.mp4")])

    def test_state_path_passed_and_cleaned_for_first_run_and_resume(self):
        """首次翻译也必须传入断点路径；续翻提示与成功清理均保留。"""
        state_path = self.d / "test.translate_state.json"
        for resume in (False, True):
            with self.subTest(resume=resume):
                self.assertFalse(state_path.exists())
                if resume:
                    state_path.write_text(json.dumps({"done": {"0": "Hello（中文）"}},
                                                     ensure_ascii=False), encoding="utf-8")
                posts, mocks = self._run(srt_texts=["Hello", "World"])
                call = mocks["client"].translate_blocks
                call.assert_called_once()
                args, kwargs = call.call_args
                self.assertEqual(args[3] if len(args) > 3 else kwargs.get("state_path"),
                                 state_path)
                logs = [p["message"] for p in posts if p["type"] == "log"]
                self.assertEqual(any("断点续翻" in message for message in logs), resume)
                self.assertFalse(state_path.exists())


class TestPassthroughOutputAndProgress(unittest.TestCase):
    """不翻译时的字幕输出与完成记录。"""

    @patch("subtitle_app.translator.queue_video_history")
    def test_passthrough_output_and_progress(self, history):
        from subtitle_app.srt_utils import IGNORE_FILE, parse_srt, parse_srt_text
        from subtitle_app.translator import translate_only
        for suffix in (".mp3", ".mp4"):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                srt_path = _make_srt(root / "test.srt")
                item = root / ("test" + suffix)
                item.write_text("dummy")
                posts = []
                translate_only(srt_path, root, item, 0, 1, {
                    "work_dir": str(root), "language": "en", "translate_enabled": False,
                }, posts.append)
                previews = [p for p in posts if p["type"] == "preview"]
                self.assertEqual(len(previews), 1)
                self.assertIn("Hello world", previews[0]["message"])
                self.assertFalse(previews[0]["paired_preview"])
                self.assertEqual(previews[0]["file"], str(item))
                output = Path(next(p["path"] for p in posts if p["type"] == "output_path"))
                self.assertEqual(output.parent, root)
                self.assertEqual(parse_srt_text(previews[0]["message"]), parse_srt(output))
                self.assertEqual([b.text for b in parse_srt(output)],
                                 ["Hello world", "This is a test"])
                data = json.loads((root / IGNORE_FILE).read_text(encoding="utf-8"))
                self.assertIn(str(item.resolve()), data["done"])
                history.assert_not_called()

    def test_record_progress_concurrent_no_lost_update(self):
        """回归：并行线程同时记录进度 → 不抛异常、全部条目保留（无丢失更新）"""
        import threading

        from subtitle_app.translator import _record_progress

        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            items = [d / f"f{i}.mp4" for i in range(8)]
            for p in items:
                p.write_bytes(b"")
            barrier = threading.Barrier(len(items))
            errors = []

            def worker(i):
                barrier.wait()
                try:
                    _record_progress(str(d), items[i])
                except Exception as e:  # noqa: BLE001
                    errors.append(e)

            ts = [threading.Thread(target=worker, args=(i,)) for i in range(len(items))]
            for t in ts:
                t.start()
            for t in ts:
                t.join()

            self.assertEqual(errors, [], f"并发记录进度不应抛异常: {errors}")
            from subtitle_app.srt_utils import IGNORE_FILE, load_json
            data = load_json(d / IGNORE_FILE, {})
            self.assertEqual(len(data.get("done", [])), len(items),
                             "并发写进度文件丢失了条目")


class TestTranslateOnlyMissingSource(unittest.TestCase):
    def test_missing_source_srt_does_not_mark_complete(self):
        from subtitle_app.translator import translate_only
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            missing = d / "gone.srt"  # 不创建该文件：模拟已被同批视频任务清理
            item = d / "gone.mp4"
            item.write_text("dummy")
            bumped = []
            opts = {"work_dir": str(d), "language": "en", "translate_enabled": True,
                    "_is_stopped": lambda: False,
                    "_bump_translated": lambda cache: bumped.append(cache)}
            posts = []
            with self.assertRaises(FileNotFoundError):
                translate_only(missing, d, item, 0, 1, opts, posts.append)
            self.assertEqual(bumped, [])
            self.assertFalse((d / "cache" / ".subtitle_ignore.json").exists())


class TestPreviewTranslation(unittest.TestCase):
    """_preview_translation：预览译文列不应重复显示原文"""

    def test_strips_original_only_when_leading(self):
        from subtitle_app.translator import _preview_translation
        cases = [
            # 双语合并 "原文\n译文" → 只取译文
            ("Hello", "Hello\n你好", "你好"),
            # 纯译文原样
            ("Hello", "你好", "你好"),
            # 译文本身多行，去掉原文前缀后保留全部译文行
            ("Hello", "Hello\n第一行\n第二行", "第一行\n第二行"),
            # 译文不以原文开头（整句重译）不拆分
            ("Hello", "你好世界\n再见", "你好世界\n再见"),
        ]
        for src, t, expected in cases:
            with self.subTest(t=t):
                self.assertEqual(_preview_translation(src, t), expected)


class TestPruneBackups(unittest.TestCase):
    """_prune_backups：备份保留上限，超出删除最旧"""

    def test_prune_limits_and_disabled(self):
        from subtitle_app.translator import _prune_backups
        import os
        import time
        # 超出上限 → 保留最新 max 份，删最旧
        with tempfile.TemporaryDirectory() as d:
            for i in range(5):
                p = Path(d) / f"test_{i}.srt"
                p.write_text("x", encoding="utf-8")
                t = time.time() - (5 - i) * 10   # test_4 最新，test_0 最旧
                os.utime(p, (t, t))
            _prune_backups(Path(d), 3)
            self.assertEqual(sorted(p.name for p in Path(d).glob("*.srt")),
                             ["test_2.srt", "test_3.srt", "test_4.srt"])
        # max=0 → 不清理（禁用）
        with tempfile.TemporaryDirectory() as d:
            for i in range(5):
                (Path(d) / f"t{i}.srt").write_text("x", encoding="utf-8")
            _prune_backups(Path(d), 0)
            self.assertEqual(len(list(Path(d).glob("*.srt"))), 5)


if __name__ == "__main__":
    unittest.main()
