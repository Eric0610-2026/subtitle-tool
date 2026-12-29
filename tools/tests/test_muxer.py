#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""muxer.py 单元测试"""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from subtitle_app.srt_utils import SubtitleBlock
from subtitle_app.muxer import _MediaInfo


class TestSanitizeSrtForMux(unittest.TestCase):
    """_sanitize_srt_for_mux"""

    def _make_srt(self, path: Path, blocks=None):
        if blocks is None:
            blocks = [SubtitleBlock(1, 1.0, 3.0, "Hello"),
                      SubtitleBlock(2, 3.5, 6.0, "World")]
        from subtitle_app.srt_utils import write_srt
        write_srt(path, blocks, [b.text for b in blocks])
        return path

    def test_clean_empty_nonexistent(self):
        """正常文件原样返回；空文件/不存在文件同样返回原路径"""
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "test.srt"
            self._make_srt(p)
            from subtitle_app.muxer import _sanitize_srt_for_mux
            result = _sanitize_srt_for_mux(p)
            self.assertEqual(result, p)  # 未修改，返回原路径
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "empty.srt"
            p.write_text("", encoding="utf-8")
            from subtitle_app.muxer import _sanitize_srt_for_mux
            result = _sanitize_srt_for_mux(p)
            self.assertEqual(result, p)
        from subtitle_app.muxer import _sanitize_srt_for_mux
        result = _sanitize_srt_for_mux(Path("nonexistent.srt"))
        self.assertEqual(result, Path("nonexistent.srt"))

    def test_trailing_blank_block_is_sanitized(self):
        """末尾空白文本块必须被净化过滤，不能误判为未变化而返回原文件"""
        from subtitle_app.srt_utils import parse_srt
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "blank_tail.srt"
            # 直接写原始 SRT：第一块正常，末尾块文本为空白行（strip 后为空）
            p.write_text(
                "1\n00:00:01,000 --> 00:00:02,000\nHello\n"
                "\n"
                "2\n00:00:03,000 --> 00:00:04,000\n   \n",
                encoding="utf-8",
            )
            from subtitle_app.muxer import _sanitize_srt_for_mux
            existing = p.with_suffix(".mux.sanitized.srt")
            existing.write_text("existing")
            result = _sanitize_srt_for_mux(p)
            self.assertEqual(existing.read_text(), "existing")
            self.assertNotEqual(result, p)  # 必须走净化写出，而不是返回原文件
            cleaned = parse_srt(result)
            self.assertEqual(len(cleaned), 1)
            self.assertEqual(cleaned[0].text, "Hello")
            self.assertEqual(cleaned[0].start, 1.0)
            self.assertEqual(cleaned[0].end, 2.0)

    def test_encoding_only_conversion_preserves_manual_formatting(self):
        from subtitle_app.muxer import _sanitize_srt_for_mux

        content = "17\n00:00:01,000 --> 00:00:04,000\n第一行\n第二行\n"
        for encoding in ("gbk", "utf-16", "utf-16-be", "utf-32"):
            with self.subTest(encoding=encoding), tempfile.TemporaryDirectory() as d:
                source = Path(d) / "手工.srt"
                original = content.encode(encoding)
                source.write_bytes(original)
                converted = _sanitize_srt_for_mux(source)
                self.assertNotEqual(source, converted)
                self.assertEqual(converted.read_text(encoding="utf-8"), content)
                self.assertEqual(source.read_bytes(), original)


class TestEmbedTemporaryCleanup(unittest.TestCase):
    def test_concurrent_output_is_preserved_and_stopped_or_short_output_is_discarded(self):
        from subtitle_app import muxer

        for mode in ("cancel", "cancel_after_probe", "short", "crash", "unverified", "success"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                video, sub, target = (root / f"clip.{ext}" for ext in ("mp4", "srt", "mkv"))
                video.write_bytes(b"source")
                sub.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
                stopped = False

                def run(cmd, *args):
                    nonlocal stopped
                    self.assertNotEqual(Path(cmd[-1]), target)
                    self.assertFalse(target.exists())
                    target.write_bytes(b"other process")
                    Path(cmd[-1]).write_bytes(b"x" * (32 if mode == "short" else 2048))
                    if mode == "crash":
                        raise OSError("write failed")
                    stopped = mode == "cancel"
                    return MagicMock(returncode=0), "", ""

                def verify(*args, **kwargs):
                    nonlocal stopped
                    stopped = mode == "cancel_after_probe"
                    return mode != "unverified", "verified"

                with patch.object(muxer, "_run_ffmpeg", side_effect=run), \
                        patch.object(muxer, "_verify_duration", side_effect=verify):
                    output, trusted = muxer.embed_subtitles_to_video(
                        video, sub, "mock", [].append, stop_check=lambda: stopped, keep_unverified=False)
                self.assertEqual(target.read_bytes(), b"other process")
                self.assertEqual(trusted, mode == "success")
                self.assertEqual(output, root / "clip_subbed.mkv" if trusted else None)
                self.assertCountEqual(root.iterdir(), [video, sub, target] + ([output] if trusted else []))

    def test_temporary_files_removed_on_success_fallback_timeout_and_error(self):
        from subtitle_app import muxer

        for mode in ("success", "fallback", "timeout", "error", "failure"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                video, srt, sanitized, remux = [root / name for name in (
                    "movie.ts", "movie.srt", "sanitized.srt", "remux.tmp.mkv")]
                for path in (video, srt, sanitized, remux):
                    path.write_bytes(b"source")
                calls = []

                def run(cmd, *args):
                    calls.append(cmd)
                    if mode == "error":
                        raise RuntimeError("ffmpeg failed")
                    if mode == "failure" or (mode == "fallback" and len(calls) == 1):
                        return MagicMock(returncode=1), "", "failed"
                    Path(cmd[-1]).write_bytes(b"output" * 1024)
                    if mode == "timeout":
                        return None
                    return MagicMock(returncode=0), "", ""

                with patch.object(muxer, "_sanitize_srt_for_mux", return_value=sanitized), \
                        patch.object(muxer, "_remux_ts_to_mkv", return_value=remux), \
                        patch.object(muxer, "_run_ffmpeg", side_effect=run), \
                        patch.object(muxer, "_verify_duration", return_value=(True, "ok")):
                    output, trusted = muxer.embed_subtitles_to_video(video, srt, "ffmpeg", lambda e: None)
                self.assertFalse(sanitized.exists())
                self.assertFalse(remux.exists())
                self.assertTrue(video.exists())
                self.assertTrue(srt.exists())
                self.assertEqual(trusted, mode in ("success", "fallback"))
                self.assertEqual(output is not None, mode in ("success", "fallback", "timeout"))


class TestCandidateIntegrity(unittest.TestCase):
    def test_changed_candidate_never_becomes_a_verified_video(self):
        from subtitle_app import muxer

        for operation in ("embed", "convert", "strip"):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                video = root / ("movie.mp4" if operation == "strip" else "movie.mkv")
                video.write_bytes(b"original")
                sub = root / "movie.srt"
                sub.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")

                def run(cmd, *args, **kwargs):
                    Path(cmd[-1]).write_bytes(b"x" * 2048)
                    return MagicMock(returncode=0), "", ""

                def verify(video_path, candidate, *args, **kwargs):
                    # 探测结果属于旧内容。即使新文件也超过最小体积，也不可沿用结果。
                    candidate.write_bytes(b"replacement" * 512)
                    return True, "ok"

                with patch.object(muxer, "_resolve_probe", return_value="probe"), \
                        patch.object(muxer, "_probe_media", return_value=_MediaInfo(12, 1, 1, [{}])), \
                        patch.object(muxer, "_run_ffmpeg", side_effect=run), \
                        patch.object(muxer, "_verify_duration", side_effect=verify) as probe:
                    if operation == "embed":
                        result = muxer.embed_subtitles_to_video(video, sub, "mock", [].append)
                    else:
                        result = muxer.convert_to_mp4(video, "mock", [].append)
                probe.assert_called_once()
                self.assertEqual(result, (None, False))
                self.assertEqual(video.read_bytes(), b"original")
                self.assertCountEqual(root.iterdir(), [video, sub])


class TestFindSiblingProbe(unittest.TestCase):
    """_find_sibling_probe"""

    def test_finds_sibling_or_none(self):
        with tempfile.TemporaryDirectory() as d:
            from subtitle_app.muxer import _find_sibling_probe
            # 子目录隔离各场景，避免同名 probe 干扰
            exe = Path(d) / "exe"; exe.mkdir()
            (exe / "ffmpeg.exe").write_text("dummy")
            (exe / "ffprobe.exe").write_text("dummy")
            self.assertEqual(_find_sibling_probe(str(exe / "ffmpeg.exe")),
                             str(exe / "ffprobe.exe"))
            bare = Path(d) / "bare"; bare.mkdir()
            (bare / "ffmpeg").write_text("dummy")
            (bare / "ffprobe").write_text("dummy")
            self.assertEqual(_find_sibling_probe(str(bare / "ffmpeg")),
                             str(bare / "ffprobe"))
            solo = Path(d) / "solo"; solo.mkdir()
            (solo / "ffmpeg2.exe").write_text("dummy")
            self.assertIsNone(_find_sibling_probe(str(solo / "ffmpeg2.exe")))


class TestProbeMedia(unittest.TestCase):
    @patch("subtitle_app.muxer.subprocess.run")
    def test_collects_streams_and_validates_duration(self, run):
        from subtitle_app.muxer import _probe_media

        path = Path("test.mp4")
        self.assertIsNone(_probe_media(path, None))
        run.assert_not_called()
        streams = [{"codec_type": kind} for kind in ("video", "audio", "audio", "subtitle", "subtitle", "subtitle")]
        for value in ("123.456", None, "N/A", "nan", "inf", "-inf", "0", "-1"):
            with self.subTest(duration=value):
                data = {"streams": streams, "format": {"duration": value}}
                run.return_value = MagicMock(returncode=0, stdout=json.dumps(data))
                info = _probe_media(path, "ffprobe.exe")
                self.assertEqual((info.videos, info.audios, len(info.subtitles)), (1, 2, 3))
                self.assertEqual(info.duration, 123.456 if value == "123.456" else None)
        run.return_value = MagicMock(returncode=1, stdout="{}")
        self.assertIsNone(_probe_media(Path("nonexistent.mp4"), "ffprobe.exe"))
        for exc in (FileNotFoundError(), subprocess.TimeoutExpired("ffprobe", 30)):
            run.side_effect = exc
            self.assertIsNone(_probe_media(path, "ffprobe.exe"))

    @patch("subtitle_app.muxer.subprocess.run")
    def test_unknown_streams_never_count_as_subtitle_free(self, run):
        from subtitle_app.muxer import convert_to_mp4

        with tempfile.TemporaryDirectory() as directory, patch("subtitle_app.muxer._run_ffmpeg") as ffmpeg:
            video = Path(directory) / "test.mp4"
            video.write_bytes(b"original")
            for result in ("", "{}", "[]", '{"streams":null}', '{"streams":[{}]}', '{"streams":[]}'):
                with self.subTest(response=result), patch("subtitle_app.muxer._resolve_probe", return_value="probe"):
                    run.return_value = MagicMock(returncode=0, stdout=result)
                    self.assertEqual(convert_to_mp4(video, "mock", [].append), (None, False))
                    self.assertEqual(video.read_bytes(), b"original")
            ffmpeg.assert_not_called()


class TestVerifyDuration(unittest.TestCase):
    """_verify_duration"""

    def setUp(self):
        self._probe_patcher = patch("subtitle_app.muxer._probe_media")
        self.mock_probe = self._probe_patcher.start()
        self._sibling_patcher = patch("subtitle_app.muxer._resolve_probe")
        self.mock_sibling = self._sibling_patcher.start()
        self.mock_sibling.return_value = "ffprobe.exe"

    def tearDown(self):
        self._probe_patcher.stop()
        self._sibling_patcher.stop()

    def test_equal_duration_still_requires_video_audio_and_expected_subtitle_tracks(self):
        from subtitle_app.muxer import _verify_duration
        original = _MediaInfo(18.0, 1, 2, [])
        srt = [{"codec_name": "subrip"}]
        for ext, videos, audios, subtitles, valid in (
                ("mkv", 0, 2, srt, False), ("mkv", 1, 1, srt, False),
                ("mkv", 1, 2, [], False), ("mkv", 1, 2, [{"codec_name": "ass"}], False),
                ("mkv", 1, 2, srt, True), ("mp4", 1, 2, srt, False), ("mp4", 1, 2, [], True)):
            with self.subTest(ext=ext, videos=videos, audios=audios, subtitles=subtitles):
                self.mock_probe.side_effect = [original, _MediaInfo(18.0, videos, audios, subtitles)]
                self.assertEqual(_verify_duration(Path("in.ts"), Path(f"out.{ext}"), "mock")[0], valid)

    def test_verify_duration_cases(self):
        """时长验证各分支：通过/偏低/短视频跳过/无 ffprobe/缺时长"""
        from subtitle_app.muxer import _verify_duration
        def media_pair(src, out):
            return [_MediaInfo(src, 1, 1, []), _MediaInfo(out, 1, 1, [{"codec_name": "subrip"}])]

        # 98% 会丢失 2s：旧比例阈值允许通过，新规则必须保留源文件。
        self.mock_probe.side_effect = media_pair(100.0, 98.0)
        passed, msg = _verify_duration(Path("test.mp4"), Path("test.mkv"),
                                       "ffmpeg.exe")
        self.assertFalse(passed)
        self.assertIn("98%", msg)
        # 偏低（50% < 95%）
        self.mock_probe.side_effect = media_pair(100.0, 50.0)
        passed, msg = _verify_duration(Path("test.mp4"), Path("test.mkv"),
                                       "ffmpeg.exe")
        self.assertFalse(passed)
        self.assertIn("50%", msg)
        # 短视频（< 10s）完整输出仍通过
        self.mock_probe.side_effect = media_pair(5.0, 5.0)
        passed, msg = _verify_duration(Path("test.mp4"), Path("test.mkv"),
                                       "ffmpeg.exe")
        self.assertTrue(passed)
        # 回归：短源严重截断（8s 源只剩 1s）不得通过——旧逻辑直接跳过验证，
        # 残缺 MKV 被判"可信"导致原视频被删
        self.mock_probe.side_effect = media_pair(8.0, 1.0)
        passed, msg = _verify_duration(Path("test.mp4"), Path("test.mkv"),
                                       "ffmpeg.exe")
        self.assertFalse(passed)
        # 短源丢失半秒也必须保留源文件。
        self.mock_probe.side_effect = media_pair(8.0, 7.5)
        passed, msg = _verify_duration(Path("test.mp4"), Path("test.mkv"),
                                       "ffmpeg.exe")
        self.assertFalse(passed)
        # 无 ffprobe → 失败
        self.mock_sibling.return_value = None
        passed, msg = _verify_duration(Path("test.mp4"), Path("test.mkv"),
                                       "ffmpeg.exe")
        self.assertFalse(passed)
        self.mock_sibling.return_value = "ffprobe.exe"
        # 缺时长（None）→ 失败
        self.mock_probe.side_effect = media_pair(None, 50.0)
        passed, msg = _verify_duration(Path("test.mp4"), Path("test.mkv"),
                                       "ffmpeg.exe")
        self.assertFalse(passed)


class TestBuildEmbedCmd(unittest.TestCase):
    """_build_embed_cmd"""

    def test_builds_embed_command(self):
        with tempfile.TemporaryDirectory() as d:
            video = Path(d) / "test.mp4"
            srt = Path(d) / "test.srt"
            mkv = Path(d) / "test.mkv"
            from subtitle_app.muxer import _build_embed_cmd
            cmd = _build_embed_cmd("ffmpeg.exe", video, srt, mkv)
        # 基础结构
        self.assertEqual(cmd[0], "ffmpeg.exe")
        self.assertIn("-y", cmd)
        self.assertIn(str(video), cmd)
        self.assertIn(str(srt), cmd)
        self.assertIn(str(mkv), cmd)
        self.assertIn("-c:v", cmd)
        self.assertIn("copy", cmd)
        # map 参数：视频/音频/字幕三个输入
        idx_v = cmd.index("-map")
        self.assertEqual(cmd[idx_v + 1], "0:v?")
        self.assertEqual(cmd[idx_v + 3], "0:a?")
        self.assertEqual(cmd[idx_v + 5], "1")


class TestCleanupFile(unittest.TestCase):
    """_cleanup_file"""

    def test_cleanup_noop_and_removes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "test.tmp"
            from subtitle_app.muxer import _cleanup_file
            # None：不抛异常
            _cleanup_file(None)
            # 不存在：不抛异常
            _cleanup_file(p)
            # 存在：删除
            p.write_text("dummy")
            self.assertTrue(p.exists())
            _cleanup_file(p)
            self.assertFalse(p.exists())


class TestLogFfmpegError(unittest.TestCase):
    """_log_ffmpeg_error"""

    def test_posts_error(self):
        proc = MagicMock()
        proc.returncode = 1
        from subtitle_app.muxer import _log_ffmpeg_error
        # 有 stderr 内容
        posts = []
        _log_ffmpeg_error(posts.append, "ffmpeg -i test.mp4", proc,
                          "error: something went wrong")
        self.assertGreaterEqual(len(posts), 2)
        self.assertEqual(posts[0]["type"], "log")
        self.assertIn("ffmpeg 返回 1", posts[0]["message"])
        # 空 stderr
        posts = []
        _log_ffmpeg_error(posts.append, "cmd", proc, "")
        self.assertIn("无错误输出", posts[1]["message"])


class TestEmbedSubtitlesMissingFiles(unittest.TestCase):
    """embed_subtitles_to_video 缺文件时必须返回 (None, False)，避免解包崩溃"""

    def test_missing_input_returns_empty_tuple(self):
        from subtitle_app.muxer import embed_subtitles_to_video
        posts = []
        # 缺视频
        with tempfile.TemporaryDirectory() as d:
            srt = Path(d) / "a.srt"
            srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
            result = embed_subtitles_to_video(Path(d) / "missing.mp4", srt,
                                              "ffmpeg.exe", posts.append)
            self.assertEqual(result, (None, False))
        # 缺字幕
        with tempfile.TemporaryDirectory() as d:
            video = Path(d) / "a.mp4"
            video.write_bytes(b"dummy")
            result = embed_subtitles_to_video(video, Path(d) / "missing.srt",
                                              "ffmpeg.exe", posts.append)
            self.assertEqual(result, (None, False))


class TestProbeFirstSubStream(unittest.TestCase):
    """_probe_first_sub_stream"""

    @patch("subtitle_app.muxer.subprocess.run")
    def test_probes_first_sub_stream(self, mock_run):
        from subtitle_app.muxer import _probe_first_sub_stream
        # 无 ffprobe → None 且不调用
        self.assertIsNone(_probe_first_sub_stream(None, Path("test.mkv")))
        mock_run.assert_not_called()
        # 正常返回
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout='{"streams": [{"index": 1, "codec_type": "subtitle", "codec_name": "subrip", '
                   '"tags": {"language": "eng"}}]}')
        info = _probe_first_sub_stream("ffprobe.exe", Path("test.mkv"))
        self.assertEqual(info["index"], 1)
        self.assertEqual(info["codec_name"], "subrip")
        self.assertEqual(info["language"], "eng")
        # 无字幕流 → None
        mock_run.return_value = MagicMock(returncode=0, stdout='{"streams": []}')
        self.assertIsNone(_probe_first_sub_stream("ffprobe.exe", Path("test.mkv")))
        # 调用异常 → None
        mock_run.side_effect = FileNotFoundError
        self.assertIsNone(_probe_first_sub_stream("ffprobe.exe", Path("test.mkv")))


class TestExtractEmbeddedSubtitle(unittest.TestCase):
    """extract_embedded_subtitle"""

    def setUp(self):
        self._sibling_patcher = patch("subtitle_app.muxer._resolve_probe")
        self.mock_sibling = self._sibling_patcher.start()
        self.mock_sibling.return_value = "ffprobe.exe"
        self._probe_patcher = patch("subtitle_app.muxer._probe_first_sub_stream")
        self.mock_probe = self._probe_patcher.start()
        self._run_patcher = patch("subtitle_app.muxer._run_ffmpeg")
        self.mock_run = self._run_patcher.start()

    def tearDown(self):
        self._probe_patcher.stop()
        self._sibling_patcher.stop()
        self._run_patcher.stop()

    def _video(self, d):
        v = Path(d) / "movie.mkv"
        v.write_bytes(b"dummy")
        return v

    def _mock_success(self, cmd, post, timeout, register_proc=None, unregister_proc=None,
                      timeout_msg=None):
        """模拟 ffmpeg 成功：创建输出 SRT 文件"""
        out = Path(cmd[-1])
        out.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
        proc = MagicMock()
        proc.returncode = 0
        return proc, "", ""

    def _mock_failure(self, cmd, post, timeout, register_proc=None, unregister_proc=None,
                      timeout_msg=None):
        """模拟 ffmpeg 失败：不创建输出文件"""
        proc = MagicMock()
        proc.returncode = 1
        return proc, "", "some error"

    def test_missing_and_image_refused(self):
        """缺文件返回 (None, 不存在)；图像字幕拒绝提取"""
        from subtitle_app.muxer import extract_embedded_subtitle
        posts = []
        srt, status = extract_embedded_subtitle(Path("missing.mkv"), "ffmpeg.exe", posts.append)
        self.assertIsNone(srt)
        self.assertIn("不存在", status)
        self.mock_run.assert_not_called()
        # 图像字幕（如 hdmv_pgs_subtitle）必须拒绝，不能尝试转 SRT
        self.mock_probe.return_value = {"index": 1, "codec_name": "hdmv_pgs_subtitle", "language": "eng"}
        with tempfile.TemporaryDirectory() as d:
            v = self._video(d)
            posts = []
            srt, status = extract_embedded_subtitle(v, "ffmpeg.exe", posts.append)
        self.assertIsNone(srt)
        self.assertIn("图像字幕", status)
        self.mock_run.assert_not_called()

    def test_successful_extract(self):
        """文本字幕流 → ffmpeg 成功 → 返回 SRT 路径"""
        self.mock_probe.return_value = {"index": 0, "codec_name": "subrip", "language": "eng"}
        self.mock_run.side_effect = self._mock_success
        with tempfile.TemporaryDirectory() as d:
            v = self._video(d)
            from subtitle_app.muxer import extract_embedded_subtitle
            posts = []
            srt, status = extract_embedded_subtitle(v, "ffmpeg.exe", posts.append)
            out = Path(d) / "movie.srt"
            self.assertEqual(srt, out)
            self.assertTrue(out.exists())
            self.assertIn("提取完成", status)
            # ffmpeg 命令应包含 -map 0:s:0 与 srt 编码
            cmd = self.mock_run.call_args[0][0]
            self.assertIn("-map", cmd)
            self.assertIn("0:s:0", cmd)
            self.assertIn("-c:s", cmd)
            self.assertIn("srt", cmd)
            self.assertEqual(Path(cmd[-1]).name, out.name)
            self.assertFalse(Path(cmd[-1]).exists())

    def test_extract_rechecks_candidate_after_pause(self):
        from subtitle_app.muxer import extract_embedded_subtitle

        self.mock_probe.return_value = None
        self.mock_run.side_effect = self._mock_success
        with tempfile.TemporaryDirectory() as d:
            video = self._video(d)

            def checkpoint():
                if self.mock_run.called:
                    candidate = Path(self.mock_run.call_args.args[0][-1])
                    candidate.write_bytes(b"interrupted")
                return False

            result, detail = extract_embedded_subtitle(video, "mock", [].append, stop_check=checkpoint)
            self.mock_run.assert_called_once()
            self.assertIsNone(result)
            self.assertIn("更改", detail)
            self.assertEqual(list(Path(d).iterdir()), [video])

    def test_stop_during_probe_does_not_launch_extraction(self):
        from subtitle_app.muxer import extract_embedded_subtitle

        self.mock_probe.return_value = None
        self.mock_run.side_effect = self._mock_success
        with tempfile.TemporaryDirectory() as d:
            video = self._video(d)
            result, detail = extract_embedded_subtitle(
                video, "mock", [].append, stop_check=lambda: self.mock_probe.called)
            self.assertIsNone(result)
            self.assertIn("停止", detail)
            self.mock_run.assert_not_called()
            self.assertEqual(list(Path(d).iterdir()), [video])

    def test_conflict_name_appends_suffix(self):
        """同名 SRT 已存在 → 使用 _extracted1.srt 避免覆盖；再冲突 → _extracted2"""
        self.mock_probe.return_value = {"index": 0, "codec_name": "srt", "language": ""}
        self.mock_run.side_effect = self._mock_success
        with tempfile.TemporaryDirectory() as d:
            v = self._video(d)
            (Path(d) / "movie.srt").write_text("old", encoding="utf-8")
            from subtitle_app.muxer import extract_embedded_subtitle
            posts = []
            srt, _ = extract_embedded_subtitle(v, "ffmpeg.exe", posts.append)
            self.assertEqual(srt, Path(d) / "movie_extracted1.srt")
            self.assertTrue((Path(d) / "movie_extracted1.srt").exists())
            # 已有文件未被覆盖
            self.assertEqual((Path(d) / "movie.srt").read_text(encoding="utf-8"), "old")
        with tempfile.TemporaryDirectory() as d:
            v = self._video(d)
            (Path(d) / "movie.srt").write_text("old", encoding="utf-8")
            (Path(d) / "movie_extracted1.srt").write_text("old1", encoding="utf-8")
            from subtitle_app.muxer import extract_embedded_subtitle
            posts = []
            srt, _ = extract_embedded_subtitle(v, "ffmpeg.exe", posts.append)
            self.assertEqual(srt, Path(d) / "movie_extracted2.srt")
            self.assertEqual((Path(d) / "movie_extracted1.srt").read_text(encoding="utf-8"), "old1")

    def test_ffmpeg_failure_cleans_partial(self):
        """ffmpeg 失败且无输出 → 清理可能的部分文件，返回 None"""
        self.mock_probe.return_value = {"index": 0, "codec_name": "subrip", "language": ""}
        self.mock_run.side_effect = self._mock_failure
        with tempfile.TemporaryDirectory() as d:
            v = self._video(d)
            from subtitle_app.muxer import extract_embedded_subtitle
            posts = []
            srt, status = extract_embedded_subtitle(v, "ffmpeg.exe", posts.append)
            self.assertIsNone(srt)
            self.assertIn("失败", status)
            self.assertFalse((Path(d) / "movie.srt").exists())

    def test_no_probe_info_still_attempts(self):
        """探测无结果（无 ffprobe）→ 仍尝试直接提取"""
        self.mock_probe.return_value = None
        self.mock_run.side_effect = self._mock_success
        with tempfile.TemporaryDirectory() as d:
            v = self._video(d)
            from subtitle_app.muxer import extract_embedded_subtitle
            posts = []
            srt, _ = extract_embedded_subtitle(v, "ffmpeg.exe", posts.append)
            self.assertEqual(srt, Path(d) / "movie.srt")


class TestConvertToMp4(unittest.TestCase):
    """convert_to_mp4 及辅助函数"""

    def _video(self, d, name="movie.mkv"):
        v = Path(d) / name
        v.write_bytes(b"dummy")
        return v

    def _mock_success(self, cmd, post, timeout, register_proc=None, unregister_proc=None,
                      timeout_msg=None):
        """模拟 ffmpeg 成功：创建输出 MP4 文件（需大于 _MP4_MIN_SIZE）"""
        out = Path(cmd[-1])
        out.write_bytes(b"x" * 2048)
        proc = MagicMock()
        proc.returncode = 0
        return proc, "", ""

    def _mock_failure(self, cmd, post, timeout, register_proc=None, unregister_proc=None,
                      timeout_msg=None):
        """模拟 ffmpeg 失败：不创建输出文件"""
        proc = MagicMock()
        proc.returncode = 1
        return proc, "", "some error"

    def test_mp4_with_unexported_tracks_is_published_separately(self):
        from subtitle_app import muxer
        for tracks, extras in ((2, 0), (1, 1)):
            with self.subTest(tracks=tracks, extras=extras), tempfile.TemporaryDirectory() as folder:
                video = self._video(folder, "clip.mp4")
                source = _MediaInfo(10, 1, 1, [{"codec_name": "mov_text"}] * tracks, extras)
                retention = muxer.SourceRetention()
                with patch.object(muxer, "_resolve_probe", return_value="mock"), \
                        patch.object(muxer, "_probe_media", side_effect=[source, _MediaInfo(10, 1, 1, [])]), \
                        patch.object(muxer, "_run_ffmpeg", side_effect=self._mock_success):
                    output, ok = muxer.convert_to_mp4(video, "mock", [].append, retention=retention)
                self.assertTrue(ok)
                self.assertTrue(retention.reason)
                self.assertEqual(video.read_bytes(), b"dummy")
                self.assertEqual(output.name, "clip_converted1.mp4")
                self.assertEqual(output.stat().st_size, 2048)

    def test_next_mp4_path(self):
        """_next_mp4_path：优先同名，已存在则 _convertedN"""
        with tempfile.TemporaryDirectory() as d:
            v = self._video(d)
            from subtitle_app.muxer import _next_mp4_path
            self.assertEqual(_next_mp4_path(v), Path(d) / "movie.mp4")
            (Path(d) / "movie.mp4").write_bytes(b"x")
            self.assertEqual(_next_mp4_path(v), Path(d) / "movie_converted1.mp4")
            (Path(d) / "movie_converted1.mp4").write_bytes(b"x")
            self.assertEqual(_next_mp4_path(v), Path(d) / "movie_converted2.mp4")

    def test_build_mp4_cmd_excludes_subs(self):
        """_build_mp4_cmd：默认 copy，且 -sn 排除字幕流"""
        from subtitle_app.muxer import _build_mp4_cmd
        cmd = _build_mp4_cmd("ffmpeg.exe", Path("a.mkv"), Path("a.mp4"))
        self.assertIn("-sn", cmd)
        self.assertIn("-c:v", cmd)
        self.assertIn("copy", cmd)
        self.assertIn("-movflags", cmd)
        self.assertIn("+faststart", cmd)
        # 不应出现字幕映射
        self.assertNotIn("0:s", cmd)
        # 降级参数生效
        cmd2 = _build_mp4_cmd("ffmpeg.exe", Path("a.mkv"), Path("a.mp4"),
                              video_codec="libx264", audio_codec="aac")
        self.assertIn("libx264", cmd2)
        self.assertIn("aac", cmd2)

    def test_success_stream_copy(self):
        """流复制成功 + 时长验证通过 → (mp4, True)；失败时降级音频重编码"""
        with tempfile.TemporaryDirectory() as d:
            v = self._video(d)
            from subtitle_app.muxer import convert_to_mp4
            with patch("subtitle_app.muxer._run_ffmpeg", side_effect=self._mock_success) as mock_run, \
                 patch("subtitle_app.muxer._verify_duration", return_value=(True, "ok")) as mock_verify:
                posts = []
                mp4, trustworthy = convert_to_mp4(v, "ffmpeg.exe", posts.append)
            self.assertEqual(mp4, Path(d) / "movie.mp4")
            self.assertTrue(mp4.exists())
            self.assertTrue(trustworthy)
            self.assertEqual(mock_run.call_count, 1)  # 首次即成功，不降级
            mock_verify.assert_called_once()
        # 流复制失败 → 降级音频重编码 → 成功
        with tempfile.TemporaryDirectory() as d:
            v = self._video(d)
            from subtitle_app.muxer import convert_to_mp4
            calls = {"n": 0}
            def flaky(cmd, post, timeout, register_proc=None, unregister_proc=None,
                      timeout_msg=None):
                calls["n"] += 1
                if calls["n"] == 1:
                    proc = MagicMock()
                    proc.returncode = 1
                    return proc, "", "copy failed"
                return self._mock_success(cmd, post, timeout)
            with patch("subtitle_app.muxer._run_ffmpeg", side_effect=flaky) as mock_run, \
                 patch("subtitle_app.muxer._verify_duration", return_value=(True, "ok")):
                posts = []
                mp4, trustworthy = convert_to_mp4(v, "ffmpeg.exe", posts.append)
            self.assertEqual(mp4, Path(d) / "movie.mp4")
            self.assertTrue(trustworthy)
            self.assertEqual(mock_run.call_count, 2)
            # 第二次尝试应使用 aac 音频
            cmd2 = mock_run.call_args_list[1][0][0]
            self.assertIn("aac", cmd2)

    def test_all_attempts_fail(self):
        """三轮全失败 → (None, False) 且无残留文件；缺文件同样 (None, False)"""
        with tempfile.TemporaryDirectory() as d:
            v = self._video(d)
            from subtitle_app.muxer import convert_to_mp4
            with patch("subtitle_app.muxer._run_ffmpeg", side_effect=self._mock_failure):
                posts = []
                mp4, trustworthy = convert_to_mp4(v, "ffmpeg.exe", posts.append)
            self.assertIsNone(mp4)
            self.assertFalse(trustworthy)
            self.assertFalse((Path(d) / "movie.mp4").exists())
            self.assertFalse((Path(d) / "movie_converted1.mp4").exists())
        from subtitle_app.muxer import convert_to_mp4
        mp4, trustworthy = convert_to_mp4(Path("missing.mkv"), "ffmpeg.exe", [].append)
        self.assertIsNone(mp4)
        self.assertFalse(trustworthy)

    def test_duration_verify_fail_cases(self):
        """时长验证失败：全部失败 → trustworthy=False；下一级修复 → trustworthy=True"""
        with tempfile.TemporaryDirectory() as d:
            v = self._video(d)
            from subtitle_app.muxer import convert_to_mp4
            calls = {"n": 0}
            def succeed_after_verify(cmd, post, timeout, register_proc=None, unregister_proc=None,
                                     timeout_msg=None):
                calls["n"] += 1
                return self._mock_success(cmd, post, timeout)
            # 第一级：验证失败；第二级：验证通过
            verify_results = [False, True]
            def verify_side(v, m, ff, **kwargs):
                return verify_results.pop(0), "detail"
            with patch("subtitle_app.muxer._run_ffmpeg", side_effect=succeed_after_verify) as mock_run, \
                 patch("subtitle_app.muxer._verify_duration", side_effect=verify_side):
                posts = []
                mp4, trustworthy = convert_to_mp4(v, "ffmpeg.exe", posts.append)
            self.assertEqual(mp4, Path(d) / "movie.mp4")
            self.assertTrue(trustworthy)  # 第二级重编码修复了时长问题
            self.assertEqual(mock_run.call_count, 2)
        # 所有级别时长验证都失败 → 保留 mp4 候选但 is_trustworthy=False
        with tempfile.TemporaryDirectory() as d:
            v = self._video(d)
            from subtitle_app.muxer import convert_to_mp4
            with patch("subtitle_app.muxer._run_ffmpeg", side_effect=self._mock_success), \
                 patch("subtitle_app.muxer._verify_duration", return_value=(False, "时长不符")):
                posts = []
                mp4, trustworthy = convert_to_mp4(v, "ffmpeg.exe", posts.append)
            self.assertEqual(mp4, Path(d) / "movie.mp4")
            self.assertFalse(trustworthy)

    def test_mp4_source_strip_and_skip(self):
        """MP4 源：无内嵌字幕跳过；有内嵌字幕去字幕替换；去字幕失败保留原文件"""
        # 无内嵌字幕 → 跳过，不调用 ffmpeg，原文件不变
        with tempfile.TemporaryDirectory() as d:
            v = Path(d) / "movie.mp4"
            v.write_bytes(b"original")
            from subtitle_app.muxer import convert_to_mp4
            with patch("subtitle_app.muxer._probe_media", return_value=_MediaInfo(10, 1, 1, [])), \
                 patch("subtitle_app.muxer._run_ffmpeg") as mock_run:
                posts = []
                mp4, trustworthy = convert_to_mp4(v, "ffmpeg.exe", posts.append)
            self.assertEqual(mp4, v)
            self.assertTrue(trustworthy)
            self.assertEqual(v.read_bytes(), b"original")
            mock_run.assert_not_called()
        # 带内嵌字幕 → 重封装去字幕并原子替换原文件
        with tempfile.TemporaryDirectory() as d:
            v = Path(d) / "movie.mp4"
            v.write_bytes(b"original")
            from subtitle_app.muxer import convert_to_mp4
            with patch("subtitle_app.muxer._probe_media", return_value=_MediaInfo(10, 1, 1, [{}])), \
                 patch("subtitle_app.muxer._run_ffmpeg", side_effect=self._mock_success) as mock_run, \
                 patch("subtitle_app.muxer._verify_duration", return_value=(True, "ok")) as mock_verify:
                posts = []
                mp4, trustworthy = convert_to_mp4(v, "ffmpeg.exe", posts.append)
            self.assertEqual(mp4, v)
            self.assertTrue(trustworthy)
            # 原文件已被无字幕版本原子替换（内容为模拟输出）
            self.assertEqual(v.read_bytes(), b"x" * 2048)
            mock_run.assert_called_once()
            mock_verify.assert_called_once()
            # 输出应写临时文件再替换，而非直接写目标路径
            self.assertIn(".tmp.mp4", str(mock_run.call_args[0][0][-1]))
            # 无临时文件残留
            self.assertEqual(list(Path(d).glob("*.tmp.mp4")), [])
        # 去字幕失败 → (None, False)，原文件保留
        with tempfile.TemporaryDirectory() as d:
            v = Path(d) / "movie.mp4"
            v.write_bytes(b"original")
            from subtitle_app.muxer import convert_to_mp4
            with patch("subtitle_app.muxer._probe_media", return_value=_MediaInfo(10, 1, 1, [{}])), \
                 patch("subtitle_app.muxer._run_ffmpeg", side_effect=self._mock_failure):
                posts = []
                mp4, trustworthy = convert_to_mp4(v, "ffmpeg.exe", posts.append)
            self.assertIsNone(mp4)
            self.assertFalse(trustworthy)
            self.assertEqual(v.read_bytes(), b"original")
            self.assertEqual(list(Path(d).glob("*.tmp.mp4")), [])

    def test_failed_retries_preserve_completed_unverified_candidate(self):
        from subtitle_app.muxer import convert_to_mp4

        content = b"original attempt" * 256
        with tempfile.TemporaryDirectory() as directory:
            video = self._video(directory)
            output = video.with_suffix(".mp4")

            def produce_output(cmd, post, timeout, *args, **kwargs):
                candidate = Path(cmd[-1])
                self.assertFalse(output.exists())
                if "aac" not in cmd:
                    candidate.write_bytes(content)
                    return MagicMock(returncode=0), "", ""
                candidate.write_bytes(b"incomplete")
                if "libx264" not in cmd:
                    return None
                return MagicMock(returncode=1), "", "re-encoding failed"

            with patch("subtitle_app.muxer._run_ffmpeg", side_effect=produce_output) as run, \
                    patch("subtitle_app.muxer._verify_duration", return_value=(False, "时长不符")):
                mp4, trustworthy = convert_to_mp4(video, "ffmpeg.exe", [].append)
            self.assertEqual(run.call_count, 3)
            self.assertEqual(mp4, output)
            self.assertFalse(trustworthy)
            self.assertEqual(output.read_bytes(), content)
            self.assertCountEqual(Path(directory).iterdir(), [video, output])

    def test_in_place_strip_needs_both_original_and_extracted_subtitle(self):
        from subtitle_app import muxer
        from subtitle_app.srt_utils import file_stamp

        for changed in ("source", "subtitle"):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as d:
                video = self._video(d, "clip.mp4")
                sub = video.with_suffix(".srt")
                sub.write_bytes(b"extracted")
                required = {video: file_stamp(video), sub: file_stamp(sub)}

                def verify(*args, **kwargs):
                    if changed == "subtitle":
                        sub.unlink()
                    else:
                        video.write_bytes(b"replacement")
                    return True, "ok"

                with patch.object(muxer, "_probe_media", return_value=_MediaInfo(12, 1, 1, [{}])), \
                        patch.object(muxer, "_run_ffmpeg", side_effect=self._mock_success), \
                        patch.object(muxer, "_verify_duration", side_effect=verify):
                    self.assertEqual(muxer.convert_to_mp4(video, "mock", [].append, required=required),
                                     (None, False))
                self.assertEqual(video.read_bytes(), b"replacement" if changed == "source" else b"dummy")
                self.assertFalse(list(video.parent.glob("*.tmp.mp4")))

    def test_strip_exception_cleans_partial_file_and_keeps_original(self):
        from subtitle_app import muxer

        with tempfile.TemporaryDirectory() as d:
            video = self._video(d, "movie.mp4")
            with patch.object(muxer, "_resolve_probe", return_value="probe"), \
                    patch.object(muxer, "_probe_media", return_value=_MediaInfo(10, 1, 1, [{}])), \
                    patch.object(muxer, "_run_ffmpeg", side_effect=self._mock_success), \
                    patch.object(muxer, "_verify_duration", side_effect=OSError("probe failed")):
                self.assertEqual(muxer.convert_to_mp4(video, "mock", [].append), (None, False))
            self.assertEqual(video.read_bytes(), b"dummy")
            self.assertEqual(list(Path(d).iterdir()), [video])

if __name__ == "__main__":
    unittest.main()
