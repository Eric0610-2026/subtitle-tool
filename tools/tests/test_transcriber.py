#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""transcriber.py 单元测试"""
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from subtitle_app.transcriber import (
    Transcriber, split_long_blocks, MAX_BLOCK_DURATION,
    _parse_ffmpeg_time, _dedupe_adjacent_blocks,
)
from subtitle_app.checkpoints import CheckpointJournal
from subtitle_app.srt_utils import SubtitleBlock, parse_srt, parse_srt_text


class TestTranscriberClearCache(unittest.TestCase):
    """clear_cache / release_model / is_loaded"""

    # 用 MagicMock 替代 torch，避免触发 CUDA 初始化（~3.8s 开销）
    _SENTINEL = object()

    def setUp(self):
        self._real_torch = sys.modules.get("torch", self._SENTINEL)
        mock_torch = MagicMock()
        mock_torch.cuda.is_available.return_value = False
        sys.modules["torch"] = mock_torch

    def tearDown(self):
        if self._real_torch is not self._SENTINEL:
            sys.modules["torch"] = self._real_torch
        else:
            sys.modules.pop("torch", None)

    def test_clear_cache_keeps_models_and_release(self):
        """clear_cache() 不再卸载模型，仅释放 CUDA 缓存；release_model 清空缓存"""
        t = Transcriber()
        self.assertFalse(t.is_loaded())
        t.clear_cache()  # 空缓存 + torch 不可用（setUp mock）都不崩溃
        mock_model = MagicMock()
        t._model_cache["key1"] = ("cpu", "int8", mock_model)
        t.clear_cache()
        # 模型缓存应保留
        self.assertIn("key1", t._model_cache)
        self.assertIs(t._model_cache["key1"][2], mock_model)
        # release_model 清空缓存并置 is_loaded=False
        self.assertTrue(t.is_loaded())
        t.release_model()
        self.assertEqual(t._model_cache, {})
        self.assertFalse(t.is_loaded())

    def test_loaded_model_name_tracks_cached_path_and_release(self):
        t = Transcriber()
        self.assertIsNone(t.loaded_model_name())
        model_dir = Path("models") / "faster-whisper-large-v3-turbo"
        with patch("subtitle_app.transcriber._get_whisper_model", return_value=MagicMock()):
            t.load_whisper_model(model_dir, "cpu", "int8", MagicMock())
        self.assertEqual(t.loaded_model_name(), model_dir.name)
        t.release_model()
        self.assertIsNone(t.loaded_model_name())


class TestReadStderrLoop(unittest.TestCase):
    """_read_stderr_loop 辅助方法"""

    def test_reads_lines_and_stops_on_exception(self):
        # 正常读完
        lines = []
        lock = threading.Lock()
        done = threading.Event()
        Transcriber._read_stderr_loop(iter(["line1\n", "line2\n"]), lines, lock, done)
        self.assertEqual(len(lines), 2)
        # 流异常 → done 置位
        class BrokenStream:
            def __iter__(self):
                return self
            def __next__(self):
                raise ValueError("stream closed")
        done = threading.Event()
        Transcriber._read_stderr_loop(BrokenStream(), [], threading.Lock(), done)
        self.assertTrue(done.is_set())


class TestParseFfmpegTime(unittest.TestCase):
    """_parse_ffmpeg_time：小数位数不固定，须按实际位数换算"""

    def test_varying_fraction_digits(self):
        cases = [
            ("frame= 12 time=00:00:04.110000000", 4.11),  # 9 位小数
            ("time=00:01:02.250000", 62.25),              # 6 位小数
            ("time=00:00:00.500", 0.5),                   # 3 位小数
        ]
        for line, expected in cases:
            with self.subTest(line=line):
                self.assertAlmostEqual(_parse_ffmpeg_time(line), expected)
        # 无 time 字段 → None
        self.assertIsNone(_parse_ffmpeg_time("frame= 0 fps=0.0"))
        self.assertIsNone(_parse_ffmpeg_time(""))


class TestEstimateWeights(unittest.TestCase):
    """_estimate_weights"""

    def test_returns_weights_dict(self):
        weights = Transcriber._estimate_weights(100.0, Path("large-v3-turbo"))
        self.assertIn("extract", weights)
        self.assertIn("model", weights)
        self.assertIn("transcribe", weights)
        self.assertGreater(weights["extract"], 0)
        self.assertGreater(weights["transcribe"], 0)


class TestGetDuration(unittest.TestCase):
    """get_duration"""

    @patch("subtitle_app.transcriber.subprocess.Popen")
    def test_get_duration_success_and_failure(self, mock_popen):
        t = Transcriber()
        register, unregister = MagicMock(), MagicMock()
        t.attach_proc_handlers(register, unregister)
        proc = MagicMock()
        proc.returncode = 0
        proc.communicate.return_value = ("123.456\n", "")
        mock_popen.return_value = proc
        self.assertAlmostEqual(t.get_duration(Path("test.mp4"), "ffprobe"), 123.456)
        register.assert_called_once_with(proc)
        unregister.assert_called_once_with(proc)
        register.reset_mock()
        unregister.reset_mock()
        # 失败返回 0.0
        proc2 = MagicMock()
        proc2.returncode = 1
        proc2.communicate.return_value = ("", "error")
        mock_popen.return_value = proc2
        self.assertEqual(t.get_duration(Path("test.mp4"), "ffprobe"), 0.0)
        register.assert_called_once_with(proc2)
        unregister.assert_called_once_with(proc2)


class TestWritePartialSrt(unittest.TestCase):
    """_write_partial_srt"""

    def test_completed_transcript_never_replaces_a_late_sidecar(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "show.en.srt"
            path.write_text("manual", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                Transcriber._write_partial_srt(path, [SubtitleBlock(1, 0, 1, "auto")], replace=False)
            self.assertEqual(path.read_text(encoding="utf-8"), "manual")
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_writes_atomically_and_skips_empty(self):
        with tempfile.TemporaryDirectory() as d:
            blocks = [
                SubtitleBlock(1, 0.0, 1.0, "Hello"),
                SubtitleBlock(2, 1.0, 2.0, "World"),
            ]
            path = Path(d) / "test.partial.srt"
            Transcriber._write_partial_srt(path, blocks)
            content = path.read_text(encoding="utf-8")
            self.assertIn("Hello", content)
            self.assertIn("00:00:00,000 --> 00:00:01,000", content)
        # 空文本块被跳过，序号重编号为 1、2
        with tempfile.TemporaryDirectory() as d:
            blocks = [
                SubtitleBlock(1, 0.0, 1.0, "Hello"),
                SubtitleBlock(2, 1.0, 16.0, "   "),
                SubtitleBlock(3, 16.0, 17.0, "World"),
            ]
            path = Path(d) / "test.partial.srt"
            Transcriber._write_partial_srt(path, blocks)
            content = path.read_text(encoding="utf-8")
            self.assertEqual(content.count("-->"), 2)
            self.assertIn("1\n", content)
            self.assertIn("2\n", content)


class TestSplitLongBlocks(unittest.TestCase):
    """split_long_blocks 不应产出空文本时间轴"""

    def test_split_never_empty_and_merge_duplicates(self):
        """split_long_blocks 不应产出空文本时间轴；相邻重复块合并"""
        # 旧逻辑：1 字符 + ~45s → 连续两条 ~15s 空 cue + 一条有字
        blocks = [SubtitleBlock(1, 6000.293, 6045.154, "x")]
        out = split_long_blocks(blocks)
        self.assertTrue(out)
        self.assertTrue(all(b.text.strip() for b in out))
        self.assertTrue(all(b.end - b.start <= MAX_BLOCK_DURATION + 1e-6 for b in out))
        # <=3 字符整块保留，时长压到上限，不切成单字符块
        blocks = [SubtitleBlock(1, 100.0, 145.0, "Hi")]
        out = split_long_blocks(blocks)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].text, "Hi")
        self.assertAlmostEqual(out[0].end - out[0].start, MAX_BLOCK_DURATION)
        # 4 字符长时长 → 每段至少 2 字符
        blocks = [SubtitleBlock(1, 0.0, 60.0, "abcd")]
        out = split_long_blocks(blocks)
        self.assertTrue(out)
        self.assertTrue(all(len(b.text.strip()) >= 2 for b in out))
        self.assertEqual("".join(b.text for b in out), "abcd")
        # 合并相邻文本完全相同的块（Whisper 对循环语音的重复输出）
        blocks = [
            SubtitleBlock(1, 0.0, 5.0, "やらして"),
            SubtitleBlock(2, 5.0, 10.0, "やらして"),
            SubtitleBlock(3, 10.0, 15.0, "违います"),
            SubtitleBlock(4, 15.0, 20.0, ""),
        ]
        out = _dedupe_adjacent_blocks(blocks)
        self.assertEqual(len(out), 2)
        self.assertEqual([b.text for b in out], ["やらして", "违います"])
        self.assertEqual([b.index for b in out], [1, 2])
        self.assertEqual((out[0].start, out[0].end), (0.0, 10.0))

    def test_duplicate_gap_boundary_and_nested_overlap(self):
        blocks = [
            SubtitleBlock(1, 0, 1.1, " はい "),
            SubtitleBlock(2, 1.6, 3, "はい"),
            SubtitleBlock(3, 2, 2.2, "はい"),
            SubtitleBlock(4, 3.501, 4, "はい"),
            SubtitleBlock(5, 4, 5, "はい！"),
        ]
        self.assertEqual(_dedupe_adjacent_blocks(blocks), [
            SubtitleBlock(1, 0, 3, "はい"),
            SubtitleBlock(2, 3.501, 4, "はい"),
            SubtitleBlock(3, 4, 5, "はい！"),
        ])
        self.assertEqual(blocks[0].end, 1.1)

    def test_empty_dropped_and_sentence_split(self):
        # 空白块被过滤，序号重编号
        blocks = [
            SubtitleBlock(1, 0.0, 30.0, "   "),
            SubtitleBlock(2, 30.0, 35.0, "ok"),
        ]
        out = split_long_blocks(blocks)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].text, "ok")
        self.assertEqual(out[0].index, 1)
        # 长句按标点拆分，文本不丢
        blocks = [SubtitleBlock(1, 0.0, 30.0, "Hello world. How are you? I am fine.")]
        out = split_long_blocks(blocks)
        self.assertGreaterEqual(len(out), 2)
        self.assertTrue(all(b.text.strip() for b in out))

    def test_dense_and_unbalanced_sentences_stay_within_the_original_timeline(self):
        for text in ("".join(f"第{i}句。" for i in range(50)),
                     " ".join(f"Line {i}." for i in range(50)),
                     "这是一条很长的字幕" * 17 + "。好。嗯。是。",
                     "好。嗯。是。" + "这是一条很长的字幕" * 17 + "。"):
            with self.subTest(text=text[:15]):
                original = SubtitleBlock(1, 10.125, 26.125, text)
                out = split_long_blocks([original])
                self.assertEqual(out[0].start, original.start)
                self.assertEqual(out[-1].end, original.end)
                self.assertEqual([b.index for b in out], list(range(1, len(out) + 1)))
                self.assertTrue(all(a.end == b.start for a, b in zip(out, out[1:])))
                self.assertTrue(all(0.5 <= b.end - b.start <= MAX_BLOCK_DURATION for b in out))
                self.assertEqual((" " if " " in text else "").join(b.text for b in out), text)


class TestTranscribeVideoBasic(unittest.TestCase):
    """transcribe_video 基础流程"""

    def setUp(self):
        self.t = Transcriber()
        self.post = MagicMock()
        self.base_opts = {
            "post": MagicMock(),
            "_ffmpeg": "/usr/bin/ffmpeg",
            "_ffprobe": "/usr/bin/ffprobe",
            "model_dir": "faster-whisper-large-v3-turbo",
            "device": "cpu",
            "compute_type": "int8",
            "language": "auto",
            "extract_audio": True,
            "vad_filter": True,
            "_is_audio": False,
            "_idx": 1,
            "_total": 1,
            "checkpoint_enabled": True,
            "checkpoint_interval": 30,
            "word_timestamps": False,
        }

    @patch("subtitle_app.transcriber.subprocess.Popen")
    @patch("subtitle_app.transcriber.Transcriber.load_whisper_model")
    def test_transcribe_video_calls_whisper(self, mock_load, mock_popen):
        """基本路径：转写视频并返回 SRT 路径"""
        # Mock ffmpeg process
        proc = MagicMock()
        proc.returncode = 0
        proc.poll.return_value = 0
        proc.stdout = None
        proc.stderr = iter(())

        def extract_audio(cmd, **kwargs):
            Path(cmd[-1]).write_bytes(b"fake audio")
            return proc

        mock_popen.side_effect = extract_audio

        # Mock Whisper model
        mock_model = MagicMock()
        mock_load.return_value = mock_model

        # Mock Whisper segments
        class FakeSegment:
            def __init__(self, start, end, text):
                self.start = start
                self.end = end
                self.text = text

        class FakeInfo:
            language = "en"

        seg_iter = iter([FakeSegment(0.0, 1.0, "Helloooo world. 啊啊啊啊！")])
        mock_model.transcribe.return_value = (seg_iter, FakeInfo())

        # Mock get_duration to avoid ffprobe issues
        self.t.get_duration = MagicMock(return_value=100.0)

        with tempfile.TemporaryDirectory() as d:
            video = Path(d) / "test.mp4"
            video.write_text("fake video content", encoding="utf-8")
            output_dir = Path(d)

            result_srt, lang = self.t.transcribe_video(video, output_dir, self.base_opts)
            mock_model.transcribe.assert_called_once()
            self.assertEqual(lang, "en")
            self.assertTrue(result_srt.exists())
            content = result_srt.read_text(encoding="utf-8")
            self.assertIn("Hello world. 啊！", content)
            live_preview = next(event["message"] for (event,), _ in self.base_opts["post"].call_args_list
                                if event["type"] == "preview_append")
            self.assertTrue(live_preview.endswith("Hello world. 啊！"))

    def test_audio_progress_coalesces_lines_and_reports_actual_duration(self):
        proc = MagicMock(returncode=0)
        proc.poll.return_value = 0
        proc.stderr = iter(["time=00:00:01.00\n", "time=00:00:03.50\n", "summary\n"])
        events = []

        def drain_in_order(target, args, daemon):
            return SimpleNamespace(start=lambda: target(*args))

        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / "audio.wav"
            audio.touch()
            with patch("subtitle_app.transcriber.subprocess.Popen", return_value=proc), \
                    patch("subtitle_app.transcriber.threading.Thread", side_effect=drain_in_order):
                result = self.t.extract_audio_with_progress(Path("test.mp4"), "ffmpeg", 3.0, audio, events.append)
        self.assertEqual(result, 3.5)
        self.assertEqual([event["percent"] for event in events], [0, 100])

    def test_resume_fallback_does_not_mix_old_and_new_blocks(self):
        from subtitle_app.srt_utils import parse_srt

        for ffmpeg in (None, "ffmpeg"):
            with self.subTest(ffmpeg=ffmpeg), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                video = root / "test.wav"
                video.touch()
                checkpoint = root / "test.partial.srt"
                checkpoint.write_text("1\n00:00:00,000 --> 00:00:01,000\nOld transcript.\n", encoding="utf-8")
                model = MagicMock()
                model.transcribe.return_value = (
                    iter([SimpleNamespace(start=0.0, end=1.0, text="New transcript.")]),
                    SimpleNamespace(language="en", duration=2.0),
                )
                with patch.object(self.t, "load_whisper_model", return_value=model), \
                        patch("subtitle_app.transcriber.subprocess.Popen", return_value=MagicMock(returncode=1)):
                    result, _ = self.t.transcribe_video(video, root, {
                        **self.base_opts, "_ffmpeg": ffmpeg, "_ffprobe": None, "_is_audio": True,
                        "extract_audio": False,
                    })
                self.assertEqual([block.text for block in parse_srt(result)], ["New transcript."])
                self.assertFalse(checkpoint.exists())

    def test_empty_transcript_does_not_block_retry_or_seed_language(self):
        from subtitle_app.srt_utils import find_existing_subtitle

        for mode in ("empty", "blank", "trim_failed"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                video = root / "test.wav"
                video.touch()
                partial = root / "test.partial.srt"
                saved = [SubtitleBlock(1, 0, 1, "Saved progress.")]
                if mode == "trim_failed":
                    Transcriber._write_partial_srt(partial, saved)
                events = []
                opts = {**self.base_opts, "post": events.append, "extract_audio": False,
                        "_ffprobe": None, "_ffmpeg": None, "reuse_auto_lang": True}
                model = MagicMock()
                model.transcribe.side_effect = [
                    (iter([SimpleNamespace(start=0, end=1, text=" \t ")] if mode == "blank" else []),
                     SimpleNamespace(language="en")),
                    (iter([SimpleNamespace(start=0, end=1, text="こんにちは")]),
                     SimpleNamespace(language="ja")),
                ]
                t = Transcriber()
                with patch.object(t, "load_whisper_model", return_value=model):
                    with self.assertRaisesRegex(RuntimeError, "未识别到有效字幕"):
                        t.transcribe_video(video, root, opts)
                    self.assertIsNone(find_existing_subtitle(video))
                    self.assertIsNone(t._cached_auto_lang)
                    self.assertFalse(any(e.get("stage") == "转写完成" for e in events))
                    if mode == "trim_failed":
                        self.assertEqual(parse_srt(partial), saved)
                    result, lang = t.transcribe_video(video, root, opts)
                self.assertIsNone(model.transcribe.call_args.kwargs["language"])
                self.assertEqual((lang, t._cached_auto_lang), ("ja", "ja"))
                self.assertEqual(parse_srt(result), [SubtitleBlock(1, 0, 1, "こんにちは")])

    def test_silent_tail_after_resume_preserves_saved_transcript(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            saved = [SubtitleBlock(1, 0, 1, "Saved progress.")]
            partial = root / "test.partial.srt"
            Transcriber._write_partial_srt(partial, saved)
            model = MagicMock()
            model.transcribe.return_value = (iter([]), SimpleNamespace(language="en"))
            with patch.object(self.t, "load_whisper_model", return_value=model), \
                    patch.object(self.t, "_trim_for_resume", return_value=(root / "trim.wav", 1)):
                result, _ = self.t.transcribe_video(root / "test.wav", root, {
                    **self.base_opts, "extract_audio": False, "_ffprobe": None, "reuse_auto_lang": True,
                })
            self.assertEqual(parse_srt(result), saved)
            self.assertFalse(partial.exists())
            self.assertIsNone(self.t._cached_auto_lang)

    def test_stop_and_segment_error_save_checkpoint_once(self):
        from subtitle_app.srt_utils import parse_srt

        for mode in ("stop", "stop_after_last_segment", "error"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                t = Transcriber()
                state = {"stopped": False}
                t.stop_check = lambda: state["stopped"]

                def segments():
                    yield SimpleNamespace(start=0.0, end=1.0, text="Saved progress.")
                    if mode == "error":
                        raise ValueError("segment failed")
                    state["stopped"] = True
                    if mode == "stop":
                        yield SimpleNamespace(start=1.0, end=2.0, text="Must not be saved.")

                model = MagicMock()
                model.transcribe.return_value = (segments(), SimpleNamespace(language="en"))
                video = Path(d) / "test.mp4"
                video.touch()
                exception = ValueError if mode == "error" else RuntimeError
                with patch.object(t, "load_whisper_model", return_value=model), \
                        patch.object(t, "get_duration", return_value=100.0), \
                        patch.object(Transcriber, "_write_partial_srt",
                                     wraps=Transcriber._write_partial_srt) as write:
                    with self.assertRaises(exception):
                        t.transcribe_video(video, Path(d),
                                           {**self.base_opts, "extract_audio": False})
                write.assert_called_once()
                self.assertIsNone(t._cached_auto_lang)
                saved = parse_srt(Path(d) / "test.partial.srt")
                self.assertEqual([block.text for block in saved], ["Saved progress."])
                self.assertEqual(saved[0].end, 1.0)

    def test_incremental_checkpoint_and_retry(self):
        for mode in ("success", "failure", "disabled", "interrupt"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                video = Path(d) / "test.mp4"
                video.touch()
                path = Path(d) / "test.partial.srt"
                journal = CheckpointJournal(path)

                def segments():
                    yield SimpleNamespace(start=0, end=1, text="First.")
                    if mode == "failure":
                        with patch.object(CheckpointJournal, "append", side_effect=OSError("full")):
                            yield SimpleNamespace(start=1, end=2, text="Second.")
                        self.assertEqual(len(parse_srt(path)), 2)
                        yield SimpleNamespace(start=2, end=3, text="Third.")
                        self.assertEqual(Transcriber._read_checkpoint(path, self.post)[1], 3)
                        return
                    yield SimpleNamespace(start=10, end=11.1234, text="After gap.")
                    if mode == "disabled":
                        return
                    self.assertEqual(len(parse_srt(path)), 1)
                    blocks, offset = Transcriber._read_checkpoint(path, self.post)
                    self.assertEqual(offset, 11.123)
                    self.assertEqual(blocks[0].end, 3)
                    self.assertEqual(blocks[1].text, "After gap.")
                    if mode == "interrupt":
                        raise RuntimeError("interrupted")

                model = MagicMock()
                model.transcribe.return_value = (segments(), SimpleNamespace(language="en"))
                opts = {**self.base_opts, "extract_audio": False, "checkpoint_interval": 1,
                        "checkpoint_enabled": mode != "disabled"}
                with patch.object(self.t, "load_whisper_model", return_value=model), \
                        patch.object(self.t, "get_duration", return_value=100), \
                        patch("subtitle_app.transcriber.cfg.whisper.silence_gap_seconds", 2):
                    if mode == "interrupt":
                        with self.assertRaisesRegex(RuntimeError, "interrupted"):
                            self.t.transcribe_video(video, Path(d), opts)
                        self.assertEqual(len(parse_srt(path)), 2)
                    elif mode == "disabled":
                        with patch("subtitle_app.transcriber.CheckpointJournal") as factory:
                            self.t.transcribe_video(video, Path(d), opts)
                            factory.assert_not_called()
                    else:
                        self.t.transcribe_video(video, Path(d), opts)
                self.assertEqual(path.exists(), mode == "interrupt")
                self.assertFalse(journal.path.exists())

    def test_missing_checkpoint_file_rebuilds_snapshot_before_more_appends(self):
        blocks = [SubtitleBlock(i + 1, i, i + 1, f"Line {i}") for i in range(3)]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "test.partial.srt"
            journal = CheckpointJournal(path)
            for missing in (path, journal.path):
                with self.subTest(missing=missing.name):
                    saved = Transcriber._checkpoint_segments(journal, blocks[:1], 0)
                    missing.unlink()
                    saved = Transcriber._checkpoint_segments(journal, blocks[:2], saved)
                    self.assertEqual(parse_srt(path), blocks[:2])
                    Transcriber._checkpoint_segments(journal, blocks, saved)
                    restored, offset = Transcriber._read_checkpoint(path, self.post)
                    self.assertEqual(restored, blocks)
                    self.assertEqual(offset, 3)

    def test_external_checkpoint_edits_survive_append_stop_and_cleanup(self):
        for target in ("snapshot", "delta", "meta"):
            for finish in ("append", "stop", "success"):
                with self.subTest(target=target, finish=finish), tempfile.TemporaryDirectory() as d:
                    root = Path(d)
                    video = root / "test.wav"
                    video.touch()
                    partial = root / "test.partial.srt"
                    paths = {"snapshot": partial, "delta": CheckpointJournal(partial).path,
                             "meta": root / "test.partial.srt.meta.json"}
                    events = []
                    expected = {}

                    def segments():
                        yield SimpleNamespace(start=0, end=1, text="First.")
                        replacement = root / "edit.tmp"
                        replacement.write_bytes(b"manual change")
                        replacement.replace(paths[target])
                        expected.update((p, p.read_bytes()) for p in paths.values())
                        if finish == "append":
                            yield SimpleNamespace(start=1, end=2, text="Second.")
                        if finish != "success":
                            raise RuntimeError("stop here")

                    model = MagicMock()
                    model.transcribe.return_value = segments(), SimpleNamespace(language="en")
                    opts = {**self.base_opts, "post": events.append, "extract_audio": False,
                            "_ffprobe": None, "checkpoint_interval": 1}
                    with patch.object(self.t, "load_whisper_model", return_value=model):
                        if finish == "success":
                            result, _ = self.t.transcribe_video(video, root, opts)
                        else:
                            with self.assertRaisesRegex(RuntimeError, "stop here"):
                                self.t.transcribe_video(video, root, opts)
                            result = Path([e for e in events if e.get("source_path")][-1]["source_path"])
                    self.assertNotEqual(result, partial)
                    self.assertEqual([b.text for b in parse_srt(result)],
                                     ["First.", "Second."] if finish == "append" else ["First."])
                    self.assertTrue(any(e.get("level") == "WARNING" and "已保留" in e["message"]
                                        for e in events))
                    self.assertEqual({p: p.read_bytes() for p in paths.values()}, expected)

    def test_checkpoint_binds_source_language_model_and_duration(self):
        for case in ("same", "edited", "replaced", "language", "model", "too_short"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                video = root / "test.wav"
                video.write_bytes(b"AAA")
                partial = root / "test.partial.srt"
                meta = root / "test.partial.srt.meta.json"
                events = []
                opts = {**self.base_opts, "post": events.append, "extract_audio": False}

                def interrupted():
                    yield SimpleNamespace(start=0, end=9, text="Old.")
                    raise RuntimeError("interrupted")

                model = MagicMock()
                model.transcribe.return_value = interrupted(), SimpleNamespace(language="ja")
                t = Transcriber()
                with patch.object(t, "load_whisper_model", return_value=model), \
                        patch.object(t, "get_duration", return_value=10):
                    with self.assertRaisesRegex(RuntimeError, "interrupted"):
                        t.transcribe_video(video, root, opts)
                original = partial.read_bytes()
                self.assertTrue(meta.exists())
                if case == "replaced":
                    other = root / "new.wav"
                    other.write_bytes(b"BBB")
                    other.replace(video)
                elif case == "edited":
                    partial.write_bytes(original.replace(b"Old.", b"Manually edited."))
                elif case == "language":
                    opts["language"] = "en"
                elif case == "model":
                    opts["model_dir"] = "changed-model"
                model.transcribe.return_value = (
                    iter([SimpleNamespace(start=0, end=1, text="New.")]), SimpleNamespace(language="ja"))
                t = Transcriber()
                t._cached_auto_lang = "fr"
                with patch.object(t, "load_whisper_model", return_value=model), \
                        patch.object(t, "get_duration", return_value=5 if case == "too_short" else 10), \
                        patch.object(t, "_trim_for_resume", return_value=(root / "trim.wav", 9)) as trim:
                    result, _ = t.transcribe_video(video, root, opts)
                self.assertEqual(partial.exists(), case == "edited")
                self.assertEqual(meta.exists(), case == "edited")
                args = model.transcribe.call_args.kwargs
                if case in ("same", "edited"):
                    trim.assert_called_once()
                    text = "Manually edited." if case == "edited" else "Old."
                    self.assertEqual(args["initial_prompt"], text)
                    self.assertEqual(args["language"], "ja")
                    self.assertEqual([b.text for b in parse_srt(result)], [text, "New."])
                    if case == "edited":
                        self.assertEqual(parse_srt(partial)[0].text, text)
                else:
                    trim.assert_not_called()
                    self.assertIsNone(args["initial_prompt"])
                    self.assertEqual([b.text for b in parse_srt(result)], ["New."])
                    archived = list(root.glob("转写断点备份-*/test.partial.srt"))
                    self.assertEqual([p.read_bytes() for p in archived], [original])
                    self.assertTrue(archived[0].with_name(meta.name).exists())

    def test_replaced_media_during_transcription_does_not_publish_a_stale_source(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            video = root / "test.wav"
            video.write_bytes(b"old media")

            def segments():
                yield SimpleNamespace(start=0, end=1, text="Old transcript.")
                video.write_bytes(b"changed media")

            model = MagicMock()
            model.transcribe.return_value = segments(), SimpleNamespace(language="en")
            with patch.object(self.t, "load_whisper_model", return_value=model):
                with self.assertRaisesRegex(RuntimeError, "文件已更改"):
                    self.t.transcribe_video(video, root, {**self.base_opts, "extract_audio": False,
                                                          "_ffprobe": None})
            self.assertFalse((root / "test.en.srt").exists())
            self.assertTrue((root / "test.partial.srt.meta.json").exists())
            self.assertEqual(parse_srt(root / "test.partial.srt")[0].text, "Old transcript.")

    def test_invalid_delta_preserves_previous_complete_record(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "test.partial.srt"
            Transcriber._write_partial_srt(path, [SubtitleBlock(1, 0, 1, "Old.")])
            self.assertEqual(Transcriber._read_checkpoint(path, self.post)[1], 1)
            valid = {"count": 1, "tail_ms": 1000, "segments": [[1000, 2000, "New."]]}
            next_row = {"count": 2, "tail_ms": 2500, "segments": [[2500, 3000, "Later."]]}
            for invalid in (valid, {**next_row, "segments": next_row["segments"] + [[4, 3, "Bad."]]},
                            {**next_row, "tail_ms": float("inf")}):
                with patch.object(CheckpointJournal, "records", return_value=[valid, invalid, next_row]):
                    blocks, offset = Transcriber._read_checkpoint(path, self.post)
                self.assertEqual(offset, 2)
                self.assertEqual([b.text for b in blocks], ["Old.", "New."])

    def test_duplicate_segments_in_live_preview_and_final_srt(self):
        events = []
        segments = [
            (73.860, 76.820, "おはよう"), (76.820, 83.270, "おはよう"),
            (83.270, 83.610, "おはよう"), (83.610, 86.170, "おはよう"),
            (258.270, 258.790, "え？"), (258.790, 258.910, "え？"),
            (261.840, 261.940, "え？"), (265.920, 265.960, "え？"),
            (265.960, 266.020, "え？"), (266.620, 266.700, "え？"),
        ]
        model = MagicMock()
        model.transcribe.return_value = (
            (SimpleNamespace(start=a, end=b, text=t) for a, b, t in segments),
            SimpleNamespace(language="ja"))
        with tempfile.TemporaryDirectory() as d, \
                patch.object(self.t, "load_whisper_model", return_value=model):
            result, _ = self.t.transcribe_video(Path(d) / "test.wav", Path(d), {
                **self.base_opts, "post": events.append, "extract_audio": False, "_ffprobe": None,
            })
            saved = parse_srt(result)
        previews = [e for e in events if e["type"] in ("preview", "preview_append")]
        live = []
        for event in previews[:-1]:
            rows = parse_srt_text(event["message"])
            if event["type"] == "preview":
                live = rows
            else:
                live.extend(rows)
        self.assertEqual(sum(e["type"] == "preview_append" for e in previews), 5)
        self.assertEqual([b.index for b in live], [1, 2, 3, 4, 5])
        self.assertEqual([b.start for b in live], [73.86, 258.27, 261.84, 265.92, 266.62])
        self.assertEqual([b.end for b in live], [86.17, 258.91, 261.94, 266.02, 266.70])
        self.assertEqual([b.text for b in saved], ["おはよう"] + ["え？"] * 4)
        self.assertEqual([b.start for b in saved], [b.start for b in live])
        self.assertEqual([saved[i] for i in (0, 1, 3)], [live[i] for i in (0, 1, 3)])
        self.assertEqual(parse_srt_text(previews[-1]["message"]), saved)

    def test_resume_merges_long_repeat_at_preview_limit(self):
        events = []
        completed = [SubtitleBlock(i + 1, i, i + 1, str(i)) for i in range(99)]
        completed.extend([SubtitleBlock(100, 99, 109, "おはよう"),
                          SubtitleBlock(101, 109, 119, "おはよう")])
        model = MagicMock()
        model.transcribe.return_value = (
            iter([SimpleNamespace(start=0.5, end=2, text="おはよう"),
                  SimpleNamespace(start=2, end=3, text="次")]), SimpleNamespace(language="ja"))
        with tempfile.TemporaryDirectory() as d, \
                patch.object(self.t, "load_whisper_model", return_value=model), \
                patch.object(self.t, "_trim_for_resume", return_value=(Path(d) / "trim.wav", 119)):
            Transcriber._write_partial_srt(Path(d) / "test.partial.srt", completed)
            result, _ = self.t.transcribe_video(Path(d) / "test.wav", Path(d), {
                **self.base_opts, "post": events.append, "extract_audio": False, "_ffprobe": None,
                "checkpoint_interval": 1,
            })
            saved = parse_srt(result)
        previews = [parse_srt_text(e["message"]) for e in events if e["type"] == "preview"]
        self.assertEqual([len(p) for p in previews], [100, 100, 101])
        self.assertFalse(any(e["type"] == "preview_append" for e in events))
        self.assertEqual(previews[0][-1].end, 119)
        self.assertEqual(previews[1][-1], SubtitleBlock(100, 99, 121, "おはよう"))
        self.assertEqual(saved, previews[1] + [SubtitleBlock(101, 121, 122, "次")])

    def test_live_preview_emits_contiguous_first_100_without_stopping_progress(self):
        from subtitle_app.srt_utils import parse_srt
        events = []
        model = MagicMock()
        model.transcribe.return_value = (
            iter(SimpleNamespace(start=float(i), end=i + 0.8, text=f"Sentence {i}.") for i in range(150)),
            SimpleNamespace(language="en"))
        with tempfile.TemporaryDirectory() as directory:
            video = Path(directory) / "test.mp4"
            video.touch()
            with patch.object(self.t, "load_whisper_model", return_value=model), \
                    patch.object(self.t, "get_duration", return_value=150):
                result, _ = self.t.transcribe_video(video, Path(directory),
                    {**self.base_opts, "post": events.append, "extract_audio": False, "checkpoint_enabled": False})
            previews = [e["message"] for e in events if e["type"] == "preview_append"]
            self.assertEqual(len(previews), 100)
            self.assertEqual([int(p.splitlines()[0]) for p in previews], list(range(1, 101)))
            self.assertEqual(len(parse_srt(result)), 150)
            self.assertTrue(any(e["type"] == "progress" and e.get("stage") == "转写完成"
                                and e.get("percent") == 100 for e in events))

    def test_interrupted_long_transcription_posts_all_cues_to_partial_preview(self):
        from subtitle_app.srt_utils import parse_srt, split_srt_blocks
        for mode, checkpoint_enabled in (("stop", True), ("error", True), ("stop", False)):
            with self.subTest(mode=mode, checkpoint_enabled=checkpoint_enabled), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                video = root / "test.mp4"
                video.touch()
                stopped = [False]
                events = []
                t = Transcriber()
                t.stop_check = lambda: stopped[0]
                def segments():
                    for i in range(150):
                        yield SimpleNamespace(start=float(i), end=i + 0.8, text=f"Sentence {i}.")
                    if mode == "error":
                        raise ValueError("segment failed")
                    stopped[0] = True
                    yield SimpleNamespace(start=150.0, end=150.8, text="Must not be saved.")
                model = MagicMock()
                model.transcribe.return_value = (segments(), SimpleNamespace(language="en"))
                with patch.object(t, "load_whisper_model", return_value=model), \
                        patch.object(t, "get_duration", return_value=200):
                    with self.assertRaises(RuntimeError if mode == "stop" else ValueError):
                        t.transcribe_video(video, root, {**self.base_opts, "post": events.append,
                            "extract_audio": False, "checkpoint_enabled": checkpoint_enabled})
                snapshot = [e for e in events if e["type"] == "preview"][-1]
                self.assertEqual(len(split_srt_blocks(snapshot["message"])), 150)
                self.assertNotIn("Must not be saved", snapshot["message"])
                self.assertEqual(Path(snapshot["source_path"]), root / "test.partial.srt")
                self.assertFalse((root / "test.srt").exists())
                if checkpoint_enabled:
                    self.assertEqual(len(parse_srt(root / "test.partial.srt")), 150)
                else:
                    self.assertFalse((root / "test.partial.srt").exists())

    def test_resume_seeds_first_100_preview_rows(self):
        from subtitle_app.srt_utils import write_srt, parse_srt
        events = []
        completed = [SubtitleBlock(i + 1, float(i), i + 0.8, f"Saved {i}.") for i in range(120)]
        model = MagicMock()
        model.transcribe.return_value = (
            iter([SimpleNamespace(start=0.0, end=0.8, text="Next sentence.")]),
            SimpleNamespace(language="en", duration=80.2))
        with tempfile.TemporaryDirectory() as directory:
            video = Path(directory) / "test.wav"
            video.touch()
            write_srt(Path(directory) / "test.partial.srt", completed, [b.text for b in completed])
            fake_trim = MagicMock(returncode=0)
            fake_trim.communicate.return_value = ("", "")
            def trim(cmd, **kwargs):
                Path(cmd[-1]).touch()
                return fake_trim
            with patch.object(self.t, "load_whisper_model", return_value=model), \
                    patch.object(self.t, "get_duration", return_value=0), \
                    patch("subtitle_app.transcriber.subprocess.Popen", side_effect=trim):
                result, _ = self.t.transcribe_video(video, Path(directory),
                    {**self.base_opts, "post": events.append, "extract_audio": False,
                     "_is_audio": True, "checkpoint_enabled": True})
            initial = [e["message"] for e in events if e["type"] == "preview"][0]
            self.assertEqual(len(initial.split("\n\n")), 100)
            self.assertIn("Saved 0.", initial)
            self.assertNotIn("Saved 100.", initial)
            self.assertFalse(any(e["type"] == "preview_append" for e in events))
            self.assertEqual(len(parse_srt(result)), 121)
            segment_event = next(event for event in events if "generated" in event)
            self.assertAlmostEqual(segment_event["percent"], 120.6 / 200 * 100)


class TestAutoLangReuse(unittest.TestCase):
    """语言检测复用开关：默认开启（单一语言目录更快），
    显式关闭 reuse_auto_lang 时每文件独立检测（适合混合语言目录）"""

    class FakeSegment:
        def __init__(self, start, end, text):
            self.start, self.end, self.text = start, end, text

    class FakeInfo:
        language = "en"

    def setUp(self):
        self.t = Transcriber()
        self.base_opts = {
            "post": MagicMock(),
            "_ffmpeg": "/usr/bin/ffmpeg",
            "_ffprobe": "/usr/bin/ffprobe",
            "model_dir": "faster-whisper-large-v3-turbo",
            "device": "cpu",
            "compute_type": "int8",
            "language": "auto",
            "extract_audio": True,
            "vad_filter": True,
            "_is_audio": False,
            "_idx": 1,
            "_total": 1,
            "checkpoint_enabled": False,
            "word_timestamps": False,
        }

    def _run(self, **opts):
        """跑一次 transcribe_video，返回 model.transcribe 收到的 language 参数"""
        from unittest.mock import patch as _patch
        model = MagicMock()
        model.transcribe.return_value = (
            iter([self.FakeSegment(0.0, 1.0, "Hi.")]), self.FakeInfo())
        with _patch("subtitle_app.transcriber.Transcriber.load_whisper_model",
                    return_value=model):
            self.t.get_duration = MagicMock(return_value=60.0)
            self.t.extract_audio_with_progress = MagicMock(return_value=60.0)
            with tempfile.TemporaryDirectory() as d:
                video = Path(d) / "test.mp4"
                video.write_text("x", encoding="utf-8")
                self.t.transcribe_video(video, Path(d), {**self.base_opts, **opts})
        return model.transcribe.call_args.kwargs.get("language")

    def test_reuse_default_on_and_disabled(self):
        """默认开启：首个检测后同批复用；显式关闭时每文件独立检测"""
        # 默认开启：首个检测后同批复用
        self.assertEqual(self._run(), None)
        self.assertEqual(self.t._cached_auto_lang, "en")
        self.assertEqual(self._run(), "en")
        # 显式关闭 revert 每文件独立检测：不缓存、不复用
        self.t = Transcriber()  # 重置缓存
        self.assertEqual(self._run(reuse_auto_lang=False), None)
        self.assertIsNone(self.t._cached_auto_lang)
        self.assertEqual(self._run(reuse_auto_lang=False), None)


class TestModelCache(unittest.TestCase):
    """模型缓存机制"""

    def setUp(self):
        self.t = Transcriber()

    def test_cache_same_key_reuses(self):
        """相同 key 返回缓存不重复加载；不同 key 创建新实例"""
        with patch("subtitle_app.transcriber._get_whisper_model") as mock_get:
            MockWhisperCls = MagicMock()
            mock_get.return_value = MockWhisperCls
            post = MagicMock()
            model_dir = Path("fake-model")
            m1 = self.t.load_whisper_model(model_dir, "cpu", "int8", post)
            m2 = self.t.load_whisper_model(model_dir, "cpu", "int8", post)
            self.assertIsNotNone(m1)
            self.assertIs(m1, m2)  # 同一个对象
            self.assertEqual(MockWhisperCls.call_count, 1)
            m3 = self.t.load_whisper_model(model_dir, "cuda", "float16", post)
            self.assertIsNotNone(m3)
            self.assertEqual(MockWhisperCls.call_count, 2)


class TestCheckpointIntervalClamp(unittest.TestCase):
    """checkpoint_interval 钳位：0/负数/非法配置会导致 `% 0` 崩溃"""

    def test_zero_negative_and_invalid_clamped(self):
        from subtitle_app.transcriber import _safe_checkpoint_interval
        self.assertEqual(_safe_checkpoint_interval(0), 30)
        self.assertEqual(_safe_checkpoint_interval(-5), 30)
        self.assertEqual(_safe_checkpoint_interval(1), 1)
        self.assertEqual(_safe_checkpoint_interval(30), 30)
        self.assertEqual(_safe_checkpoint_interval(None), 30)
        self.assertEqual(_safe_checkpoint_interval("abc"), 30)
        self.assertEqual(_safe_checkpoint_interval(float("inf")), 30)


if __name__ == "__main__":
    unittest.main()
