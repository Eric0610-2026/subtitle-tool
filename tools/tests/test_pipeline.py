#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pipeline.py 单元测试（适配当前代码，使用 mock 依赖）"""
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from subtitle_app.pipeline import SubtitleWorker
from subtitle_app.config import cfg


def setUpModule():
    # 所有调度测试隔离用户正在运行的服务，单个测试可再覆盖返回值。
    cleanup = patch("subtitle_app.local_service.shutdown_service", return_value=(True, "Hy-MT3 已卸下"))
    cleanup.start()
    unittest.addModuleCleanup(cleanup.stop)


class TestSubtitleWorkerProcManagement(unittest.TestCase):
    """子进程注册/注销/终止"""

    def setUp(self):
        self.w = SubtitleWorker()

    def test_register_unregister_and_missing(self):
        proc = MagicMock()
        proc.poll.return_value = None  # 进程仍在运行
        self.w._register_proc(proc)
        self.assertIn(proc, self.w._active_procs)
        self.w._unregister_proc(proc)
        self.assertNotIn(proc, self.w._active_procs)
        # 注销不存在的进程不报错
        self.w._unregister_proc(MagicMock())

    def test_terminate_all_and_timeout_kill(self):
        proc1 = MagicMock()
        proc1.poll.return_value = None
        proc2 = MagicMock()
        proc2.poll.return_value = 0  # 已退出
        self.w._register_proc(proc1)
        self.w._register_proc(proc2)
        self.w._terminate_all_procs()
        proc1.terminate.assert_called_once()
        proc1.wait.assert_called_once_with(timeout=5)
        proc2.terminate.assert_not_called()  # 已退出，不终止
        # terminate 超时 → kill 兜底
        proc = MagicMock()
        proc.poll.return_value = None
        proc.wait.side_effect = [subprocess.TimeoutExpired("cmd", 5), None]
        self.w._register_proc(proc)
        self.w._terminate_all_procs()
        proc.terminate.assert_called_once()
        self.assertEqual(proc.wait.call_count, 2)  # 第一次 wait 超时，第二次是 kill 后 wait
        proc.kill.assert_called_once()


class TestStartAndStop(unittest.TestCase):
    """启动和停止"""

    @patch("subtitle_app.pipeline.Transcriber")
    def test_start_stop_and_unstarted_safety(self, MockTranscriber):
        w = SubtitleWorker()
        entered = threading.Event()
        release = threading.Event()

        def blocked_run(jobs, opts):
            entered.set()
            release.wait(10)

        with patch.object(w, "_run_impl", side_effect=blocked_run):
            w.start([Path("test.mp4")], {"work_dir": "/tmp", "language": "auto", "post": MagicMock()})
            try:
                self.assertTrue(entered.wait(5))
                self.assertIsNotNone(w.thread)
                self.assertTrue(w.thread.daemon)
                self.assertTrue(w.thread.is_alive())
                w.stop()
                self.assertTrue(w.stop_requested)
            finally:
                release.set()
                w.thread.join(timeout=5)
        self.assertFalse(w.thread.is_alive())
        # 未 start 时 stop 应安全
        w2 = SubtitleWorker()
        try:
            w2.stop()
        except Exception:
            self.fail("stop() on unstarted worker raised exception")

    @patch("subtitle_app.pipeline.threading.Thread")
    def test_start_freezes_task_options(self, MockThread):
        """设置变动只能影响下一次任务，不能修改已提交给 worker 的参数。"""
        thread = MockThread.return_value
        w = SubtitleWorker()
        self.assertFalse(w.stop_requested)
        w.stop()
        self.assertTrue(w.stop_requested)
        options = {"work_dir": "/tmp", "post": MagicMock(), "backup_max_files": 7}

        w.start([Path("test.mp4")], options)

        self.assertFalse(w.stop_requested)
        submitted_options = MockThread.call_args.kwargs["args"][1]
        options["backup_max_files"] = 99
        self.assertEqual(submitted_options["backup_max_files"], 7)
        self.assertIsNot(submitted_options, options)
        thread.start.assert_called_once()


class TestIdxPost(unittest.TestCase):
    """_idx_post 包装器"""

    def setUp(self):
        self.w = SubtitleWorker()

    def test_idx_post_adds_idx_and_passthrough(self):
        post = MagicMock()
        wrapped = self.w._idx_post(post, 3, 10)
        # progress 事件补 idx/total
        wrapped({"type": "progress", "percent": 50})
        post.assert_called_once_with({"type": "progress", "percent": 50, "idx": 3, "total": 10})
        # 非 progress 事件原样透传
        post.reset_mock()
        wrapped({"type": "log", "message": "hello"})
        post.assert_called_once_with({"type": "log", "message": "hello"})


class TestTranscribeStage(unittest.TestCase):
    """_transcribe_stage 函数"""

    def setUp(self):
        self.w = SubtitleWorker()
        self.post = MagicMock()
        self.base_opts = {
            "work_dir": str(Path.cwd()),
            "model_dir": "fake-model",
            "language": "auto",
            "device": "cpu",
            "compute_type": "int8",
            "translate_enabled": False,
            "extract_audio": True,
            "vad_filter": True,
            "skip_completed": False,
            "post": self.post,
            "_is_stopped": lambda: False,
            "_register_proc": MagicMock(),
            "_unregister_proc": MagicMock(),
        }

    @patch("subtitle_app.pipeline.find_tool")
    def test_transcribe_stage_subtitle_only(self, mock_find_tool):
        """已有字幕文件直接返回"""
        mock_find_tool.return_value = None

        with tempfile.TemporaryDirectory() as d:
            srt_file = Path(d) / "test.srt"
            srt_file.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")

            result = self.w._transcribe_stage(srt_file, 1, 1, self.base_opts)

            self.assertIsNotNone(result)
            self.assertEqual(result["source_srt"], srt_file)
            self.assertEqual(result["detected_lang"], "auto")

    @patch("subtitle_app.pipeline.find_tool")
    @patch("subtitle_app.pipeline.Transcriber")
    def test_transcribe_stage_video(self, MockTranscriber, mock_find_tool):
        """视频文件调用 Transcriber.transcribe_video"""
        mock_find_tool.side_effect = ["/usr/bin/ffmpeg", "/usr/bin/ffprobe"]
        mock_transcriber = MagicMock()
        MockTranscriber.return_value = mock_transcriber
        self.w.transcriber = mock_transcriber

        mock_transcriber.transcribe_video.return_value = (Path("/tmp/output.srt"), "en")

        with tempfile.TemporaryDirectory() as d:
            video = Path(d) / "test.mp4"
            video.write_text("fake video content")

            result = self.w._transcribe_stage(video, 1, 1, self.base_opts)

            self.assertIsNotNone(result)
            mock_transcriber.transcribe_video.assert_called_once()

    @patch("subtitle_app.pipeline.find_tool")
    def test_transcribe_stage_missing_and_unsupported(self, mock_find_tool):
        """不存在的文件与不支持格式都应抛出 RuntimeError"""
        mock_find_tool.return_value = None
        with self.assertRaises(RuntimeError):
            self.w._transcribe_stage(Path("/nonexistent/file.mp4"), 1, 1, self.base_opts)
        with tempfile.TemporaryDirectory() as d:
            bad_file = Path(d) / "test.xyz"
            bad_file.write_text("data", encoding="utf-8")
            with self.assertRaises(RuntimeError) as ctx:
                self.w._transcribe_stage(bad_file, 1, 1, self.base_opts)
            self.assertIn("不支持的文件格式", str(ctx.exception))

    def test_stop_requested_during_transcribe(self):
        """停止请求时应返回 None"""
        self.w.stop_requested = True
        with tempfile.TemporaryDirectory() as d:
            srt = Path(d) / "test.srt"
            srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
            result = self.w._transcribe_stage(srt, 1, 1, self.base_opts)
            self.assertIsNone(result)

    @patch("subtitle_app.pipeline.find_tool")
    def test_resume_prefers_matching_state_over_alphabetical_languages(self, find):
        find.return_value = "mock"
        with tempfile.TemporaryDirectory() as d:
            video = Path(d) / "show.mp4"
            video.touch()
            for ext in (".en.srt", ".ja.srt", ".ja.translate_state.json",
                        ".02.en.translate_state.json", ".02.en.srt"):
                video.with_suffix(ext).touch()
            result = self.w._transcribe_stage(video, 1, 1, {**self.base_opts, "skip_completed": True})
            self.assertEqual(result["source_srt"], video.with_suffix(".ja.srt"))
            for requested, expected in (("auto", "ja"), ("ko", "ko")):
                resumed = self.w._transcribe_stage(
                    video, 1, 1, {**self.base_opts, "language": requested, "skip_completed": True})
                self.assertEqual(resumed["detected_lang"], expected)
            video.with_suffix(".ja.translate_state.json").unlink()
            video.with_suffix(".mkv").touch()
            with patch("subtitle_app.pipeline.valid_retry_video", return_value=True):
                self.assertIsNone(self.w._transcribe_stage(
                    video, 1, 1, {**self.base_opts, "skip_completed": True, "translate_enabled": False,
                                  "_completed_paths": {video.resolve()}}))

    @patch("subtitle_app.pipeline.find_tool")
    def test_resume_ignores_generated_files_before_real_source(self, mock_find_tool):
        """排序靠前的大写备份/断点/译文不能抢占续翻源文件。"""
        mock_find_tool.side_effect = ["ffmpeg", "ffprobe"]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            item = root / "test.mp4"
            item.touch()
            (root / "test.translate_state.json").write_text('{"done": {}}', encoding="utf-8")
            for name in ("test.BAK.srt", "test.BACKUP.srt", "test.PARTIAL.srt", "test.TRANSLATED.srt", "test.backup.srt", "test.en.srt"):
                (root / name).write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
            with patch.object(self.w.transcriber, "transcribe_video") as transcribe:
                result = self.w._transcribe_stage(item, 1, 1, {**self.base_opts, "skip_completed": True})
            self.assertEqual(result["source_srt"], root / "test.en.srt")
            transcribe.assert_not_called()

    @patch("subtitle_app.pipeline.find_tool", return_value="mock")
    def test_resume_matches_direct_source_before_unrelated_language(self, _find):
        with tempfile.TemporaryDirectory() as d:
            video = Path(d) / "show.mp4"
            video.touch()
            direct = video.with_suffix(".srt")
            direct.write_text("1\n00:00:00,000 --> 00:00:01,000\nEdited source\n")
            video.with_suffix(".en.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nOther\n")
            state = video.with_suffix(".translate_state.json")
            state.write_text('{"originals": {"0": "Edited source"}}')
            opts = {**self.base_opts, "skip_completed": True, "translate_enabled": True}
            self.assertEqual(self.w._transcribe_stage(video, 1, 1, opts)["source_srt"], direct)
            # 断点对应带语言后缀的原稿时，仍应避开同名的最终字幕。
            state.rename(video.with_suffix(".en.translate_state.json"))
            self.assertEqual(self.w._transcribe_stage(video, 1, 1, opts)["source_srt"],
                             video.with_suffix(".en.srt"))

    @patch("subtitle_app.pipeline.find_tool", return_value="mock")
    @patch("subtitle_app.pipeline.valid_retry_video", return_value=True)
    def test_retry_ignores_state_owned_by_longer_media_name(self, validate, _find):
        with tempfile.TemporaryDirectory() as d:
            video = Path(d) / "show.mp4"
            for suffix in (".mp4", ".mkv", ".srt", ".en.wav", ".en.ja.srt",
                           ".en.translate_state.json", ".en.ja.translate_state.json"):
                video.with_suffix(suffix).touch()
            opts = {**self.base_opts, "skip_completed": True, "_completed_paths": {video.resolve()}}
            self.assertIsNone(self.w._transcribe_stage(video, 1, 1, opts))
            validate.assert_called_once()
            self.assertTrue(self.post.call_args.args[0]["skipped"])

    @patch("subtitle_app.pipeline.find_tool")
    def test_transcribe_stage_skip_completed_with_state(self, mock_find_tool):
        """断点续翻：发现 translate_state.json 时读取已有字幕"""
        mock_find_tool.side_effect = ["/usr/bin/ffmpeg", "/usr/bin/ffprobe"]

        with tempfile.TemporaryDirectory() as d:
            item = Path(d) / "test.mp4"
            item.write_text("fake", encoding="utf-8")
            output_dir = Path(d)  # pipeline 中 video 的 output_dir = item.parent
            # 已有的翻译状态
            state = output_dir / "test.translate_state.json"
            state.write_text('{"done": {"0": "hi"}, "updated_at": "2024-01-01"}', encoding="utf-8")
            # 已有的 SRT（源字幕，使用不同后缀以通过过滤条件）
            existing_srt = output_dir / "test.source.srt"
            existing_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")

            opts = {**self.base_opts, "skip_completed": True}
            result = self.w._transcribe_stage(item, 1, 1, opts)

            self.assertIsNotNone(result)
            # 应发现 translate_state 并进入恢复路径
            self.assertEqual(result["source_srt"], existing_srt)

    @patch("subtitle_app.pipeline.find_tool")
    def test_transcribe_stage_subtitle_not_skipped(self, mock_find_tool):
        """回归：断点续翻时字幕文件不得因"输出文件已存在"被误判为已完成跳过

        done_marker 与输入文件同名（{stem}.srt 就是输入本身），存在性无法
        区分已完成，一律不跳过。
        """
        mock_find_tool.return_value = None
        with tempfile.TemporaryDirectory() as d:
            item = Path(d) / "test.srt"
            item.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
            opts = {**self.base_opts, "skip_completed": True}
            result = self.w._transcribe_stage(item, 1, 1, opts)
            self.assertIsNotNone(result)
            self.assertEqual(result["source_srt"], item)

    @patch("subtitle_app.pipeline.find_tool")
    @patch("subtitle_app.pipeline.Transcriber")
    def test_transcribe_stage_mkv_input_not_skipped(self, MockTranscriber, mock_find_tool):
        """回归：.mkv 输入的完成标记是 {stem}_subbed.mkv，不得误判"已完成"

        旧逻辑 done_marker = {stem}.mkv，对 mkv 输入即输入文件本身，
        必然存在 → 断点续翻永远跳过 mkv 源、失败后无法重试。
        """
        mock_find_tool.side_effect = ["/usr/bin/ffmpeg", "/usr/bin/ffprobe"]
        mock_transcriber = MagicMock()
        MockTranscriber.return_value = mock_transcriber
        self.w.transcriber = mock_transcriber
        mock_transcriber.transcribe_video.return_value = (Path("/tmp/out.srt"), "en")

        with tempfile.TemporaryDirectory() as d:
            item = Path(d) / "test.mkv"
            item.write_bytes(b"")
            opts = {**self.base_opts, "skip_completed": True}
            result = self.w._transcribe_stage(item, 1, 1, opts)
            self.assertIsNotNone(result, "mkv 输入本身不得被当作完成标记跳过")
            mock_transcriber.transcribe_video.assert_called_once()

        # 空文件、有字幕但时长不符、缺少历史记录都不能触发跳过。
        with tempfile.TemporaryDirectory() as d:
            item = Path(d) / "test.mkv"
            item.touch()
            marker = item.with_name("test_subbed.mkv")
            for size, recorded, duration_ok in [(0, True, True), (2048, True, False), (2048, False, True)]:
                marker.write_bytes(b"x" * size)
                mock_find_tool.side_effect = ["ffmpeg", "ffprobe"]
                opts = {**self.base_opts, "skip_completed": True,
                        "_completed_paths": {item.resolve()} if recorded else set()}
                with self.subTest(size=size, recorded=recorded, duration_ok=duration_ok), \
                        patch("subtitle_app.muxer._probe_first_sub_stream", return_value={"codec_name": "subrip"}), \
                        patch("subtitle_app.muxer._verify_duration", return_value=(duration_ok, "")):
                    self.assertIsNotNone(self.w._transcribe_stage(item, 1, 1, opts))

        # 有完成记录且 {stem}_subbed.mkv 验证通过，判定已完成，跳过
        mock_find_tool.side_effect = ["/usr/bin/ffmpeg", "/usr/bin/ffprobe"]
        with tempfile.TemporaryDirectory() as d:
            item = Path(d) / "test.mkv"
            item.write_bytes(b"")
            (Path(d) / "test_subbed.mkv").write_bytes(b"x" * 2048)
            opts = {**self.base_opts, "skip_completed": True}
            opts["_completed_paths"] = {item.resolve()}
            with patch("subtitle_app.muxer._probe_first_sub_stream", return_value={"codec_name": "subrip"}), \
                    patch("subtitle_app.muxer._verify_duration", return_value=(True, "")):
                result = self.w._transcribe_stage(item, 1, 1, opts)
            self.assertIsNone(result)

    @patch("subtitle_app.pipeline.find_tool", return_value="mock")
    def test_retry_validates_recorded_numbered_output_and_target(self, _find):
        with tempfile.TemporaryDirectory() as d:
            item = Path(d) / "movie.mp4"
            item.touch()
            item.with_suffix(".mkv").touch()
            item.with_suffix(".srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n")
            actual = Path(d) / "movie_subbed_2.mkv"
            actual.touch()
            record = dict(path=str(actual), translated=True, target_lang="zh", translation_only=False)
            opts = {**self.base_opts, "skip_completed": True, "translate_enabled": True,
                    "target_lang": "zh", "_completed_paths": {item.resolve()},
                    "_completed_outputs": {str(item.resolve()): record}}
            with patch("subtitle_app.pipeline.valid_retry_video", return_value=True) as verify:
                self.assertIsNone(self.w._transcribe_stage(item, 1, 1, opts))
                verify.assert_called_once_with(item, actual, "mock", "mock")
                for override in ({"target_lang": "en"}, {"translation_only": True}, {"_completed_outputs": {}}):
                    self.assertIsNotNone(self.w._transcribe_stage(item, 1, 1, {**opts, **override}))
                self.assertEqual(verify.call_count, 1)

    @patch("subtitle_app.pipeline.find_tool", return_value="mock")
    @patch("subtitle_app.pipeline.valid_retry_video", return_value=True)
    def test_retry_rechecks_files_after_pause(self, validate, _find):
        with tempfile.TemporaryDirectory() as d:
            item = Path(d) / "movie.mp4"
            output = item.with_suffix(".mkv")
            item.touch()
            output.touch()
            for path in (item, output):
                with self.subTest(changed=path.name):
                    def resume():
                        validate.assert_called_once()
                        path.write_bytes(b"replacement")
                        return False

                    opts = {**self.base_opts, "skip_completed": True,
                            "_completed_paths": {item.resolve()}, "_is_stopped": resume}
                    with self.assertRaisesRegex(RuntimeError, "文件已更改"):
                        self.w._transcribe_stage(item, 1, 1, opts)
                    validate.reset_mock()
            self.assertFalse(any(c.args[0]["type"] == "file_completed" for c in self.post.call_args_list))

    @patch("subtitle_app.pipeline.find_tool")
    def test_transcribe_stage_subtitle_resume_with_state(self, mock_find_tool):
        """断点续翻：字幕文件 + translate_state.json → 直接以输入文件为源续翻"""
        mock_find_tool.return_value = None
        with tempfile.TemporaryDirectory() as d:
            item = Path(d) / "test.srt"
            item.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
            state = Path(d) / "test.translate_state.json"
            state.write_text('{"done": {"0": "hi"}, "updated_at": "2024-01-01"}', encoding="utf-8")
            opts = {**self.base_opts, "skip_completed": True}
            result = self.w._transcribe_stage(item, 1, 1, opts)
            self.assertIsNotNone(result)
            self.assertEqual(result["source_srt"], item)

    @patch("subtitle_app.pipeline.find_tool")
    @patch("subtitle_app.pipeline.Transcriber")
    def test_transcribe_stage_state_filtered_by_stem(self, MockTranscriber, mock_find_tool):
        """断点状态按 stem 过滤：别的视频残留的 translate_state.json 不应让本视频进入续翻"""
        mock_find_tool.side_effect = ["/usr/bin/ffmpeg", "/usr/bin/ffprobe"]
        mock_transcriber = MagicMock()
        MockTranscriber.return_value = mock_transcriber
        self.w.transcriber = mock_transcriber
        mock_transcriber.transcribe_video.return_value = (Path("/tmp/out.srt"), "en")

        with tempfile.TemporaryDirectory() as d:
            item = Path(d) / "test.mp4"
            item.write_text("fake", encoding="utf-8")
            other_state = Path(d) / "other.translate_state.json"
            other_state.write_text('{"done": {"0": "hi"}}', encoding="utf-8")
            opts = {**self.base_opts, "skip_completed": True}
            result = self.w._transcribe_stage(item, 1, 1, opts)
            # 未进入恢复路径（has_state=False）→ 走正常转写流程
            self.assertIsNotNone(result)
            mock_transcriber.transcribe_video.assert_called_once()
        # 其他视频的 state 不算本视频的断点：mkv 已存在时应正常跳过（不被 state 卡住）
        mock_find_tool.side_effect = ["/usr/bin/ffmpeg", "/usr/bin/ffprobe"]
        with tempfile.TemporaryDirectory() as d:
            item = Path(d) / "test.mp4"
            item.write_text("fake", encoding="utf-8")
            (Path(d) / "test.mkv").write_bytes(b"x" * 2048)  # 完成标记
            other_state = Path(d) / "other.translate_state.json"
            other_state.write_text('{"done": {"0": "hi"}}', encoding="utf-8")
            opts = {**self.base_opts, "skip_completed": True}
            opts["_completed_paths"] = {item.resolve()}
            with patch("subtitle_app.muxer._probe_first_sub_stream", return_value={"codec_name": "subrip"}), \
                    patch("subtitle_app.muxer._verify_duration", return_value=(True, "")):
                result = self.w._transcribe_stage(item, 1, 1, opts)
            self.assertIsNone(result)  # 已完成，跳过
        skips = [c[0][0] for c in self.post.call_args_list
                 if c[0][0].get("message", "").startswith("跳过")]
        self.assertTrue(skips)

    @patch("subtitle_app.pipeline.find_tool")
    @patch("subtitle_app.pipeline.Transcriber")
    def test_transcribe_stage_resume_ignores_other_video_subtitle(self, MockTranscriber, mock_find_tool):
        """断点续翻候选按 stem 过滤：不会拿别的视频的字幕续翻本视频"""
        mock_find_tool.side_effect = ["/usr/bin/ffmpeg", "/usr/bin/ffprobe"]
        mock_transcriber = MagicMock()
        MockTranscriber.return_value = mock_transcriber
        self.w.transcriber = mock_transcriber
        mock_transcriber.transcribe_video.return_value = (Path("/tmp/out.srt"), "en")

        with tempfile.TemporaryDirectory() as d:
            item = Path(d) / "test.mp4"
            item.write_text("fake", encoding="utf-8")
            state = Path(d) / "test.translate_state.json"
            state.write_text('{"done": {"0": "hi"}}', encoding="utf-8")
            # 别的视频的字幕：stem 不匹配，不得被选为续翻源
            other_srt = Path(d) / "other.source.srt"
            other_srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
            opts = {**self.base_opts, "skip_completed": True}
            result = self.w._transcribe_stage(item, 1, 1, opts)

        self.assertIsNotNone(result)
        # 未找到本视频的源字幕 → 重新转写，而不是拿别的视频的字幕续翻
        mock_transcriber.transcribe_video.assert_called_once()


class TestRun(unittest.TestCase):
    """_run 完整流水线"""

    def setUp(self):
        self.w = SubtitleWorker()
        self.post = MagicMock()

    @patch("subtitle_app.pipeline.translate_stage")
    @patch("subtitle_app.pipeline.find_tool")
    def test_run_serial_and_parallel_complete(self, mock_find_tool, mock_translate):
        """串行（concurrency=1）与并行（concurrency=2）完成后都发出 done 事件"""
        mock_find_tool.return_value = None
        for concurrency in (1, 2):
            with self.subTest(concurrency=concurrency):
                self.post.reset_mock()
                mock_translate.reset_mock()
                with tempfile.TemporaryDirectory() as d:
                    srt = Path(d) / "test.srt"
                    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
                    self.w._run([srt], self._make_opts(concurrency))
                    mock_translate.assert_called_once()
                done_calls = [c for c in self.post.call_args_list
                              if c[0][0].get("type") == "done"]
                self.assertTrue(len(done_calls) >= 1)


    @patch("subtitle_app.pipeline.translate_stage")
    @patch("subtitle_app.pipeline.find_tool")
    def test_tool_lookup_is_shared_only_within_one_batch(self, find, translate):
        with tempfile.TemporaryDirectory() as d:
            inputs = [Path(d) / f"clip{i}.srt" for i in range(4)]
            for path in inputs:
                path.touch()
            opts = self._make_opts(1)
            for tool, expected in ((None, 4), ("new-tool.exe", 2)):
                find.reset_mock()
                translate.reset_mock()
                find.return_value = tool
                self.w._run(inputs, opts)
                self.assertEqual(find.call_count, expected)
                self.assertEqual([call.args[0]["_ffmpeg"] for call in translate.call_args_list],
                                 [tool] * len(inputs))

    @patch("subtitle_app.pipeline.translate_stage")
    @patch("subtitle_app.pipeline.find_tool")
    def test_run_parallel_reports_translation_error_after_stream_end(self, mock_find_tool, mock_translate):
        """_STREAM_END 提前结束消费循环时，仍应上报翻译 future 的异常"""
        mock_find_tool.return_value = None
        mock_translate.side_effect = RuntimeError("translation failed")
        opts = self._make_opts(2)

        with tempfile.TemporaryDirectory() as d:
            srt = Path(d) / "test.srt"
            srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")

            self.w._run([srt], opts)

        errors = [c[0][0] for c in self.post.call_args_list
                  if c[0][0].get("type") == "error"]
        self.assertTrue(errors, "并行翻译异常应发出 error 事件")
        self.assertIn("translation failed", errors[0]["message"])

    @patch.object(SubtitleWorker, "_run_staged", side_effect=TypeError("config 类型异常"))
    def test_run_top_level_exception_posts_error(self, mock_staged):
        """回归：逐文件 try 之外的意外异常必须发 error 事件，不能静默杀死线程

        否则 UI 永远收不到 done/error，按钮永久卡在"运行中"。
        """
        with tempfile.TemporaryDirectory() as d:
            job = Path(d) / "test.mp4"
            job.write_text("fake", encoding="utf-8")
            self.w._run([job], self._make_opts(2))
        errors = [c[0][0] for c in self.post.call_args_list
                  if c[0][0].get("type") == "error"]
        self.assertTrue(errors, "顶层异常应兜底发出 error 事件")
        self.assertIn("config 类型异常", errors[0]["message"])

    def _make_opts(self, concurrency: int) -> dict:
        """构造 _run 所需的 opts（与现有测试保持一致）"""
        return {
            "work_dir": str(Path.cwd()),
            "model_dir": "fake",
            "language": "auto",
            "device": "cpu",
            "compute_type": "int8",
            "translate_enabled": False,
            "extract_audio": True,
            "vad_filter": True,
            "skip_completed": False,
            "post": self.post,
            "concurrency": concurrency,
            "_is_stopped": lambda: False,
            "_register_proc": MagicMock(),
            "_unregister_proc": MagicMock(),
        }

    @patch("subtitle_app.pipeline.translate_stage")
    def test_run_stop_is_not_error(self, mock_translate):
        """回归：串行/并行用户停止时，转写线程的「用户停止」异常不得报为 error"""
        for concurrency, files in ((1, ["test.mp4"]), (2, ["test.mp4", "test2.mp4"])):
            with self.subTest(concurrency=concurrency):
                self.w.stop_requested = True
                self.post.reset_mock()
                with patch.object(SubtitleWorker, "_transcribe_stage",
                                  side_effect=RuntimeError("用户停止")):
                    self.w._run([Path(f) for f in files], self._make_opts(concurrency))
                types = [c[0][0].get("type") for c in self.post.call_args_list]
                self.assertNotIn("error", types, "停止不应发出 error 事件")
                self.assertIn("done", types, "停止应发出 done 事件")
                self.w.stop_requested = False
        # 停止时 done 事件带 stopped=True，供 UI 区分停止与完成
        for concurrency in (1, 2):
            with self.subTest(concurrency=concurrency):
                self.w.stop_requested = True
                self.post.reset_mock()
                with patch.object(SubtitleWorker, "_transcribe_stage", return_value=None):
                    self.w._run([Path("test.mp4")], self._make_opts(concurrency))
                done = [c[0][0] for c in self.post.call_args_list
                        if c[0][0].get("type") == "done"]
                self.assertTrue(done)
                self.assertTrue(done[0].get("stopped"), "停止的 done 事件应带 stopped=True")
                self.w.stop_requested = False

    @patch("subtitle_app.pipeline.find_tool", return_value="mock")
    @patch("subtitle_app.pipeline.translate_stage")
    def test_stop_during_retry_validation_does_not_complete_the_file(self, translate, _find):
        def validate(*args):
            self.w.stop_requested = True
            return True

        with tempfile.TemporaryDirectory() as d, \
                patch("subtitle_app.pipeline.valid_retry_video", side_effect=validate) as verify:
            item = Path(d) / "done.mp4"
            item.touch()
            item.with_suffix(".mkv").touch()
            opts = self._make_opts(1)
            opts.update(skip_completed=True, _completed_paths={item.resolve()})
            self.w._run([item], opts)
        verify.assert_called_once()
        translate.assert_not_called()
        events = [call.args[0] for call in self.post.call_args_list]
        self.assertFalse(any(e["type"] in {"file_completed", "counter", "file_failed"} for e in events))
        self.assertTrue(events[-1]["stopped"])

    @patch("subtitle_app.pipeline.translate_stage")
    @patch("subtitle_app.pipeline.find_tool")
    def test_run_serial_failure_handling(self, mock_find_tool, mock_translate):
        """串行失败处理：部分失败 → done 带失败数；全部失败 → error 事件"""
        # 部分失败：一个文件失败不中断整批
        mock_find_tool.return_value = None
        with tempfile.TemporaryDirectory() as d:
            good = Path(d) / "good.srt"
            good.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
            bad = Path(d) / "bad.xyz"  # 不支持格式 → 单文件失败
            bad.write_text("...", encoding="utf-8")
            self.w._run([good, bad], self._make_opts(1))

        events = [c[0][0] for c in self.post.call_args_list]
        types = [e.get("type") for e in events]
        self.assertNotIn("error", types, "部分失败不应发出整体 error 事件")
        done = [e for e in events if e.get("type") == "done"]
        self.assertEqual(len(done), 1)
        self.assertIn("1 个文件转写失败", done[0]["message"])
        err_logs = [e for e in events if e.get("type") == "log" and e.get("level") == "ERROR"]
        self.assertTrue(err_logs, "失败文件应有 ERROR 级日志")
        self.assertIn("bad.xyz", err_logs[0]["message"])
        # 成功的文件仍被处理
        mock_translate.assert_called()
        # 全部失败 → 发 error 事件而不是"完成"
        self.post.reset_mock()
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.xyz"
            bad.write_text("...", encoding="utf-8")
            self.w._run([bad], self._make_opts(1))
        events = [c[0][0] for c in self.post.call_args_list]
        types = [e.get("type") for e in events]
        self.assertIn("error", types)
        self.assertNotIn("done", types)

    @patch("subtitle_app.pipeline.translate_stage")
    @patch("subtitle_app.pipeline.find_tool")
    def test_run_parallel_partial_translate_failure_continues(self, mock_find_tool, mock_translate):
        """并行：翻译阶段部分失败 → 不发整体 error，done 带失败数"""
        mock_find_tool.return_value = None

        def side_effect(result, opts, post):
            if result["item"].name == "bad.srt":
                raise RuntimeError("translation failed")

        mock_translate.side_effect = side_effect
        with tempfile.TemporaryDirectory() as d:
            good = Path(d) / "good.srt"
            good.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
            bad = Path(d) / "bad.srt"
            bad.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
            self.w._run([good, bad], self._make_opts(2))

        events = [c[0][0] for c in self.post.call_args_list]
        types = [e.get("type") for e in events]
        self.assertNotIn("error", types, "部分失败不应发出整体 error 事件")
        done = [e for e in events if e.get("type") == "done"]
        self.assertTrue(done)
        self.assertIn("1 个文件翻译失败", done[-1]["message"])

    @patch("subtitle_app.pipeline.translate_stage")
    @patch("subtitle_app.pipeline.find_tool")
    def test_run_same_stem_conflict_and_subtitle_ok(self, mock_find_tool, mock_translate):
        """同目录 a.mp4 + a.mkv 冲突报错；a.mp4 + a.srt 是正常用法不冲突"""
        opts = self._make_opts(1)
        with tempfile.TemporaryDirectory() as d:
            a = Path(d) / "a.mp4"
            a.write_bytes(b"")
            b = Path(d) / "a.mkv"
            b.write_bytes(b"")
            self.w._run([a, b], opts)
        errors = [c[0][0] for c in self.post.call_args_list
                  if c[0][0].get("type") == "error"]
        self.assertTrue(errors)
        self.assertIn("覆盖", errors[0]["message"])
        # a.mp4 + a.srt 是正常用法（字幕作为源文件），不应判为冲突
        mock_find_tool.return_value = None
        self.post.reset_mock()
        with tempfile.TemporaryDirectory() as d:
            a = Path(d) / "a.mp4"
            a.write_bytes(b"")
            s = Path(d) / "a.srt"
            s.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
            self.w._run([a, s], self._make_opts(1))
        types = [c[0][0].get("type") for c in self.post.call_args_list]
        self.assertNotIn("error", types, "字幕+视频同 stem 不应判冲突")

    def test_find_stem_conflicts_case_insensitive(self):
        """Windows 文件名大小写不敏感：a.mp4 与 A.mkv 输出会互相覆盖，应判冲突"""
        conflicts = SubtitleWorker._find_stem_conflicts(
            [Path("/d/a.mp4"), Path("/d/A.MKV")])
        self.assertEqual(len(conflicts), 1)
        # 同一文件重复添加不误报
        self.assertEqual(SubtitleWorker._find_stem_conflicts(
            [Path("/d/a.mp4"), Path("/d/a.mp4")]), [])
        # 字幕是源文件，不参与冲突
        self.assertEqual(SubtitleWorker._find_stem_conflicts(
            [Path("/d/a.mp4"), Path("/d/a.srt")]), [])

    @patch("subtitle_app.pipeline.translate_stage")
    @patch("subtitle_app.local_service.shutdown_service", return_value=(True, "Hy-MT3 已卸下"))
    @patch("subtitle_app.pipeline.find_tool", return_value="fake")
    def test_run_staged_releases_whisper_and_forces_auto_embed(self, _tools, mock_shutdown, mock_translate):
        """阶段批量：转写后释放 Whisper 显存；转写前清理本地 Hy-MT3；
        阶段 2 顺序执行，pause_before_embed 逐文件生效；
        服务关闭失败时发 WARNING 提示"""
        mock_translate.return_value = None

        def transcribe(item, output_dir, opts):
            mock_shutdown.assert_called_once()
            return item.with_suffix(".srt"), "en"

        self.w.transcriber.transcribe_video = MagicMock(side_effect=transcribe)
        releases = []
        self.w.transcriber.release_model = lambda: releases.append(1)

        opts = self._make_opts(concurrency=2)
        opts["translate_enabled"] = True
        opts["pause_before_embed"] = True

        with tempfile.TemporaryDirectory() as d:
            files = [Path(d) / f"f{i}.mp4" for i in range(2)]
            for p in files:
                p.write_bytes(b"")
            self.w._run(files, opts)

        # 阶段切换释放 Whisper 显存
        self.assertTrue(releases, "进入翻译阶段前应释放 Whisper 显存")
        # 转写阶段前应关闭本机翻译服务（含已核实的外部服务）
        mock_shutdown.assert_called_once()
        # 阶段 2 顺序执行：translate_stage 逐文件调用且 pause_before_embed 保留
        self.assertTrue(mock_translate.call_count >= 2)
        for call in mock_translate.call_args_list:
            self.assertTrue(call[0][1]["pause_before_embed"],
                            "顺序执行时应保留逐文件预览暂停")
        # 无法关闭服务时继续转写，但明确提示资源尚未释放。
        self.post.reset_mock()
        mock_shutdown.reset_mock()
        mock_shutdown.return_value = (False, "权限不足，服务仍在运行")
        mock_translate.reset_mock()
        with tempfile.TemporaryDirectory() as d:
            srt = Path(d) / "a.mp4"
            srt.write_bytes(b"")
            self.w._run([srt], opts)
        warns = [c[0][0] for c in self.post.call_args_list
                 if c[0][0].get("level") == "WARNING"]
        self.assertTrue(warns, "服务关闭失败时应发出 WARNING 提示")
        self.assertIn("权限不足", warns[0]["message"])

    @patch("subtitle_app.pipeline.find_tool", return_value="fake")
    @patch("subtitle_app.pipeline.translate_stage")
    @patch("subtitle_app.pipeline.valid_retry_video", return_value=True)
    @patch("subtitle_app.local_service.shutdown_service")
    def test_retry_without_whisper_preserves_service(self, shutdown, validate, translate, _tools):
        opts = self._make_opts(concurrency=1)
        with tempfile.TemporaryDirectory() as d:
            item = Path(d) / "done.mp4"
            item.touch()
            item.with_suffix(".mkv").touch()
            opts.update(skip_completed=True, _completed_paths={item.resolve()})
            self.w.transcriber.transcribe_video = MagicMock()
            self.w.transcriber.release_model = MagicMock()
            self.w._run([item], opts)
            validate.assert_called_once()
            translate.assert_not_called()
            self.assertTrue(any(c.args[0].get("skipped") for c in self.post.call_args_list))

            existing = Path(d) / "existing.mp4"
            resume = Path(d) / "resume.mp4"
            for media in (existing, resume):
                media.touch()
                media.with_suffix(".en.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n")
            resume.with_suffix(".en.translate_state.json").touch()
            opts.update(translate_enabled=True)
            self.w._run([existing, resume], opts)
            self.assertEqual(translate.call_count, 2)
            self.w.transcriber.transcribe_video.assert_not_called()
            shutdown.assert_not_called()

    def test_transcribe_preparation_closes_service_without_translation(self):
        with patch("subtitle_app.local_service.shutdown_service", return_value=(True, "已卸下")) as stop:
            self.w._prepare_transcribe_phase({"translate_enabled": False}, self.post)
        stop.assert_called_once()

    @patch("subtitle_app.pipeline.translate_stage")
    @patch("subtitle_app.pipeline.find_tool")
    def test_run_counter_reports_true_counts(self, mock_find_tool, mock_translate):
        """counter 事件上报真实完成计数（转写完 2 个文件 → generated=2）"""
        mock_find_tool.return_value = None
        with tempfile.TemporaryDirectory() as d:
            for name in ("a.srt", "b.srt"):
                p = Path(d) / name
                p.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
            self.w._run([Path(d) / "a.srt", Path(d) / "b.srt"], self._make_opts(2))
        counters = [c[0][0] for c in self.post.call_args_list
                    if c[0][0].get("type") == "counter"]
        self.assertTrue(counters, "应有 counter 事件")
        last = counters[-1]
        self.assertEqual(last["generated"], 2, "已转写计数应为真实完成数 2")
        self.assertEqual(last["total"], 2)
        # translate_stage 被测试 mock，翻译完成计数由 translate_only 内部上报，
        # 此处为 0 是预期（bumper 逻辑单独测试）

    def test_translated_bumper(self):
        """_bump_translated 回调：已翻译 +1 并携带缓存数广播 counter"""
        post = MagicMock()
        bump = self.w._make_translated_bumper(post, 5)
        bump(7)
        ev = post.call_args[0][0]
        self.assertEqual(ev, {"type": "counter", "generated": 0,
                              "translated": 1, "total": 5, "cache": 7})
        bump()
        ev = post.call_args[0][0]
        self.assertEqual(ev["translated"], 2)
        self.assertEqual(ev["cache"], 0)


if __name__ == "__main__":
    unittest.main()
