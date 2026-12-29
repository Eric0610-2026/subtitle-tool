#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""srt_utils 单元测试（适配当前代码）"""
import unittest
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from subtitle_app.srt_utils import (
    seconds_to_srt_time, srt_time_to_seconds, fmt_duration, OverallProgress,
    SubtitleBlock, parse_srt, parse_srt_text, write_srt, split_sentences,
    sentence_cache_key, to_simplified, has_chinese, safe_stem,
    load_json, save_json, fmt_file_size, find_existing_subtitle,
    match_video_for_subtitle, split_srt_blocks, shift_srt_timestamps,
    wrap_subtitle_text,
    split_bilingual_subtitles, check_subtitle_quality, subtitle_fallback_key, collapse_repeated_letters,
)


class TestTimeUtils(unittest.TestCase):
    def test_progress_replaces_previous_stage_and_uses_same_fraction_for_eta(self):
        progress = OverallProgress(2, transcribe_weight=80)
        self.assertEqual(progress.eta(), ("--:--", "--:--"))
        progress.start_ts = 100.0
        progress.set_file_translation_only(2)
        with patch("subtitle_app.srt_utils.estimate_eta", return_value=("1:00", "12:00")) as eta:
            for idx, pct, stage, total in [
                (1, 50, "转写中", 20), (1, 100, "转写完成", 40),
                (2, 0, "读取字幕", 40), (1, 50, "翻译", 45),
                (1, 50, "翻译", 45), (1, 0, "翻译", 40), (2, 60, "翻译", 70),
            ]:
                self.assertAlmostEqual(progress.tick(idx, pct, stage), total)
                progress.eta()
                eta.assert_called_with(100.0, total / 100)
            progress.set_complete()
            progress.eta()
            eta.assert_called_with(100.0, 1.0)
            self.assertEqual(progress.tick(2, 50, "翻译"), 75)

    def test_subtitle_quality_flags_nested_overlaps_and_bilingual_reading_speed(self):
        blocks = [
            "8\n00:00:02,000 --> 00:00:02,700\nToo many letters for this short duration.",
            "3\n00:00:01,000 --> 00:00:04,000\nouter",
            "9\n00:00:03,000 --> 00:00:04,000\ninner",
            "10\n00:00:04,000 --> 00:00:05,000\nThis stays readable.\n你好，很高兴见到你。",
        ]
        fallback = {subtitle_fallback_key(blocks[2])}
        issues = check_subtitle_quality(blocks, fallback, paired_preview=True)
        self.assertEqual([issue[0] for issue in issues], [0, 1, 2])
        self.assertEqual([issue[1] for issue in issues], ["8", "3", "9"])
        self.assertTrue(any(message.startswith("停留太短") for message in issues[0][3]))
        self.assertTrue(any(message.startswith("阅读速度过快") for message in issues[0][3]))
        self.assertTrue(all("时间轴重叠" in issue[3] for issue in issues))
        self.assertIn("此字幕段含未译句（保留原文）", issues[2][3])

    def test_quality_flags_only_nearby_matching_whole_cues(self):
        blocks = [
            "1\n00:00:00,000 --> 00:00:02,000\nHello there\n你好",
            "2\n00:00:02,000 --> 00:00:04,000\nHELLO  there\n你好",
            "3\n00:00:04,000 --> 00:00:06,000\nHello there\n您好",
            "4\n00:00:10,000 --> 00:00:12,000\nHello there\n您好",
        ]
        issues = check_subtitle_quality(blocks, set(), paired_preview=True)
        self.assertEqual([issue[0] for issue in issues], [1])
        self.assertIn("疑似重复字幕", issues[0][3][0])

    def test_long_and_fractional_timestamps_keep_cue_positions(self):
        source = ("  NOTE\r\n\r\n100:1:2.3 --> 100:1:3,10\r\none\r\n\r\nmore\r\n\r\n"
                  "9\r\n100:01:03,10 --> 100:01:03.899\r\ntwo")
        blocks = split_srt_blocks(source)
        self.assertEqual(len(blocks), 3)
        self.assertEqual(blocks[0], "NOTE")
        self.assertTrue(blocks[1].endswith("one\n\nmore"))
        parsed = parse_srt_text(source)
        self.assertEqual([(b.index, b.start, b.end) for b in parsed],
                         [(1, 360062.3, 360063.1), (9, 360063.1, 360063.899)])
        issues = check_subtitle_quality(blocks, set())
        self.assertEqual([issue[:2] for issue in issues], [(2, "9")])
        self.assertEqual(len(issues[0][3]), 1)
        self.assertIn("停留太短", issues[0][3][0])
        invalid = ["1\n1234567890:00:00,000 --> 1234567890:00:02,000\nbad"]
        self.assertEqual(check_subtitle_quality(invalid, set())[0][3], ["无效时间戳"])
        self.assertEqual(srt_time_to_seconds("invalid"), 0.0)
        self.assertEqual(srt_time_to_seconds(" 0:1:2.5 position"), 62.5)

    def test_time_conversions_and_format(self):
        # 秒 → SRT 时间
        self.assertEqual(seconds_to_srt_time(0), "00:00:00,000")
        self.assertEqual(seconds_to_srt_time(3661.5), "01:01:01,500")
        # 往返
        for sec in (0, 1.0, 59.999, 3661.5, 7200.123):
            self.assertAlmostEqual(
                srt_time_to_seconds(seconds_to_srt_time(sec)), sec, places=2)
        # 时长格式化
        self.assertEqual(fmt_duration(0), "00:00")
        self.assertEqual(fmt_duration(65), "01:05")
        self.assertEqual(fmt_duration(3661), "1:01:01")
        self.assertEqual(fmt_duration(None), "--:--")


class TestSrtRoundtrip(unittest.TestCase):
    @staticmethod
    def _sample(d: Path) -> Path:
        p = d / "a.srt"
        p.write_text(
            "1\n00:00:01,000 --> 00:00:03,000\n你好世界\n\n"
            "2\n00:00:04,000 --> 00:00:06,500\n第二句\n",
            encoding="utf-8")
        return p

    def test_parse_write_timing_and_gbk(self):
        """parse/write 往返 + timing 格式化 + GBK 编码回退"""
        with tempfile.TemporaryDirectory() as d:
            blocks = parse_srt(self._sample(Path(d)))
            self.assertEqual(len(blocks), 2)
            self.assertEqual(blocks[0].text, "你好世界")
            self.assertAlmostEqual(blocks[0].start, 1.0)
            self.assertAlmostEqual(blocks[0].end, 3.0)
            out = Path(d) / "out.srt"
            write_srt(out, blocks, [b.text for b in blocks])
            re = parse_srt(out)
            self.assertEqual(len(re), 2)
            self.assertEqual(re[1].text, "第二句")
        b = SubtitleBlock(index=1, start=1.0, end=3.0, text="x")
        self.assertEqual(b.timing, "00:00:01,000 --> 00:00:03,000")
        # GBK/ANSI 编码的中文字幕也能解析（Windows 常见）
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "gbk.srt"
            p.write_bytes(
                "1\n00:00:01,000 --> 00:00:02,000\n你好世界\n\n"
                "2\n00:00:03,000 --> 00:00:04,000\n第二句\n".encode("gbk"))
            blocks = parse_srt(p)
            self.assertEqual(len(blocks), 2)
            self.assertEqual(blocks[0].text, "你好世界")
            self.assertEqual(blocks[1].text, "第二句")

    def test_parse_edge_cases(self):
        """空文本块在中间保留 + 缺空行不吞块"""
        # 空文本块不在文件末尾时也必须被解析保留
        blocks = parse_srt_text(
            "1\n00:00:01,000 --> 00:00:02,000\nHello\n\n"
            "2\n00:00:03,000 --> 00:00:04,000\n\n"
            "3\n00:00:05,000 --> 00:00:06,000\nWorld\n",
        )
        self.assertEqual([b.text for b in blocks], ["Hello", "", "World"])
        # 块间缺空行（畸形输入）时，不能把下一块序号+时间戳吞进上一块文本
        blocks = parse_srt_text(
            "1\n00:00:01,000 --> 00:00:02,000\nHello\n"
            "2\n00:00:03,000 --> 00:00:04,000\nWorld\n",
        )
        self.assertEqual(len(blocks), 2)
        self.assertEqual([b.text for b in blocks], ["Hello", "World"])
        self.assertEqual([b.start for b in blocks], [1.0, 3.0])
        self.assertEqual([b.end for b in blocks], [2.0, 4.0])


class TestReadTextAuto(unittest.TestCase):
    def test_encoding_fallback_reads_once_and_normalizes_newlines(self):
        from subtitle_app.srt_utils import _read_text_auto

        cases = [
            ("你好\r\n世界\r".encode("utf-8-sig"), "你好\n世界\n"),
            ("你好\r\n世界\r".encode("gbk"), "你好\n世界\n"),
            (b"\xff\r\n\xfe\r", "ÿ\nþ\n"),
            (b"", ""),
        ]
        for data, expected in cases:
            with self.subTest(data=data):
                path = MagicMock(spec=Path)
                path.read_bytes.return_value = data
                self.assertEqual(_read_text_auto(path), expected)
                path.read_bytes.assert_called_once_with()

    def test_read_error_is_propagated(self):
        from subtitle_app.srt_utils import _read_text_auto

        path = MagicMock(spec=Path)
        path.read_bytes.side_effect = PermissionError("blocked")
        with self.assertRaises(PermissionError):
            _read_text_auto(path)
        path.read_bytes.assert_called_once_with()


class TestSplitSentences(unittest.TestCase):
    def test_cjk_english_and_empty(self):
        self.assertEqual(split_sentences("你好。世界！你好吗？"),
                         ["你好。", "世界！", "你好吗？"])
        self.assertEqual(split_sentences("Hello world. How are you? I am fine."),
                         ["Hello world.", "How are you?", "I am fine."])
        self.assertEqual(split_sentences("Dr. Smith is here."), ["Dr. Smith is here."])
        self.assertEqual(split_sentences(""), [])

    def test_abbreviations_initials_and_internal_periods(self):
        from subtitle_app.srt_utils import _split_english_sentences

        cases = [
            ("Dr. Smith met A. Jones. Next sentence.",
             ["Dr. Smith met A. Jones.", "Next sentence."]),
            ("Use version 1.2.3 at example.com. All done.",
             ["Use version 1.2.3 at example.com.", "All done."]),
            ("(Mr). Smith;Dr. Lee:Prof. Green. Next sentence.",
             ["(Mr). Smith;Dr. Lee:Prof. Green.", "Next sentence."]),
            ("Wait...\tNext sentence!\u3000Really?\nYes.",
             ["Wait...", "Next sentence!", "Really?", "Yes."]),
            ("Done . Next sentence.", ["Done .", "Next sentence."]),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(_split_english_sentences(text), expected)

    def test_long_paragraph_keeps_all_sentence_boundaries(self):
        from subtitle_app.srt_utils import _split_english_sentences

        sentence = "This is a complete sentence."
        self.assertEqual(_split_english_sentences((sentence + " ") * 3000),
                         [sentence] * 3000)


class TestCacheKey(unittest.TestCase):
    def test_short_acronyms_do_not_share_an_ambiguous_legacy_key(self):
        import hashlib

        for acronym in ("US", "IT!", "CAN", "WILL?"):
            with self.subTest(acronym=acronym):
                lower = acronym.lower()
                old = hashlib.sha256(f"v2\nm\nbilingual\nzh\n{lower}".encode()).hexdigest()
                upper_key = sentence_cache_key(acronym, "m", True)
                lower_key = sentence_cache_key(lower, "m", True)
                self.assertEqual(len({old, upper_key, lower_key}), 3)
                self.assertEqual(lower_key, sentence_cache_key(lower.capitalize(), "m", True))
        legacy = hashlib.sha256(b"v2\nm\nbilingual\nzh\nhello").hexdigest()
        self.assertEqual(sentence_cache_key("Hello", "m", True), legacy)

    def test_deterministic_and_distinguishing(self):
        # 确定性 + 长度
        a = sentence_cache_key("Hello", "m", True)
        self.assertEqual(a, sentence_cache_key("Hello", "m", True))
        self.assertEqual(a, sentence_cache_key("hello", "m", True))
        self.assertEqual(len(a), 64)
        # 区分双语/纯译文模式
        self.assertNotEqual(sentence_cache_key("Hello", "m", True),
                            sentence_cache_key("Hello", "m", False))
        # 区分模型
        self.assertNotEqual(sentence_cache_key("Hello", "m1", True),
                            sentence_cache_key("Hello", "m2", True))


class TestCollapseRepeatedLetters(unittest.TestCase):
    def test_collapses_long_repetitions_only(self):
        text = "啊啊啊啊！ あああああ Noooo ÉÉÉÉ 哈哈 哈哈哈 AAA 1111 !!! ……\n啊啊\n啊啊"
        self.assertEqual(collapse_repeated_letters(text),
                         "啊！ あ No É 哈哈 哈哈哈 AAA 1111 !!! ……\n啊啊\n啊啊")

    def test_bilingual_join_does_not_create_a_long_repetition(self):
        blocks, texts = split_bilingual_subtitles(
            [SubtitleBlock(1, 0, 2, "ああ\nああ")], ["啊啊\n啊啊"], collapse_repeats=True)
        self.assertEqual(blocks[0].text, "あ")
        self.assertEqual(texts, ["あ\n啊"])


class TestToSimplified(unittest.TestCase):
    def test_idempotent_simple(self):
        self.assertEqual(to_simplified("你好"), "你好")


class TestHasChinese(unittest.TestCase):
    def test_detects_chinese(self):
        cases = [
            ("这是中文", "", True),
            ("Hello\n世界", "", True),
            ("Hello\n你好世界", "", True),
            ("This is English", "", False),
            ("Hello\nWorld", "", False),
            ("こんにちは", "zh", False),
            ("カタカナです", "zh", False),
            ("返事をください", "", False),
            ("こんにちは\n世界", "ja", False),
            ("こんにちは\n你好", "ja", True),
            ("大丈夫\n没关系", "ja", True),
            ("大丈夫\n先生", "ja", False),
            ("午後\n日没", "ja", False),
            ("你好\nこれは何ですか", "ja", False),
            ("先生", "ja", False),
            ("Hello\n世界です", "", False),
            ("Hello 老师, please come here.", "en", False),
            ("Hello\n老师 please come here", "en", False),
            ("这是 DNA 检测", "zh", True),
        ]
        for text, source_lang, expected in cases:
            with self.subTest(text=text, source_lang=source_lang):
                self.assertEqual(has_chinese(text, source_lang), expected)


class TestSafeStem(unittest.TestCase):
    def test_normal_and_truncated(self):
        self.assertEqual(safe_stem("movie.mp4"), "movie")
        self.assertLessEqual(len(safe_stem("x" * 200 + ".mp4")), 80)


class TestJsonAtomic(unittest.TestCase):
    def test_failed_replace_keeps_last_complete_json(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "queue.json"
            save_json(path, ["keep"])
            with patch.object(Path, "replace", side_effect=PermissionError("locked")) as replace, \
                    patch("subtitle_app.srt_utils.time.sleep"):
                with self.assertRaises(PermissionError):
                    save_json(path, ["new"])
            self.assertEqual(replace.call_count, 5)
            self.assertEqual(load_json(path), ["keep"])
            self.assertEqual(list(Path(d).iterdir()), [path])

    def test_save_load_and_missing_default(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.json"
            save_json(p, {"a": 1})
            self.assertEqual(load_json(p, {}), {"a": 1})
            missing = Path(d) / "missing.json"
            self.assertEqual(load_json(missing, {"x": 9}), {"x": 9})

    def test_concurrent_save_no_corruption(self):
        """回归：多线程并发 save_json 同一文件 → 不抛异常、文件始终为合法 JSON"""
        import threading
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "shared.json"
            errors = []

            def worker(i):
                for _ in range(20):
                    try:
                        save_json(p, {"done": [f"file{i}"]})
                    except Exception as e:  # noqa: BLE001
                        errors.append(e)

            ts = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
            self.assertEqual(errors, [], f"并发保存不应抛异常: {errors}")
            data = load_json(p, {})
            self.assertEqual(len(data.get("done", [])), 1, "最终文件应为完整单条记录")


class TestFileSize(unittest.TestCase):
    def test_formats_file_size_for_queue(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "v.mp4"
            f.write_bytes(b"x")
            self.assertEqual(fmt_file_size(f), "[1 B]")
            self.assertEqual(fmt_file_size(f.with_name("missing.mp4")), "")


class TestFindSubtitle(unittest.TestCase):
    def test_exact_and_language_suffixes_do_not_steal_another_episode(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            video = root / "Series.mp4"
            video.touch()
            for name in ("Series.part2.en.srt", "Series.001.srt", "Series.S02E03.srt",
                         "Series.extended.en.srt", "Series.bak.srt", "Series.en.edited.srt"):
                (root / name).touch()
            (root / "Series.ja.srt").mkdir()
            self.assertIsNone(find_existing_subtitle(video))
            other = root / "Series.jp.mp4"
            other.touch()
            original = root / "Series.jp.en.srt"
            original.touch()
            self.assertEqual(find_existing_subtitle(other), original)
            self.assertIsNone(find_existing_subtitle(video))
            language = root / "Series.zh-Hans.srt"
            language.touch()
            self.assertEqual(find_existing_subtitle(video), language)
            exact = root / "Series.srt"
            exact.touch()
            self.assertEqual(find_existing_subtitle(video), exact)

    def test_find_existing_and_match_video(self):
        """find_existing / match_video 基本行为 + 忽略 .partial.srt 断点"""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            # 子目录隔离：find_existing 只认同名/带语言后缀字幕
            zh_dir = d / "zh"; zh_dir.mkdir()
            vid = zh_dir / "movie.mp4"
            vid.write_text("x")
            zh = zh_dir / "movie.zh.srt"
            zh.write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n")
            self.assertEqual(find_existing_subtitle(vid), zh)
            # match_video 从 .srt 反查视频
            mv_dir = d / "mv"; mv_dir.mkdir()
            mv = mv_dir / "movie.srt"
            mv.write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n")
            (mv_dir / "movie.mp4").write_text("x")
            (mv_dir / "movie.avi").mkdir()
            (mv_dir / "other.mkv").touch()
            checked = []
            is_file = Path.is_file

            def check_file(path):
                checked.append(path.name)
                return is_file(path)

            with patch.object(Path, "is_file", check_file):
                self.assertEqual(match_video_for_subtitle(mv, mv_dir), mv_dir / "movie.mp4")
            self.assertNotIn("other.mkv", checked)
            # 含点号文件名（剧集类常见）：前缀匹配，不得在第一个点截断
            dot_dir = d / "dot"; dot_dir.mkdir()
            sub = dot_dir / "Mr.Robot.S01E01.720p.zh.srt"
            sub.write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n")
            (dot_dir / "Mr.Robot.S01E01.720p.mp4").write_text("x")
            self.assertEqual(match_video_for_subtitle(sub, dot_dir),
                             dot_dir / "Mr.Robot.S01E01.720p.mp4")
            (dot_dir / "Mr.Robot.S01E01.720p.mkv").touch()
            self.assertIsNone(match_video_for_subtitle(sub, dot_dir))
            short = dot_dir / "Episode.mp4"
            extended = dot_dir / "Episode.Extended.mkv"
            short.touch()
            extended.touch()
            self.assertEqual(match_video_for_subtitle(dot_dir / "Episode.Extended.zh.srt", dot_dir), extended)
            self.assertIsNone(match_video_for_subtitle(dot_dir / "Episode.mp3", dot_dir))
            # 精确同名优先于前缀匹配
            exact_dir = d / "exact"; exact_dir.mkdir()
            sub2 = exact_dir / "movie.zh.srt"
            sub2.write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n")
            (exact_dir / "movie.mp4").write_text("x")
            (exact_dir / "movie.zh.mp4").write_text("x")
            self.assertEqual(match_video_for_subtitle(sub2, exact_dir),
                             exact_dir / "movie.zh.mp4")
        # 崩溃遗留的 .partial.srt 断点不得被当作成品字幕
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            vid = d / "movie.mp4"
            vid.write_text("x")
            (d / "movie.partial.srt").write_text(
                "1\n00:00:01,000 --> 00:00:02,000\nhi\n")
            self.assertIsNone(find_existing_subtitle(vid))
            # 正常字幕仍能找到
            (d / "movie.zh.srt").write_text(
                "1\n00:00:01,000 --> 00:00:02,000\nhi\n")
            self.assertIsNotNone(find_existing_subtitle(vid))


class TestWrapSubtitleText(unittest.TestCase):
    """wrap_subtitle_text：长行折行，防止播放器中一行过长被挤压换行"""

    M = 25

    def test_bilingual_long_lines_become_consecutive_two_line_cues(self):
        cases = [
            ("あ、" * 23, "啊、" * 23),
            ("どうしたらいいんだ。今日クラスで黒歴史までばらされて授業何もできなかった。",
             "我该怎么办？今天在课堂上，连过去的黑历史都被翻出来，我根本无法上课。"),
            ("あ" * 60, "译" * 26),
            ("あ" * 15 + "\n" + "い" * 15, "啊" * 30),
            ("This is a long source sentence with several words to split.",
             "这是一句需要拆分为多个短段显示的字幕。"),
        ]
        for source, target in cases:
            with self.subTest(source=source):
                original = SubtitleBlock(7, 1.125, 7.875, source)
                blocks, texts = split_bilingual_subtitles([original], [target], self.M)
                self.assertGreater(len(blocks), 1)
                self.assertEqual(blocks[0].start, original.start)
                self.assertEqual(blocks[-1].end, original.end)
                for i, (block, text) in enumerate(zip(blocks, texts), 1):
                    self.assertEqual(block.index, i)
                    self.assertLess(block.start, block.end)
                    lines = text.splitlines()
                    self.assertEqual(len(lines), 2)
                    self.assertTrue(all(0 < len(line) <= self.M for line in lines))
                    self.assertEqual(block.text, lines[0])
                for previous, following in zip(blocks, blocks[1:]):
                    self.assertEqual(previous.end, following.start)
                for side, original_text in enumerate((source, target)):
                    joined = "".join(t.splitlines()[side] for t in texts)
                    self.assertEqual("".join(joined.split()), "".join(original_text.split()))
                with tempfile.TemporaryDirectory() as d:
                    path = Path(d) / "split.srt"
                    write_srt(path, blocks, texts)
                    self.assertEqual([b.text for b in parse_srt(path)], texts)
                self.assertEqual(original.text, source)

    def test_sentence_groups_merge_short_pairs_and_fall_back_without_losing_text(self):
        block = SubtitleBlock(9, 1, 3, "Hi. Yes. Good night.")
        target = "你好。是的。晚安。"
        pairs = [("Hi.", "你好。"), ("Yes.", "是的。"), ("Good night.", "晚安。")]
        indexes = []
        rows, texts = split_bilingual_subtitles([block], [target], 11, source_indexes=indexes,
                                                sentence_pairs={9: pairs})
        self.assertEqual(texts, ["Hi. Yes.\n你好。是的。", "Good night.\n晚安。"])
        self.assertEqual(indexes, [0, 0])
        self.assertEqual(rows[0].end, rows[1].start)
        for invalid in (pairs[:-1], [("Hi.", "不同。"), *pairs[1:]]):
            self.assertEqual(split_bilingual_subtitles([block], [target], 11, sentence_pairs={9: invalid}),
                             split_bilingual_subtitles([block], [target], 11))
        # 原、译各有一侧很长，句对切分要三段，但该时间窗只能容纳两段。
        short = SubtitleBlock(4, 0, 0.002, "Abcdef. Hi.")
        result = split_bilingual_subtitles([short], ["好。请早点回来。"], 6,
                                            sentence_pairs={4: [("Abcdef.", "好。"), ("Hi.", "请早点回来。")]})
        self.assertEqual(result, split_bilingual_subtitles([short], ["好。请早点回来。"], 6))

    def test_bilingual_breaks_prefer_words_and_never_overflow_after_trimming(self):
        block = SubtitleBlock(1, 0, 4, "I will wait for you at the station.")
        with patch("subtitle_app.srt_utils._cjk_word_breaks", return_value={1, 2, 3, 5, 6, 7, 8}):
            _, lines = split_bilingual_subtitles([block], ["我会在车站等你。"])
        self.assertEqual([line.splitlines()[1] for line in lines], ["我会在", "车站等你。"])
        with patch("subtitle_app.srt_utils._system_word_breaker", return_value=None):
            _, fallback = split_bilingual_subtitles([block], ["我会在车站等你。"])
        self.assertEqual("".join(line.splitlines()[1] for line in fallback), "我会在车站等你。")
        _, narrow = split_bilingual_subtitles([SubtitleBlock(1, 0, 2, "a bcd")], ["甲乙丙丁戊"], 1)
        self.assertTrue(all(len(part) == 1 for line in narrow for part in line.splitlines()))
        self.assertEqual("".join(line[-1] for line in narrow), "甲乙丙丁戊")

    def test_cjk_word_boundaries_are_python_character_offsets(self):
        from subtitle_app.srt_utils import _cjk_word_breaks, _system_word_breaker
        if not _system_word_breaker():
            self.skipTest("当前系统没有 ICU 分词接口")
        line = "🚃火车站𠮷野"
        offsets = _cjk_word_breaks(line)
        self.assertIn(len(line), offsets)
        self.assertTrue(all(0 < n <= len(line) for n in offsets))

    def test_bilingual_short_disabled_missing_and_uneven_text(self):
        block = SubtitleBlock(3, 0, 2, "あ、" * 23)
        blocks, texts = split_bilingual_subtitles([block], ["啊、" * 23], 0)
        self.assertEqual(texts, [block.text + "\n" + "啊、" * 23])
        self.assertEqual(len(blocks), 1)
        for target in ("短句", ""):
            blocks, texts = split_bilingual_subtitles([SubtitleBlock(1, 0, 2, "短句")], [target])
            self.assertEqual(texts, ["短句"])
        blocks, texts = split_bilingual_subtitles([SubtitleBlock(1, 0, 2, "あ")], ["译" * 80])
        self.assertEqual("".join(t.splitlines()[1] for t in texts), "译" * 80)
        self.assertTrue(all(t.splitlines()[0] == "あ" for t in texts))
        with self.assertRaisesRegex(ValueError, "时间过短"):
            split_bilingual_subtitles([SubtitleBlock(1, 0, 0.001, "あ" * 60)], ["啊" * 60])

    def test_short_and_disabled(self):
        """短行/空行不变；宽度 0 禁用折行"""
        self.assertEqual(wrap_subtitle_text("短句不折", self.M), "短句不折")
        self.assertEqual(wrap_subtitle_text("", self.M), "")
        long_line = "无折行" * 30
        self.assertEqual(wrap_subtitle_text(long_line, 0), long_line)

    def test_long_unbroken_lines_keep_text_and_width_without_recursion(self):
        for raw in ("超长字幕" * 8000, "longword" * 4000, "你好，世界！" * 5000):
            with self.subTest(prefix=raw[:8]):
                lines = wrap_subtitle_text(raw, self.M).splitlines()
                self.assertTrue(all(0 < len(line) <= self.M for line in lines))
                self.assertEqual("".join(lines), raw)
        self.assertEqual(wrap_subtitle_text("abcdefg ab", 5), "abcde\nfg ab")
        self.assertEqual(wrap_subtitle_text("甲 ，乙　丙", 1), "甲\n，\n乙\n丙")

    def test_forced_bilingual_cuts_skip_word_breaking_and_keep_timings(self):
        source = "火车🚃站" * 500
        target = "列车到站" * 500
        with patch("subtitle_app.srt_utils._cjk_word_breaks") as words:
            blocks, texts = split_bilingual_subtitles(
                [SubtitleBlock(1, 0, 8, source)], [target], 4)
            words.assert_not_called()
        self.assertEqual(texts, ["火车🚃站\n列车到站"] * 500)
        self.assertEqual([(b.start, b.end) for b in blocks],
                         [(i * 16 / 1000, (i + 1) * 16 / 1000) for i in range(500)])

    def test_cjk_splits_at_punctuation_within_width(self):
        # 用户实际示例：34 字中文行应在标点附近折成两行，每行 <= 25
        t = "我该怎么办？今天在课堂上，连过去的黑历史都被翻出来，我根本无法上课。"
        lines = wrap_subtitle_text(t, self.M).split("\n")
        self.assertGreater(len(lines), 1)
        for l in lines:
            self.assertLessEqual(len(l), self.M)
        self.assertEqual("".join(lines), t)
        # 无标点长串硬切，仍保持每行宽度
        t2 = "あ" * 80
        lines2 = wrap_subtitle_text(t2, self.M).split("\n")
        self.assertTrue(all(len(l) <= self.M for l in lines2))
        self.assertEqual("".join(lines2), t2)

    def test_bilingual_and_latin_wrap(self):
        """双语块各行独立折行；拉丁文本按词边界折不断词"""
        src = "どうしたらいいんだ。今日クラスで黒歴史まで垂らされて授業何もできなかった。"
        zh = "我该怎么办？今天在课堂上，连过去的黑历史都被翻出来，我根本无法上课。"
        out = wrap_subtitle_text(src + "\n" + zh, self.M)
        for l in out.split("\n"):
            self.assertLessEqual(len(l), self.M)
        self.assertIn("\n", out)
        # 拉丁文本
        t = "This is a fairly long English subtitle line that should be wrapped nicely"
        lines = wrap_subtitle_text(t, self.M).split("\n")
        self.assertTrue(all(len(l) <= self.M for l in lines))
        self.assertEqual(" ".join(lines), t)
        # 不在单词中间切断
        for l in lines:
            self.assertNotIn("  ", l)

    def test_write_srt_applies_wrapping(self):
        long_text = "今天在课堂上连过去的黑历史都被翻出来了，我根本没办法专心上课，太难受了。"
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "w.srt"
            blocks = [SubtitleBlock(index=1, start=1.0, end=3.0, text=long_text)]
            write_srt(out, blocks, [long_text])
            content = out.read_text(encoding="utf-8")
            self.assertNotIn(long_text, content)  # 原文长行已被折行
            re = parse_srt(out)
            self.assertEqual(re[0].text.replace("\n", ""), long_text)


class TestShiftSrtTimestamps(unittest.TestCase):
    """shift_srt_timestamps：时间轴整体平移，其他内容不动"""

    def test_shift_positive_negative_and_content_untouched(self):
        srt = (
            "1\n00:00:01,000 --> 00:00:02,500\nHello\n\n"
            "2\n00:01:00,200 --> 00:01:03,000\nWorld\n"
        )
        out = shift_srt_timestamps(srt, 1.5)
        self.assertIn("00:00:02,500 --> 00:00:04,000", out)
        self.assertIn("00:01:01,700 --> 00:01:04,500", out)
        self.assertIn("Hello", out)
        self.assertIn("World", out)
        # 负偏移裁到 0
        out = shift_srt_timestamps(srt, -2.0)
        self.assertIn("00:00:00,000 --> 00:00:00,500", out)

    def test_shift_only_changes_timeline_lines(self):
        caption = "例子 00:00:01,000 --> 00:00:02,000\n00:00:01,000\n--> 00:00:02,000"
        for newline in ("\n", "\r\n", "\r"):
            source = f"1{newline}  0:0:1.5 --> 0:0:2,05 X1:20{newline}{caption}"
            self.assertEqual(shift_srt_timestamps(source, 0.25),
                             f"1{newline}  00:00:01,750 --> 00:00:02,300 X1:20{newline}{caption}")


if __name__ == "__main__":
    unittest.main()
