#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""translation 单元测试（适配当前代码）"""
import unittest
import json
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock, patch
from subtitle_app.checkpoints import CheckpointJournal
from subtitle_app.srt_utils import SubtitleBlock

from subtitle_app.translation import (
    TranslationClient, _extract_json, _compose_sentences, parse_name_glossary,
    _enforce_name_translations, _active_names, make_prompt,
    IncompleteTranslation, _valid_translation,
)


class TestNameGlossary(unittest.TestCase):
    def test_parse_and_reject_invalid_lines(self):
        self.assertEqual(parse_name_glossary("ぬね=甲名\nモム = 乙名\n"),
                         {"ぬね": "甲名", "モム": "乙名"})
        for raw in ("ぬね", "=甲名", "ぬね=", "ぬね=甲名\nぬね=丙名"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_name_glossary(raw)

    def test_corrects_swapped_names_without_matching_common_word(self):
        names = {"ぬね": "甲名", "モム": "乙名"}
        self.assertEqual(_enforce_name_translations(
            "ぬねは本を読んでいる", "モム在读书", names), "甲名在读书")
        self.assertEqual(_enforce_name_translations(
            "モムが見てる", "乙名在看", names), "乙名在看")
        self.assertEqual(_enforce_name_translations(
            "あぬねのね", "普通句子", names), "普通句子")
        for phrase in ("足ぬねない", "触ぬねがら", "乗ぬねさい"):
            with self.subTest(phrase=phrase):
                self.assertEqual(_enforce_name_translations(phrase, "ぬねは名字ではない", names),
                                 "ぬねは名字ではない")
        self.assertEqual(_enforce_name_translations(
            "ぬねは見てる", "あぬねのね、モム在看", names),
            "あぬねのね、甲名在看")

    def test_name_boundaries_and_overlapping_names(self):
        cases = [
            ("Ann is here", "Ann来了", {"Ann": "安"}, "安来了"),
            ("Anna is here", "Anna来了", {"Ann": "安"}, "Anna来了"),
            ("Ann is here", "Annual report", {"Ann": "安"}, "Annual report"),
            ("アンナが来た", "アンナ来了", {"アン": "安"}, "アンナ来了"),
            ("Ann Lee met Ann", "Ann Lee见到了Ann", {"Ann": "安", "Ann Lee": "安莉"}, "安莉见到了安"),
            ("山田太郎と太郎", "山田太郎和太郎", {"太郎": "小太郎", "山田太郎": "山田"}, "山田和小太郎"),
            ("甲和乙", "甲遇见乙", {"甲": "乙名", "乙": "丙"}, "乙名遇见丙"),
            ("A met B", "A遇见B", {"A": "B", "B": "丙"}, "B遇见B"),
            ("しおりが来た", "诗织来了", {"しおり": "诗织", "织": "其他"}, "诗织来了"),
            ("Ann met Bob", "Ann见到了Bob", {"Ann": "安", "Bob": "鲍勃"}, "安见到了鲍勃"),
            ("Ann is here", "安说鲍勃来了", {"Ann": "安", "Bob": "鲍勃"}, "安说鲍勃来了"),
        ]
        for source, translated, names, expected in cases:
            with self.subTest(source=source, translated=translated):
                self.assertEqual(_enforce_name_translations(source, translated, names), expected)
                self.assertEqual(_enforce_name_translations(source, expected, names), expected)

    def test_prompt_selects_longest_source_name(self):
        names = {"Ann": "安", "Ann Lee": "安莉", "Bob": "鲍勃"}
        self.assertEqual(_active_names(["Ann Lee is here"], names), {"Ann Lee": "安莉"})
        self.assertEqual(_active_names(["Annual report"], names), {})

    def test_required_names_use_boundaries_and_longest_match(self):
        names = {"Ann": "安", "Ann Lee": "安莉", "Bob": "鲍勃"}
        self.assertTrue(_valid_translation("Anna is here", "她来了", "zh", names))
        self.assertTrue(_valid_translation("Ann Lee is here", "安莉来了", "zh", names))
        self.assertFalse(_valid_translation("Ann Lee met Ann", "安莉来了", "zh", names))
        self.assertTrue(_valid_translation("Ann Lee met Ann", "安莉见到了安", "zh", names))
        self.assertFalse(_valid_translation("アンが来た", "Anna arrived", "en", {"アン": "Ann"}))

    def test_repair_does_not_accept_echo_with_only_the_name_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            client = TranslationClient(Path(d) / "cache.json", lambda e: None,
                                       name_translations={"Amy": "艾米"})
            block = SubtitleBlock(1, 0, 1, "Amy is here.")
            client._translate_batch = MagicMock(side_effect=[
                [{"id": 1, "zh": "她来了。"}], [{"id": 1, "zh": "Amy is here!"}]])
            client._call_api_single_plain = MagicMock(return_value=[{"id": 1, "zh": "艾米来了。"}])
            self.assertEqual(client.translate_blocks([block], "en", True), ["艾米来了。"])
            client._call_api_single_plain.assert_called_once_with(block.text)
            self.assertEqual(list(client.cache.values()), ["艾米来了。"])

    def test_missing_names_repair_per_sentence_and_revalidate_saved_results(self):
        from subtitle_app.srt_utils import sentence_cache_key
        with tempfile.TemporaryDirectory() as d:
            names = {"ソラ": "阿空", "ユキ": "小雪"}
            client = TranslationClient(Path(d) / "cache.json", lambda e: None, name_translations=names)
            source = ["ソラと一緒に来るよ。", "ユキも手伝うよ。", "ここで待って。"]
            blocks = [SubtitleBlock(i + 1, i, i + 1, s) for i, s in enumerate(source + source[:1])]
            state = Path(d) / "state.json"
            state.write_text(json.dumps({
                "model": client.model, "target_lang": "zh", "name_glossary": client._glossary_fingerprint,
                "originals": {"0": source[0], "2": source[2]}, "done": {"0": "和小空一起来。", "2": "在这等。"}
            }), encoding="utf-8")
            key = sentence_cache_key(source[1], client._cache_model, True)
            client.cache[key] = "她也会帮忙。"
            client._translate_batch = MagicMock(side_effect=[
                [{"id": 1, "zh": "和小空一起来。"}, {"id": 2, "zh": "她也会帮忙。"}],
                [{"id": 1, "zh": "和ソラ一起来。"}],
                [{"id": 1, "zh": "她也会帮忙。"}],
            ])
            client._call_api_single_plain = MagicMock(return_value=[{"id": 1, "zh": "小雪也会帮忙。"}])
            result = client.translate_blocks(blocks, "ja", True, state)
            self.assertEqual(result, ["和阿空一起来。", "小雪也会帮忙。", "在这等。", "和阿空一起来。"])
            self.assertEqual([c.args[0] for c in client._translate_batch.call_args_list],
                             [source[:2], [source[0]], [source[1]]])
            client._call_api_single_plain.assert_called_once_with(source[1])
            self.assertEqual(client.cache[key], result[1])
            self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["done"],
                             {str(i): text for i, text in enumerate(result)})

    def test_unresolved_name_stays_out_of_cache_and_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            client = TranslationClient(Path(d) / "cache.json", lambda e: None,
                                       name_translations={"ユキ": "小雪"})
            blocks = [SubtitleBlock(1, 0, 1, "ユキが来た。"), SubtitleBlock(2, 1, 2, "行くよ。")]
            client._translate_batch = MagicMock(side_effect=[
                [{"id": 1, "zh": "她来了。"}, {"id": 2, "zh": "走吧。"}], [{"id": 1, "zh": "她来了。"}]])
            client._call_api_single_plain = MagicMock(return_value=[{"id": 1, "zh": "她来了。"}])
            state = Path(d) / "state.json"
            fallback = set()
            result = client.translate_blocks(blocks, "ja", True, state, fallback_indexes=fallback)
            self.assertEqual(result, [blocks[0].text, "走吧。"])
            self.assertEqual(fallback, {0})
            self.assertEqual(list(client.cache.values()), ["走吧。"])
            self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["done"], {"1": "走吧。"})

    def test_plain_and_batch_prompts_share_name_rules(self):
        for names in ({}, {"Ann": "安"}):
            batch = make_prompt("zh", names)
            plain = make_prompt("zh", names, plain_text=True)
            for rule in ("专有名词保留原文", "保留原文语义和语气", "注意上下文连贯"):
                self.assertIn(rule, batch)
                self.assertIn(rule, plain)
            if names:
                self.assertIn("Ann → 安", batch)
                self.assertIn("Ann → 安", plain)
            self.assertIn("只返回译文", plain)
            self.assertNotIn("JSON", plain)

    def test_plain_fallback_enforces_names_and_uses_longest_match(self):
        with tempfile.TemporaryDirectory() as d:
            client = TranslationClient(Path(d) / "cache.json", lambda *a: None,
                                       name_translations={"Ann": "安", "Ann Lee": "安莉"})
            client._call_api = MagicMock(return_value={"choices": [
                {"message": {"content": "Ann Lee来了"}}]})
            self.assertEqual(client._call_api_single_plain("Ann Lee is here"),
                             [{"id": 1, "zh": "安莉来了"}])
            prompt = client._call_api.call_args.args[0]["messages"][0]["content"]
            self.assertIn("Ann Lee → 安莉", prompt)
            self.assertNotIn("Ann → 安", prompt)

    def test_new_matching_does_not_resume_previous_rule_version(self):
        import hashlib
        from subtitle_app.srt_utils import sentence_cache_key
        with tempfile.TemporaryDirectory() as d:
            names = {"Ann": "安"}
            old_fingerprint = hashlib.sha256(json.dumps(
                names, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
            state = Path(d) / "state.json"
            state.write_text(json.dumps({"model": "hy-mt3", "target_lang": "zh", "name_glossary": old_fingerprint,
                                         "done": {"0": "旧误译"},
                                         "originals": {"0": "Ann is here"}}), encoding="utf-8")
            client = TranslationClient(Path(d) / "cache.json", lambda *a: None,
                                       name_translations=names)
            old_key = sentence_cache_key("Ann is here",
                                         f"{client.model}:names:{old_fingerprint}", True, "zh")
            client.cache[old_key] = "旧误译"
            client._translate_batch = MagicMock(return_value=[{"id": 1, "zh": "Ann来了"}])
            block = SubtitleBlock(index=1, start=0, end=1, text="Ann is here")
            self.assertEqual(client.translate_blocks([block], "en", True, state_path=state), ["安来了"])
            client._translate_batch.assert_called_once()


class TestExtractJson(unittest.TestCase):
    def test_chinese_separators_preserve_translation_and_escaped_quotes(self):
        raw = '（上文）你好\n["你好，世界：你好"，"他说\\\"你好\\\"，再见"]'
        self.assertEqual(_extract_json(raw), ['你好，世界：你好', '他说"你好"，再见'])

    def test_json_variants(self):
        cases = [
            ('{"items": []}', {"items": []}),          # 直接 JSON
            ('```json\n{"a":1}\n```', {"a": 1}),       # 代码块包裹
            ('前缀 {"b":2} 后缀', {"b": 2}),            # 裸花括号
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(_extract_json(raw), expected)
        self.assertIsNone(_extract_json("完全不是json xyz"))


class TestComposeSentences(unittest.TestCase):
    def test_compose_variants(self):
        self.assertEqual(_compose_sentences(["你好", "世界"]), "你好世界")
        self.assertEqual(_compose_sentences(["Hello", "world"]), "Hello world")
        self.assertEqual(_compose_sentences(["你好", "world"]), "你好 world")


class TestParseResponse(unittest.TestCase):
    def test_truncated_and_repeated_responses_are_rejected(self):
        for choice in [
            {"finish_reason": "length", "message": {"content": '["你好"]'}},
            {"finish_reason": "stop", "message": {"content": '["' + 'う' * 100 + '"]'}},
        ]:
            with self.subTest(choice=choice), self.assertRaises(RuntimeError):
                self.client._parse_translation_response({"choices": [choice]})

    def test_plain_fallback_rejects_truncated_output(self):
        self.client._call_api = MagicMock(return_value={"choices": [
            {"finish_reason": "length", "message": {"content": "坏译文"}}
        ]})
        self.assertEqual(self.client._call_api_single_plain("original"), [{"id": 1, "zh": "original"}])

    def test_generation_is_bounded_in_batch_and_plain_fallback(self):
        self.client._call_api = MagicMock(return_value={"choices": [
            {"finish_reason": "stop", "message": {"content": '["你好"]'}}
        ]})
        self.client._translate_batch(["hello"])
        payload = self.client._call_api.call_args.args[0]
        self.assertGreater(payload["max_tokens"], 0)
        self.assertLessEqual(payload["max_tokens"], 2048)
        self.client._call_api_single_plain("a" * 10000)
        self.assertEqual(self.client._call_api.call_args.args[0]["max_tokens"], 2048)

    def test_stop_prevents_recursive_retry_after_response(self):
        from subtitle_app.translation import TranslationStopped
        stopped = False
        self.client._stop_check = lambda: stopped
        def invalid_response(payload, headers):
            nonlocal stopped
            stopped = True
            return {"choices": [{"message": {"content": "invalid"}}]}
        self.client._call_api = MagicMock(side_effect=invalid_response)
        with self.assertRaises(TranslationStopped):
            self.client._translate_batch(["hello", "world"])
        self.assertEqual(self.client._call_api.call_count, 1)

    def test_context_echo_retries_the_same_batch_without_context(self):
        texts = ["hello", "world"]
        context = "（上文）已经到了\n（上文）快进来吧\n"
        for echo in (context, '["（上文）已经到了", "（上文）快进来吧"]'):
            with self.subTest(echo=echo):
                self.client._call_api = MagicMock(side_effect=[
                    {"choices": [{"message": {"content": echo}}]},
                    {"choices": [{"message": {"content": '["你好", "世界"]'}}]},
                ])
                self.assertEqual(self.client._translate_batch(texts, context),
                                 [{"id": 1, "zh": "你好"}, {"id": 2, "zh": "世界"}])
                first, retry = [call.args[0]["messages"] for call in self.client._call_api.call_args_list]
                self.assertIn(context.rstrip(), first[0]["content"])
                self.assertNotIn("（上文）", retry[0]["content"])
                self.assertEqual(json.loads(first[1]["content"]), texts)
                self.assertEqual(retry[1], first[1])

    def setUp(self):
        self.client = TranslationClient(
                                        Path(tempfile.mktemp()), lambda *a: None)

    def test_unverified_listener_never_receives_text(self):
        from subtitle_app.translation import ApiUnavailableError
        with patch("subtitle_app.translation.trusted_service", return_value=False), \
                patch("urllib.request.build_opener") as opener, self.assertRaises(ApiUnavailableError):
            self.client._call_api({"messages": ["private"]}, {})
        opener.return_value.open.assert_not_called()

    def test_invalid_response_log_omits_content(self):
        with self.assertLogs("subtitle_app.translation", level="ERROR") as logs, self.assertRaises(RuntimeError):
            self.client._parse_translation_response({"choices": [{"message": {"content": "private"}}]})
        self.assertNotIn("private", str(logs.output))

    def test_response_formats(self):
        # OpenAI 格式
        resp = {"choices": [{"message": {"content": '{"items":[{"id":1,"zh":"你好"}]}'}}]}
        items = self.client._parse_translation_response(resp)
        self.assertEqual(items[0]["zh"], "你好")
        # 字符串列表
        resp = {"items": ["你好", "世界"]}
        items = self.client._parse_translation_response(resp)
        self.assertEqual([i["zh"] for i in items], ["你好", "世界"])
        # dict 列表 text 别名
        resp = {"items": [{"id": 1, "text": "你好"}]}
        items = self.client._parse_translation_response(resp)
        self.assertEqual(items[0]["zh"], "你好")


class TestTranslationClient(unittest.TestCase):
    def test_checkpoint_language_belongs_to_unchanged_source(self):
        from subtitle_app.translation import checkpoint_source_language

        with tempfile.TemporaryDirectory() as d:
            source = Path(d) / "movie.ja.srt"
            source.write_text("大丈夫", encoding="utf-8")
            state = source.with_suffix(".translate_state.json")
            client = TranslationClient(Path(d) / "cache.json", lambda _: None)
            with patch.object(client, "_translate_batch", return_value=[{"id": 1, "zh": "没关系"}]):
                client.translate_blocks([SubtitleBlock(1, 0, 1, "大丈夫")], "ja", True, state)
            self.assertEqual(checkpoint_source_language(source), "ja")
            source.write_text("Now in English", encoding="utf-8")
            self.assertIsNone(checkpoint_source_language(source))
            for invalid in ([], {}, {"source_lang": "auto"}, {"source_lang": 7},
                            {"source_lang": "ja", "originals": []}):
                state.write_text(json.dumps(invalid), encoding="utf-8")
                self.assertIsNone(checkpoint_source_language(source))

    def test_short_word_and_acronym_are_cached_separately_in_either_order(self):
        import hashlib

        expected = {"US": "美国", "us": "我们"}
        for order in (("US", "us"), ("us", "US")):
            with self.subTest(order=order), tempfile.TemporaryDirectory() as d:
                client = TranslationClient(Path(d) / "cache.json", lambda _: None)
                old = hashlib.sha256(f"v2\n{client.model}\nbilingual\nzh\nus".encode()).hexdigest()
                client.cache[old] = "旧版混合结果"
                with patch.object(client, "_translate_batch", side_effect=lambda texts, *_: [
                        {"id": 1, "zh": expected[texts[0]]}]) as translate:
                    for word in order * 2:
                        result = client.translate_blocks([SubtitleBlock(1, 0, 1, word)], "en", True)
                        self.assertEqual(result, [expected[word]])
                self.assertEqual(translate.call_count, 2)

    @staticmethod
    def _client(d, **kw):
        return TranslationClient(
                                 Path(d) / "cache.json", lambda *a: None, **kw)

    def test_name_glossary_exact_name_overrides_old_cache(self):
        from subtitle_app.srt_utils import sentence_cache_key
        with tempfile.TemporaryDirectory() as d:
            client = self._client(d, name_translations={"ぬね": "甲名"})
            old_key = sentence_cache_key("ぬね", client.model, True, "zh")
            client.cache[old_key] = "モム"
            client._translate_batch = MagicMock()
            block = SubtitleBlock(index=1, start=0, end=1, text="ぬね")
            self.assertEqual(client.translate_blocks([block], "ja", True), ["甲名"])
            client._translate_batch.assert_not_called()

    def test_name_glossary_changes_prompt_and_cache_scope(self):
        with tempfile.TemporaryDirectory() as d:
            block = SubtitleBlock(index=1, start=0, end=1, text="ぬねは見てる")
            first = self._client(d, name_translations={"ぬね": "甲名", "モム": "乙名"})
            first._call_api = MagicMock(return_value={
                "choices": [{"message": {"content": '["モム在看"]'}}]
            })
            self.assertEqual(first.translate_blocks([block], "ja", True), ["甲名在看"])
            prompt = first._call_api.call_args.args[0]["messages"][0]["content"]
            self.assertIn("ぬね → 甲名", prompt)
            self.assertNotIn("モム → 乙名", prompt)
            second = self._client(d, name_translations={"ぬね": "丙名", "モム": "乙名"})
            second._translate_batch = MagicMock(return_value=[{"id": 1, "zh": "モム在看"}])
            self.assertEqual(second.translate_blocks([block], "ja", True), ["丙名在看"])
            second._translate_batch.assert_called_once()

    def test_old_model_cache_and_checkpoint_are_not_reused(self):
        from subtitle_app.srt_utils import sentence_cache_key
        for metadata in ({}, {"model": "hy-mt2"}):
            with self.subTest(metadata=metadata), tempfile.TemporaryDirectory() as d:
                client = self._client(d)
                self.assertEqual(client.model, "hy-mt3")
                client.cache[sentence_cache_key("Hello", "hy-mt2", True)] = "旧缓存"
                state = Path(d) / "resume.json"
                state.write_text(json.dumps({
                    **metadata, "target_lang": "zh", "originals": {"0": "Hello"},
                    "done": {"0": "旧断点"},
                }), encoding="utf-8")
                client._translate_batch = MagicMock(return_value=[{"id": 1, "zh": "你好"}])
                result = client.translate_blocks([SubtitleBlock(1, 0, 1, "Hello")], "en", True, state)
                client._translate_batch.assert_called_once()
                self.assertEqual(result, ["你好"])
                self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["model"], client.model)

    def test_changed_name_glossary_does_not_resume_old_translation(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "resume.json"
            state.write_text(json.dumps({"model": "hy-mt3", "target_lang": "zh", "done": {"0": "モム"},
                                         "originals": {"0": "ぬね"}}), encoding="utf-8")
            client = self._client(d, name_translations={"ぬね": "甲名"})
            block = SubtitleBlock(index=1, start=0, end=1, text="ぬね")
            self.assertEqual(client.translate_blocks([block], "ja", True, state_path=state),
                             ["甲名"])

    def test_translate_blocks_and_cache(self):
        from subtitle_app.config import cfg
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self._client(d).batch_size, cfg.translation.batch_size)
            client = self._client(d, batch_size=10)
            self.assertEqual(client.get_cache_size(), 0)
            blocks = [SubtitleBlock(index=1, start=0, end=1, text="Hello"),
                      SubtitleBlock(index=2, start=1, end=2, text="World")]
            client._translate_batch = MagicMock(return_value=[
                {"id": 1, "zh": "译Hello"}, {"id": 2, "zh": "译World"}])
            self.assertEqual(client.translate_blocks(blocks, "en", is_bilingual=True),
                             ["译Hello", "译World"])
            client._translate_batch.assert_called_once()
            # 第二次直接命中缓存，返回相同译文且不再请求模型。
            client._translate_batch.reset_mock()
            self.assertEqual(client.translate_blocks(blocks, "en", is_bilingual=True),
                             ["译Hello", "译World"])
            client._translate_batch.assert_not_called()

    def test_batch_size_zero_or_negative_clamped(self):
        """batch_size=0/负数会导致分批 range(0, len, 0) / `// 0` 崩溃，应钳位到至少 1"""
        c = TranslationClient(Path(tempfile.mktemp()),
                              lambda *a: None, batch_size=0)
        self.assertGreaterEqual(c.batch_size, 1)
        c2 = TranslationClient(Path(tempfile.mktemp()),
                               lambda *a: None, batch_size=-3)
        self.assertGreaterEqual(c2.batch_size, 1)


class TestParagraphContext(unittest.TestCase):
    """段落上下文（Bug #3）：同段批次串行带上文，跨段批次互不阻塞"""

    @staticmethod
    def _client(d, **kw):
        return TranslationClient(
                                 Path(d) / "cache.json", lambda *a: None, **kw)

    @staticmethod
    def _fake_translate(calls):
        def fake(texts, context="", depth=0):
            calls.append((list(texts), context))
            return [{"id": i + 1, "zh": f"译{t}"} for i, t in enumerate(texts)]
        return fake

    def test_same_para_batch_gets_previous_translation_as_context(self):
        """同段两批（batch_size=1）：第二批的 context 应包含第一批的译文"""
        with tempfile.TemporaryDirectory() as d:
            c = self._client(d, batch_size=1)
            # 两字幕时间连续（gap=0）→ 同一段落
            blocks = [SubtitleBlock(index=1, start=0, end=1, text="Hello one"),
                      SubtitleBlock(index=2, start=1, end=2, text="Hello two")]
            calls = []
            c._translate_batch = self._fake_translate(calls)
            c.translate_blocks(blocks, "en", is_bilingual=True)
            self.assertEqual(len(calls), 2)
            # 第一批无上文
            self.assertEqual(calls[0][1], "")
            # 第二批带上第一批译文（段内上下文连续）
            self.assertIn("（上文）译Hello one", calls[1][1])

    def test_context_uses_only_earlier_positions_in_source_order(self):
        from subtitle_app.srt_utils import sentence_cache_key
        with tempfile.TemporaryDirectory() as d:
            c = self._client(d, batch_size=1)
            blocks = [SubtitleBlock(i + 1, i, i + 1, text) for i, text in enumerate(
                ["Start", "Cached", "Middle", "Start", "Restored", "Last"])]
            c.cache[sentence_cache_key("Cached", c.model, True)] = "缓存"
            state = Path(d) / "resume.json"
            state.write_text(json.dumps({"model": "hy-mt3", "target_lang": "zh", "originals": {"4": "Restored"},
                                         "done": {"4": "恢复"}}), encoding="utf-8")
            calls = []
            c._translate_batch = self._fake_translate(calls)
            with patch("subtitle_app.translation.CONTEXT_WINDOW", 3):
                c.translate_blocks(blocks, "en", True, state)
            self.assertEqual(calls, [
                (["Start"], ""),
                (["Middle"], "（上文）译Start\n（上文）缓存\n"),
                (["Last"], "（上文）译Middle\n（上文）译Start\n（上文）恢复\n"),
            ])

    def test_cross_para_batches_not_blocked(self):
        """不同段落的批次不互相等待：一批阻塞时另一批仍开始执行"""
        with tempfile.TemporaryDirectory() as d:
            c = self._client(d, batch_size=1)
            # 时间间隔超过 PARAGRAPH_GAP → 不同段落
            blocks = [SubtitleBlock(index=1, start=0, end=1, text="Hello one"),
                      SubtitleBlock(index=2, start=10, end=11, text="Hello two")]
            entered = threading.Event()
            second = threading.Event()
            release = threading.Event()
            calls = {}

            def fake(texts, context="", depth=0):
                calls[texts[0]] = context
                if texts[0] == "Hello one":
                    entered.set()
                    release.wait(15)
                else:
                    second.set()
                return [{"id": i + 1, "zh": f"译{t}"} for i, t in enumerate(texts)]

            c._translate_batch = fake
            out = {}
            t = threading.Thread(target=lambda: out.setdefault(
                "r", c.translate_blocks(blocks, "en", is_bilingual=True,
                                        translation_concurrency=2)))
            t.start()
            try:
                self.assertTrue(entered.wait(3), "第一批应已开始")
                self.assertTrue(second.wait(5), "第一批仍在阻塞时第二批应开始")
                self.assertEqual(set(calls), {"Hello one", "Hello two"})
                self.assertEqual(calls["Hello two"], "")
            finally:
                release.set()
                t.join(5)
            self.assertFalse(t.is_alive(), "translate_blocks 应正常结束")
            self.assertEqual(len(out["r"]), 2)


class TestRecursionProtection(unittest.TestCase):
    """递归深度保护测试"""

    def test_recursion_and_fallback_paths(self):
        """递归深度保护 + 各类缓存/断点/回填路径共用一套覆盖"""
        from subtitle_app.translation import MAX_RECURSION_DEPTH
        client = TranslationClient(
                                   Path(tempfile.mktemp()), lambda *a: None, batch_size=5)
        # 超过递归深度 → 返回原文
        def always_fail(texts_, context="", depth=0):
            raise RuntimeError("mock fail")
        client._call_api = always_fail
        result = client._translate_batch(["a", "b", "c"], depth=MAX_RECURSION_DEPTH)
        self.assertEqual([item["zh"] for item in result], ["a", "b", "c"])
        # 单句 API 失败 → 纯文本兜底
        def raise_err(payload, headers):
            raise RuntimeError("fail")
        client._call_api = raise_err
        result = client._translate_batch(["hello"])
        self.assertEqual(result[0]["zh"], "hello")
        # 中文源保持原文；缓存命中由 TestTranslationClient 覆盖
        with tempfile.TemporaryDirectory() as d:
            c = TranslationClient(
                                  Path(d) / "cache.json", lambda *a: None, batch_size=10)
            blocks = [SubtitleBlock(index=1, start=0, end=1, text="你好世界")]
            mock = MagicMock(return_value=[{"id": 1, "zh": "你好世界"}])
            c._translate_batch = mock
            self.assertEqual(c.translate_blocks(blocks, "zh", is_bilingual=True),
                             ["你好世界"])
        # 缓存/断点 state 里的空串不应阻止重新翻译
        from subtitle_app.srt_utils import sentence_cache_key
        with tempfile.TemporaryDirectory() as d:
            c = TranslationClient(
                                  Path(d) / "cache.json", lambda *a: None, batch_size=10)
            blocks = [SubtitleBlock(index=1, start=0, end=1, text="Hello")]
            key = sentence_cache_key("Hello", c.model, True)
            c.cache[key] = ""
            c._translate_batch = lambda texts, context="", depth=0: [
                {"id": 1, "zh": "你好"}]
            self.assertEqual(c.translate_blocks(blocks, "en", is_bilingual=True),
                             ["你好"])
        with tempfile.TemporaryDirectory() as d:
            c = TranslationClient(
                                  Path(d) / "cache.json", lambda *a: None, batch_size=10)
            blocks = [SubtitleBlock(index=1, start=0, end=1, text="Hello")]
            state = Path(d) / "t.translate_state.json"
            state.write_text(
                '{"done":{"0":""},"originals":{"0":"Hello"}}',
                encoding="utf-8",
            )
            c._translate_batch = lambda texts, context="", depth=0: [
                {"id": 1, "zh": "你好"}]
            res = c.translate_blocks(blocks, "en", is_bilingual=True, state_path=state)
            self.assertEqual(res, ["你好"])
        # API 漏 id 时按顺序回填，不整块丢弃
        with tempfile.TemporaryDirectory() as d:
            c = TranslationClient(
                                  Path(d) / "cache.json", lambda *a: None, batch_size=10)
            blocks = [
                SubtitleBlock(index=1, start=0, end=1, text="Hello"),
                SubtitleBlock(index=2, start=1, end=2, text="World"),
            ]
            # 无 id，仅按顺序返回
            c._translate_batch = lambda texts, context="", depth=0: [
                {"zh": f"译{t}"} for t in texts]
            res = c.translate_blocks(blocks, "en", is_bilingual=True)
            self.assertEqual(res, ["译Hello", "译World"])

    def test_reassemble_partial_sentences(self):
        """多句块中部分成功时，应拼合「译文+未译原文」而非整块回退"""
        from subtitle_app.translation import _reassemble_blocks
        blocks = [SubtitleBlock(1, 0, 2, "Hello. World.")]
        flat = [(0, 0, "Hello."), (1, 0, "World.")]
        sent_trans = {0: "你好。", 1: ""}  # 第二句未译
        out = _reassemble_blocks(blocks, flat, sent_trans)
        self.assertEqual(len(out), 1)
        self.assertIn("你好。", out[0])
        self.assertIn("World.", out[0])


class TestSharedCache(unittest.TestCase):
    """进程级共享缓存：多个 TranslationClient 共享同一内存 dict，
    写回磁盘时不再互相覆盖（并发流水线回归测试）"""

    def test_invalid_cache_roots_are_backed_up_and_rebuilt(self):
        for raw in (b"[]", b"null", b"42", b'"text"', b"{", b"\xff"):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as d:
                path = Path(d) / "cache.json"
                path.write_bytes(raw)
                events = []
                client = TranslationClient(path, events.append)
                self.assertEqual(client.cache, {})
                self.assertEqual(next(path.parent.glob("*.invalid")).read_bytes(), raw)
                self.assertTrue(any(e.get("level") == "WARNING" for e in events))
                with patch.object(client, "_translate_batch", return_value=[{"id": 1, "zh": "你好"}]):
                    client.translate_blocks([SubtitleBlock(1, 0, 1, "Hello")], "en", True)
                self.assertEqual(list(json.loads(path.read_bytes()).values()), ["你好"])

    def test_mixed_cache_retains_hits_and_protects_original_if_backup_fails(self):
        from subtitle_app.local_service import local_model_name
        from subtitle_app.srt_utils import sentence_cache_key
        from subtitle_app.translation import remove_shared_cache_entries, shared_cache_snapshot

        key = sentence_cache_key("Hello", local_model_name(), True)
        for fail in (False, True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as d:
                path = Path(d) / "cache.json"
                raw = json.dumps({key: "你好", "null": None, "bad": [], "empty": " "}).encode()
                path.write_bytes(raw)
                original_open = Path.open

                def open_file(file, mode="r", *args, **kwargs):
                    if fail and mode == "xb":
                        raise PermissionError()
                    return original_open(file, mode, *args, **kwargs)

                with patch.object(Path, "open", open_file):
                    self.assertEqual(shared_cache_snapshot(path), {key: "你好"})
                events = []
                client = TranslationClient(path, events.append)
                self.assertIn("仅使用内存" if fail else "已备份", events[0]["message"])
                second = TranslationClient(path, events.append)
                self.assertIs(client.cache, second.cache)
                with patch.object(client, "_translate_batch", side_effect=AssertionError):
                    self.assertEqual(client.translate_blocks(
                        [SubtitleBlock(1, 0, 1, "Hello")], "en", True), ["你好"])
                self.assertEqual(remove_shared_cache_entries(shared_cache_snapshot(path), path), 1)
                self.assertEqual(second.cache, {})
                second._save_cache()
                self.assertEqual(path.read_bytes(), raw if fail else b"{}")

    def test_unreadable_cache_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cache.json"
            path.write_bytes(b'{"saved":"text"}')
            events = []
            with patch.object(Path, "read_bytes", side_effect=PermissionError):
                client = TranslationClient(path, events.append)
            client.cache["new"] = "text"
            client._save_cache()
            self.assertIn("仅使用内存", events[0]["message"])
            self.assertEqual(path.read_bytes(), b'{"saved":"text"}')

    def test_shared_cache_share_persist_switch(self):
        # 同一路径共享同一 dict；后写回不丢先写回的条目
        with tempfile.TemporaryDirectory() as d:
            cache_path = Path(d) / "cache.json"
            c1 = TranslationClient( cache_path, lambda *a: None)
            c2 = TranslationClient( cache_path, lambda *a: None)
            c1.cache["k1"] = "v1"
            self.assertEqual(c2.cache.get("k1"), "v1")
            c2.cache["k2"] = "v2"
            c2._save_cache()  # 后写回的 client 不能丢先写回的条目
            from subtitle_app.srt_utils import load_json
            disk = load_json(cache_path, {})
            self.assertEqual(disk.get("k1"), "v1")
            self.assertEqual(disk.get("k2"), "v2")
        # 换路径 → 切换独立缓存
        with tempfile.TemporaryDirectory() as d:
            path_a = Path(d) / "a.json"
            path_b = Path(d) / "b.json"
            ca = TranslationClient( path_a, lambda *a: None)
            ca.cache["only_a"] = "1"
            cb = TranslationClient( path_b, lambda *a: None)
            self.assertNotIn("only_a", cb.cache)
            cb.cache["only_b"] = "1"
            self.assertNotIn("only_b", ca.cache)


class TestApplyBatchTranslations(unittest.TestCase):
    """_apply_batch_translations 的 id 对齐与缓存保护"""

    @staticmethod
    def _run(batch, translations, t2g=None):
        from subtitle_app.translation import _apply_batch_translations
        sent_trans, cache = {}, {}
        lock = threading.Lock()
        t2g = t2g or {t: [i] for i, t in enumerate(batch)}
        applied = _apply_batch_translations(batch, translations, t2g, sent_trans,
                                            cache, lock, "m", True)
        return sent_trans, cache, applied

    def test_zh_equal_orig_and_wrong_count(self):
        # 模型把原文当译文返回（拒译）：不固化进缓存，也不当作有效译文
        sent_trans, cache, applied = self._run(
            ["你好", "世界"], [{"id": 1, "zh": "你好"}])
        self.assertEqual(cache, {})
        self.assertNotIn(0, sent_trans)
        self.assertEqual(applied[0], ("你好", ""))
        # 返回条数不足时不做硬顺序回退：第 j 条译文不会错配给第 i 条
        sent_trans, cache, applied = self._run(
            ["A", "B", "C"], [{"id": 2, "zh": "译B"}])
        self.assertEqual(sent_trans.get(1), "译B")
        self.assertNotIn(0, sent_trans)
        self.assertNotIn(2, sent_trans)

    def test_invalid_ids_are_not_guessed(self):
        for ids in ((1, 1), (0, 2), (1, None), (1.5, 2)):
            with self.subTest(ids=ids):
                done, cache, applied = self._run(
                    ["A", "B"], [{"id": sid, "zh": text}
                                 for sid, text in zip(ids, ("甲", "乙"))])
                self.assertEqual((done, cache, applied), ({}, {}, []))

    def test_incomplete_or_duplicate_response_is_split(self):
        for bad_items in (["甲"], [{"id": 1, "zh": "甲"}, {"id": 1, "zh": "乙"}]):
            with self.subTest(items=bad_items), tempfile.TemporaryDirectory() as d:
                client = TranslationClient(Path(d) / "cache.json", lambda e: None)
                def response(items):
                    return {"choices": [{"message": {"content": json.dumps(items)}}]}
                client._call_api = MagicMock(side_effect=[response(bad_items),
                                                          response(["甲"]), response(["乙"])])
                self.assertEqual(client._translate_batch(["A", "B"]),
                                 [{"id": 1, "zh": "甲"}, {"id": 2, "zh": "乙"}])
                self.assertEqual(client._call_api.call_count, 3)

    def test_translation_validation_preserves_names(self):
        cases = [
            ("Hello", "hello!", {}, False),
            ("明日は学校に行きます", "明日は学校に行きます。", {}, False),
            ("先生、本人だったりして?", "老师、本人だったりして?", {}, False),
            ("Hello", "抱歉，无法提供翻译", {}, False),
            ("ミクが来た", "ミク来了", {}, True),
            ("ゆうなが来た", "ゆうな来了", {"ゆうな": "ゆうな"}, True),
            ("Hello", "你好", {}, True),
            ("Straße", " STRASSE。", {}, False),
            ("a b?", "A，B", {}, False),
            ("Hello", "Hello 你好", {}, True),
        ]
        for source, target, names, expected in cases:
            with self.subTest(target=target):
                self.assertEqual(_valid_translation(source, target, "zh", names), expected)

    def test_invalid_cache_and_state_are_retranslated(self):
        from subtitle_app.srt_utils import sentence_cache_key
        with tempfile.TemporaryDirectory() as d:
            client = TranslationClient(Path(d) / "cache.json", lambda e: None)
            source = "明日は学校に行きます"
            state = Path(d) / "state.json"
            state.write_text(json.dumps({"model": "hy-mt3", "target_lang": "zh", "done": {"0": source + "。"},
                                         "originals": {"0": source}}), encoding="utf-8")
            client.cache[sentence_cache_key(source, client.model, True)] = source + "。"
            client._translate_batch = MagicMock(return_value=[{"id": 1, "zh": "明天去学校"}])
            self.assertEqual(client.translate_blocks([SubtitleBlock(1, 0, 1, source)],
                                                     "ja", True, state), ["明天去学校"])
            client._translate_batch.assert_called_once()


class TestTranslateSplit(unittest.TestCase):
    """递归拆批后第二个子批的 id 需重新编号，避免回填错位"""

    def test_second_half_ids_renumbered(self):
        c = TranslationClient(Path(tempfile.mktemp()),
                              lambda *a: None, batch_size=10)
        c._translate_batch = lambda texts, context="", depth=0: [
            {"id": i + 1, "zh": f"译{t}"} for i, t in enumerate(texts)]
        out = c._translate_split(["a", "b", "c", "d"], 0)
        ids = [item["id"] for item in out]
        self.assertEqual(ids, [1, 2, 3, 4])
        self.assertEqual([item["zh"] for item in out], ["译a", "译b", "译c", "译d"])

    def test_offset_uses_mid_when_left_short(self):
        """回归：左半批 API 少返回条目时，偏移仍按 mid 计算

        旧逻辑 offset = len(left)：左半批截断丢项时右半批 id 整体前移，
        译文错位并经持久缓存污染后续所有运行。
        """
        c = TranslationClient(Path(tempfile.mktemp()),
                              lambda *a: None, batch_size=10)

        def fake_batch(texts, context="", depth=0):
            if texts == ["a", "b"]:
                # 模拟 API 截断：只返回 1 条（丢 "b"）
                return [{"id": 1, "zh": "译a"}]
            return [{"id": i + 1, "zh": f"译{t}"} for i, t in enumerate(texts)]

        c._translate_batch = fake_batch
        out = c._translate_split(["a", "b", "c", "d"], 0)
        by_id = {it["id"]: it["zh"] for it in out}
        # 右半批 id 必须从 mid+1=3 开始，不受左半批丢项影响
        self.assertEqual(by_id.get(3), "译c")
        self.assertEqual(by_id.get(4), "译d")
        self.assertNotIn(2, by_id)  # b 丢失就是丢失，不得把 c 的译文顶到 b 的位置


class TestStopAndBreaker(unittest.TestCase):
    """用户停止 + API 熔断：停止快速生效，死 API 不再白烧请求"""

    @staticmethod
    def _client(d, **kw):
        return TranslationClient(
                                 Path(d) / "cache.json", lambda *a: None, **kw)

    @staticmethod
    def _blocks(n):
        return [SubtitleBlock(index=i, start=i, end=i + 1, text=f"T{i}")
                for i in range(1, n + 1)]

    def test_periodic_delta_contains_new_ids_and_final_snapshot_is_complete(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "clip.translate_state.json"
            client = self._client(d, batch_size=1)
            blocks = self._blocks(7)
            blocks[-1].text = "T2"  # 同一句在尾部再次出现。
            first_saved, fifth_saved = threading.Event(), threading.Event()
            journal = CheckpointJournal(state)
            first = None

            def translate(texts, *_):
                if texts[0] == "T2":
                    self.assertTrue(first_saved.wait(3))
                if texts[0] == "T6":
                    self.assertTrue(fifth_saved.wait(3))
                return [{"id": 1, "zh": "译" + texts[0]}]

            def progress(event):
                nonlocal first
                if event.get("detail") == "批次 1/6 完成":
                    first = state.read_bytes()
                    first_saved.set()
                if event.get("detail") == "批次 5/6 完成":
                    try:
                        self.assertEqual(state.read_bytes(), first)
                        self.assertEqual(list(journal.records()), [{"done": {
                            "1": "译T2", "2": "译T3", "3": "译T4", "4": "译T5", "6": "译T2"}}])
                        fresh = TranslationClient(Path(d) / "fresh.json", lambda e: None)
                        restored = fresh._prepare_translation(blocks, True, state)
                        self.assertEqual(restored.pending, {"T6": [5]})
                    finally:
                        fifth_saved.set()

            client.post_ui = progress
            client._translate_batch = translate
            result = client.translate_blocks(blocks, "en", True, state)
            self.assertEqual(result, ["译" + b.text for b in blocks])
            self.assertEqual(len(json.loads(state.read_bytes())["done"]), 7)
            self.assertFalse(journal.path.exists())

    def test_damaged_delta_stops_at_last_committed_record_and_rechecks_source(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "clip.translate_state.json"
            blocks = self._blocks(4)
            c = self._client(d)
            plan = c._prepare_translation(blocks, True, state)
            plan.translated[0] = "第一句"
            c._save_state(plan, final=False)
            journal = plan.journal
            for i in range(1, 4):
                journal.append({"done": {str(i): f"译文{i}"}})
            lines = journal.path.read_bytes().splitlines(keepends=True)
            for damaged in (lines[2][:-3], lines[2].replace(b'"2"', b'"3"') + lines[3], lines[3]):
                with self.subTest(damaged=damaged):
                    journal.path.write_bytes(b"".join(lines[:2]) + damaged)
                    self.assertEqual(c._prepare_translation(blocks, True, state).pending,
                                     {"T3": [2], "T4": [3]})
            journal.path.write_bytes(b"".join(lines))
            blocks[1].text = "Changed"
            self.assertEqual(c._prepare_translation(blocks, True, state).pending, {"Changed": [1]})
            other = self._client(d, name_translations={"Ann": "安"})
            self.assertEqual(len(other._prepare_translation(blocks, True, state).pending), 4)
            edited = json.loads(state.read_bytes())
            edited["done"]["0"] = "手工修改"
            state.write_text(json.dumps(edited), encoding="utf-8")
            restored = c._prepare_translation(blocks, True, state)
            self.assertEqual(restored.translated[0], "手工修改")
            self.assertEqual(len(restored.pending), 3)

    def test_append_failure_rebases_and_failed_replace_preserves_prior_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "clip.translate_state.json"
            client = self._client(d)
            plan = client._prepare_translation(self._blocks(3), True, state)
            plan.translated[0] = "甲"
            client._save_state(plan, final=False)
            plan.translated[1] = "乙"
            plan.dirty.add(1)
            with patch.object(CheckpointJournal, "append", side_effect=OSError("disk")):
                client._save_state(plan, final=False)
            self.assertEqual(json.loads(state.read_bytes())["done"], {"0": "甲", "1": "乙"})
            plan.translated[2] = "丙"
            plan.dirty.add(2)
            client._save_state(plan, final=False)
            previous = (state.read_bytes(), plan.journal.path.read_bytes())
            with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
                client._save_state(plan)
            self.assertEqual((state.read_bytes(), plan.journal.path.read_bytes()), previous)
            self.assertFalse(client._prepare_translation(self._blocks(3), True, state).pending)

    def test_foreign_delta_file_is_not_replaced_or_deleted(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "clip.translate_state.json"
            c = self._client(d)
            plan = c._prepare_translation(self._blocks(1), True, state)
            journal = CheckpointJournal(state)
            journal.path.write_bytes(b"unrelated")
            c._save_state(plan, final=False)
            self.assertIsNone(plan.journal)
            c._save_state(plan)
            self.assertEqual(journal.path.read_bytes(), b"unrelated")

    def test_invalid_checkpoint_kept_and_retranslated(self):
        for raw in ("null", "[]", '{"done":[]}', '{"originals":null}'):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as d:
                state = Path(d) / "lesson.translate_state.json"
                state.write_text(raw, encoding="utf-8")
                client = self._client(d)
                client._translate_batch = MagicMock(return_value=[{"id": 1, "zh": "一句译文"}])
                result = client.translate_blocks(self._blocks(1), "en", True, state)
                self.assertIn("一句译文", result[0])
                self.assertEqual([p.read_text() for p in Path(d).glob("*.invalid")], [raw])

    def test_stop_check_aborts_pending_batches(self):
        """stop_check 置位后：不再发起新批次，未开始的批次被取消，抛 TranslationStopped"""
        from subtitle_app.translation import TranslationStopped
        with tempfile.TemporaryDirectory() as d:
            c = self._client(d, batch_size=1)
            calls = []
            stop = threading.Event()

            def fake(texts, context="", depth=0):
                calls.append(list(texts))
                if len(calls) >= 2:
                    stop.set()
                return [{"id": i + 1, "zh": f"译{t}"} for i, t in enumerate(texts)]

            c._translate_batch = fake
            with self.assertRaises(TranslationStopped):
                c.translate_blocks(self._blocks(5), "en", True,
                                   translation_concurrency=1, stop_check=stop.is_set)
            self.assertLess(len(calls), 5, "停止后不应继续翻译剩余批次")

    def test_stop_during_wait_saves_checkpoint_without_waiting_again(self):
        """请求仍未结束时，收到停止信号后在下一次轮询立即保存并返回。"""
        from concurrent.futures import TimeoutError
        from subtitle_app.translation import TranslationStopped
        from subtitle_app.srt_utils import load_json
        with tempfile.TemporaryDirectory() as d:
            c = self._client(d, batch_size=1)
            stop = threading.Event()
            future = MagicMock()

            def wait_for_result(timeout):
                stop.set()
                raise TimeoutError()

            future.done.return_value = False
            future.result.side_effect = wait_for_result
            executor = MagicMock()
            executor.submit.return_value = future
            state_path = Path(d) / "state.json"
            with patch("subtitle_app.translation._executor_scope") as scope:
                scope.return_value.__enter__.return_value = executor
                with self.assertRaises(TranslationStopped):
                    c.translate_blocks(self._blocks(1), "en", True,
                                       state_path=state_path, stop_check=stop.is_set)
            future.result.assert_called_once_with(timeout=0.25)
            future.cancel.assert_called_once()
            state = load_json(state_path, {})
            self.assertEqual(state["target_lang"], "zh")
            self.assertEqual(state["originals"], {"0": "T1"})

    def test_first_batch_wait_does_not_queue_the_whole_file(self):
        from subtitle_app.translation import TranslationStopped
        with tempfile.TemporaryDirectory() as d:
            for concurrency in (1, 3):
                with self.subTest(concurrency=concurrency):
                    client = self._client(d, batch_size=1)
                    executor = MagicMock()
                    with patch("subtitle_app.translation._executor_scope") as scope, \
                            patch.object(client, "_wait_for_batch", side_effect=TranslationStopped):
                        scope.return_value.__enter__.return_value = executor
                        with self.assertRaises(TranslationStopped):
                            client.translate_blocks(self._blocks(100), "en", True,
                                                    translation_concurrency=concurrency)
                    self.assertEqual(executor.submit.call_count, concurrency)
                    self.assertEqual(executor.submit.return_value.cancel.call_count, concurrency)

    def test_cancelled_request_cannot_repopulate_cache_after_return(self):
        from subtitle_app.translation import TranslationStopped
        started, release = threading.Event(), threading.Event()
        with tempfile.TemporaryDirectory() as d:
            client = self._client(d, batch_size=1)
            executor = ThreadPoolExecutor(max_workers=1)

            def request(*_):
                started.set()
                release.wait(5)
                return [{"id": 1, "zh": "迟到的翻译"}]

            def stop_during_request(*_):
                self.assertTrue(started.wait(3))
                raise TranslationStopped()

            client._translate_batch = request
            try:
                with patch("subtitle_app.translation.ThreadPoolExecutor", return_value=executor), \
                        patch.object(client, "_wait_for_batch", side_effect=stop_during_request):
                    with self.assertRaises(TranslationStopped):
                        client.translate_blocks(self._blocks(2), "en", True)
            finally:
                release.set()
                executor.shutdown(wait=True)
            self.assertEqual(client.cache, {})

    def test_stop_during_repair_ignores_late_result_and_keeps_completed_sentences(self):
        from subtitle_app.translation import TranslationStopped
        for plain in (False, True):
            with self.subTest(plain=plain), tempfile.TemporaryDirectory() as d:
                client = self._client(d, batch_size=2)
                stop, release, finished = threading.Event(), threading.Event(), threading.Event()
                state = Path(d) / "state.json"

                def delayed(*_):
                    stop.set()
                    release.wait(5)
                    finished.set()
                    return [{"id": 1, "zh": "迟到的响应"}]

                def batch(texts, *_):
                    if len(texts) == 2:
                        return [{"id": 1, "zh": "已完成"}, {"id": 2, "zh": "T2"}]
                    return [{"id": 1, "zh": "T2"}] if plain else delayed()

                client._translate_batch = batch
                client._call_api_single_plain = MagicMock(side_effect=delayed)
                try:
                    with self.assertRaises(TranslationStopped):
                        client.translate_blocks(self._blocks(2), "en", True, state, stop_check=stop.is_set)
                    self.assertFalse(finished.is_set())
                finally:
                    release.set()
                    self.assertTrue(finished.wait(3))
                self.assertEqual(client._call_api_single_plain.call_count, int(plain))
                self.assertEqual(list(client.cache.values()), ["已完成"])
                self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["done"], {"0": "已完成"})

    def test_empty_batches_trip_breaker(self):
        """连续多批 0 有效译文（全部拒译）→ 空批熔断中止，不再逐句补翻"""
        with tempfile.TemporaryDirectory() as d:
            c = self._client(d, batch_size=1)
            calls = []
            release = threading.Event()

            def fake(texts, context="", depth=0):
                calls.append(list(texts))
                if len(calls) > 3:
                    # 模拟第 4 批起仍在途：给主线程时间触发熔断并取消排队批次
                    release.wait(5)
                # 拒译：返回原文 → applied 计 0
                return [{"id": i + 1, "zh": t} for i, t in enumerate(texts)]

            c._translate_batch = fake
            try:
                with self.assertRaises(RuntimeError) as ctx:
                    c.translate_blocks(self._blocks(6), "en", True,
                                       translation_concurrency=1)
            finally:
                release.set()
            self.assertIn("无有效译文", str(ctx.exception))
            # 串行时先处理结果再提交下一批，不能在熔断后发出第 4 个请求。
            self.assertEqual(len(calls), 3)

    def test_breaker_does_not_wait_for_inflight_batch(self):
        """熔断/停止后不等待在途批次：死 API 场景下中止应立即返回。

        旧实现 `with ThreadPoolExecutor` 的 __exit__ 会 shutdown(wait=True)，
        等待在途批次跑完（其阻塞在 API 请求，最多 api_timeout=600s），
        用户点停止后 UI 会被拖住。修复后异常路径立即释放线程池。
        """
        with tempfile.TemporaryDirectory() as d:
            c = self._client(d, batch_size=1)
            calls = []
            release = threading.Event()

            def fake(texts, context="", depth=0):
                calls.append(list(texts))
                if len(calls) > 3:
                    release.wait(10)  # 第 4 批起模拟在途慢请求（无法中断）
                return [{"id": i + 1, "zh": t} for i, t in enumerate(texts)]

            c._translate_batch = fake
            executor = ThreadPoolExecutor(max_workers=1)
            try:
                with patch("subtitle_app.translation.ThreadPoolExecutor", return_value=executor), \
                        patch.object(executor, "shutdown", wraps=executor.shutdown) as shutdown:
                    with self.assertRaisesRegex(RuntimeError, "无有效译文"):
                        c.translate_blocks(self._blocks(6), "en", True, translation_concurrency=1)
                    shutdown.assert_called_once_with(wait=False, cancel_futures=True)
            finally:
                release.set()
                executor.shutdown(wait=True)

    def test_network_error_does_not_split(self):
        """网络不可达（ApiUnavailableError）不拆批递归：一次失败即中止"""
        from subtitle_app.translation import ApiUnavailableError
        c = TranslationClient(Path(tempfile.mktemp()),
                              lambda *a: None, batch_size=10)
        calls = []

        def fake_api(payload, headers):
            calls.append(1)
            raise ApiUnavailableError("网络错误")

        c._call_api = fake_api
        with self.assertRaises(ApiUnavailableError):
            c._translate_batch(["a", "b", "c", "d"])
        self.assertEqual(len(calls), 1, "网络类错误不应触发拆批重试")

    def test_invalid_request_splits_without_repeating_the_same_payload(self):
        from urllib.error import HTTPError

        for code in (400, 413, 422):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as d, \
                    patch("subtitle_app.translation.trusted_service", return_value=True) as trusted, \
                    patch("subtitle_app.translation.time.sleep") as sleep, \
                    patch("urllib.request.build_opener") as opener:
                client = self._client(d)
                request = opener.return_value.open
                sent = []

                def respond(req, timeout):
                    batch = json.loads(json.loads(req.data)["messages"][-1]["content"])
                    sent.append(batch)
                    if len(batch) > 1:
                        raise HTTPError(client.endpoint, code, "invalid batch", {}, None)
                    response = MagicMock()
                    response.__enter__.return_value.read.return_value = json.dumps(
                        {"translations": ["译" + batch[0]]}).encode()
                    return response

                request.side_effect = respond
                self.assertEqual(client._translate_batch(["One", "Two"]),
                                 [{"id": 1, "zh": "译One"}, {"id": 2, "zh": "译Two"}])
                self.assertEqual(sent, [["One", "Two"], ["One"], ["Two"]])
                self.assertEqual(trusted.call_count, 3)
                sleep.assert_not_called()

    def test_service_http_errors_stop_without_splitting_and_save_progress(self):
        from urllib.error import HTTPError
        from subtitle_app.translation import ApiUnavailableError
        for code in (503, 429, 404):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as d:
                state = Path(d) / "state.json"
                client = self._client(d, batch_size=20)
                blocks = self._blocks(40)
                for i, block in enumerate(blocks):
                    block.start, block.end = i * 10, i * 10 + 1
                with patch("subtitle_app.translation.trusted_service", return_value=True), \
                        patch("subtitle_app.translation.API_RETRY_COUNT", 3), \
                        patch("subtitle_app.translation.time.sleep") as sleep, \
                        patch("urllib.request.build_opener") as opener:
                    request = opener.return_value.open
                    request.side_effect = HTTPError(client.endpoint, code, "unavailable", {}, None)
                    with self.assertRaisesRegex(ApiUnavailableError, str(code)):
                        client.translate_blocks(blocks, "en", True, state)
                self.assertEqual(request.call_count, 3)
                self.assertEqual(sleep.call_count, 2)
                data = json.loads(state.read_text(encoding="utf-8"))
                self.assertEqual(len(data["originals"]), len(blocks))
                self.assertEqual(data["done"], {})

    def test_service_failure_during_plain_repair_preserves_prior_translations(self):
        from subtitle_app.translation import ApiUnavailableError
        with tempfile.TemporaryDirectory() as d:
            c = self._client(d)
            state = Path(d) / "state.json"
            c._translate_batch = MagicMock(side_effect=[
                [{"id": 1, "zh": "有效"}, {"id": 2, "zh": "T2"}], [{"id": 1, "zh": "T2"}]])
            c._call_api = MagicMock(side_effect=ApiUnavailableError("HTTP 503"))
            with self.assertRaises(ApiUnavailableError):
                c.translate_blocks(self._blocks(2), "en", True, state)
            c._call_api.assert_called_once()
            self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["done"], {"0": "有效"})

    def test_preview_rebuilds_only_for_batches_in_preview_range(self):
        from subtitle_app.translation import _reassemble_blocks
        with tempfile.TemporaryDirectory() as d:
            c = self._client(d, batch_size=20)
            c._translate_batch = lambda texts, *_: [{"zh": f"译{text}"} for text in texts]
            previews = []
            with patch("subtitle_app.translation._reassemble_blocks", wraps=_reassemble_blocks) as build:
                result = c.translate_blocks(self._blocks(300), "en", True, on_preview=previews.append)
            self.assertEqual(len(result), 300)
            self.assertEqual(previews[-1], result[:100])
            self.assertLessEqual(build.call_count, 7)  # 初始化、前 5 批和最终全文。

    def test_missing_fix_breaks_after_consecutive_failures(self):
        """补翻兜底熔断：连续 20 句无有效译文 → 放弃剩余补翻（不再拖死文件）"""
        with tempfile.TemporaryDirectory() as d:
            c = self._client(d, batch_size=20)
            logs = []
            c.post_ui = lambda e: logs.append(e) if isinstance(e, dict) and e.get("type") == "log" else None
            # 25 句、批 20 → 主阶段 2 批（不触发空批熔断），全部拒译
            c._translate_batch = lambda texts, context="", depth=0: [
                {"id": i + 1, "zh": t} for i, t in enumerate(texts)]
            c._call_api_single_plain = MagicMock(side_effect=lambda text: [{"id": 1, "zh": text}])
            state = Path(d) / "state.json"
            with self.assertRaises(IncompleteTranslation) as raised:
                c.translate_blocks(self._blocks(25), "en", True, state)
            self.assertEqual(len(raised.exception.texts), 25)
            self.assertEqual(raised.exception.missing_count, 25)
            self.assertEqual(c._call_api_single_plain.call_count, 20)
            self.assertEqual(json.loads(state.read_text())["done"], {})
            self.assertTrue(any("放弃剩余补翻" in l.get("message", "") for l in logs),
                            "补翻连续失败应触发熔断日志")

    def test_progress_never_reaches_complete_before_missing_translation_repair(self):
        with tempfile.TemporaryDirectory() as d:
            client = self._client(d, batch_size=20)
            events = []
            client.post_ui = events.append
            calls = []

            def translate(texts, context="", depth=0):
                calls.append(list(texts))
                # 主批留下漏译，后续逐句补翻成功。
                return [{"id": i + 1, "zh": text if len(calls) == 1 else "译文"}
                        for i, text in enumerate(texts)]

            client._translate_batch = translate
            client.translate_blocks(self._blocks(12), "en", True)
            progress = [e for e in events if e.get("type") == "progress"]
            percentages = [e["percent"] for e in progress]
            self.assertTrue(any("补翻进度" in e.get("detail", "") for e in progress))
            self.assertEqual(percentages, sorted(percentages))
            self.assertEqual(percentages[-1], 100)
            self.assertTrue(all(p < 100 for p in percentages[:-1]))

    def test_plain_repair_success_and_stop(self):
        from subtitle_app.translation import TranslationStopped
        for stopped in (False, True):
            with self.subTest(stopped=stopped), tempfile.TemporaryDirectory() as d:
                events = []
                client = self._client(d)
                client.post_ui = events.append
                client._translate_batch = MagicMock(return_value=[{"id": 1, "zh": "T1!"}])
                client._call_api_single_plain = MagicMock(
                    side_effect=TranslationStopped() if stopped else None,
                    return_value=[{"id": 1, "zh": "译文"}])
                state = Path(d) / "state.json"
                if stopped:
                    with self.assertRaises(TranslationStopped):
                        client.translate_blocks(self._blocks(1), "en", True, state)
                    self.assertTrue(state.exists())
                    self.assertFalse(any(e.get("percent") == 100 for e in events))
                else:
                    self.assertEqual(client.translate_blocks(self._blocks(1), "en", True, state),
                                     ["译文"])
                client._call_api_single_plain.assert_called_once_with("T1")


class TestCacheLRU(unittest.TestCase):
    """缓存淘汰按 LRU：命中即触碰，超额时裁掉最久未用而非最早插入"""

    @staticmethod
    def _client(d, **kw):
        return TranslationClient(
                                 Path(d) / "cache.json", lambda *a: None, **kw)

    def test_repeated_lines_reuse_validation_but_refresh_cache_order(self):
        import subtitle_app.translation as tr
        with tempfile.TemporaryDirectory() as d:
            c = self._client(d)
            keys = [tr.sentence_cache_key(text, c._cache_model, True) for text in ("Hi", "Bye")]
            c.cache.update(zip(keys, ("你好", "再见")))
            lines = ["Hi", "Need translation", "Bye", "Hi", "Need translation"]
            blocks = [SubtitleBlock(i, i, i + 1, text) for i, text in enumerate(lines)]
            with patch.object(tr, "_valid_translation", wraps=tr._valid_translation) as check:
                plan = c._prepare_translation(blocks, True, None)
            self.assertEqual(plan.pending, {"Need translation": [1, 4]})
            self.assertEqual(plan.translated, {0: "你好", 1: "", 2: "再见", 3: "你好", 4: ""})
            self.assertEqual(list(c.cache), keys[::-1])
            self.assertEqual([call.args[0] for call in check.call_args_list if call.args[1]], ["Hi", "Bye"])

    def test_touch_moves_key_to_end_and_eviction_keeps_recent(self):
        import subtitle_app.translation as tr
        with tempfile.TemporaryDirectory() as d:
            c = self._client(d, batch_size=10)
            for k in "abcdef":
                c.cache[k] = k.upper()
            c.cache["a"] = c.cache.pop("a")  # 触碰 a → 移到末尾（最近使用）
            self.assertEqual(list(c.cache.keys())[-1], "a")
            with patch.object(tr, "MAX_CACHE_ENTRIES", 4):
                c._save_cache()
            # 6 条超额 → 保留 2 条：最久未用的 b..e 被裁，f 与最近使用的 a 存活
            self.assertEqual(set(c.cache.keys()), {"f", "a"})


class TestSharedCacheManagement(unittest.TestCase):
    """缓存管理 API：就地清空/删除，已创建的 client 同步可见"""

    def test_remove_failure_does_not_change_active_cache(self):
        from subtitle_app.translation import remove_shared_cache_entries, shared_cache_snapshot
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cache.json"
            client = TranslationClient(path, lambda *a: None)
            client.cache.update({"first": "一", "second": "二"})
            client._save_cache()
            before = path.read_bytes()
            with patch("subtitle_app.translation.save_json", side_effect=PermissionError("locked")):
                with self.assertRaises(PermissionError):
                    remove_shared_cache_entries(["first"], path)
            self.assertEqual(list(client.cache), ["first", "second"])
            self.assertEqual(client.cache, shared_cache_snapshot(path))
            self.assertEqual(path.read_bytes(), before)

    def test_clear_and_remove_shared_cache(self):
        from subtitle_app.translation import (
            remove_shared_cache_entries, shared_cache_snapshot,
        )
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cache.json"
            c = TranslationClient(path, lambda *a: None)
            c.cache["k1"] = "v1"
            remove_shared_cache_entries(shared_cache_snapshot(), path)
            self.assertEqual(c.get_cache_size(), 0, "已创建的 client 应看到清空后的缓存")
            c.cache["k2"] = "v2"
            removed = remove_shared_cache_entries(["k2", "不存在的key"])
            self.assertEqual(removed, 1)
            self.assertEqual(c.get_cache_size(), 0)
            c.cache["k3"] = "v3"
            self.assertEqual(shared_cache_snapshot(), {"k3": "v3"})


if __name__ == "__main__":
    unittest.main()
