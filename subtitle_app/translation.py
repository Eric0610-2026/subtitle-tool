#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
翻译客户端：句子级缓存 + 批量翻译 + 断点续翻 + 403 fallback
"""

import json
import hashlib
import logging
import re
import time
import unicodedata
import urllib.error
import urllib.request
import uuid
import concurrent.futures
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from itertools import islice, takewhile, zip_longest
from pathlib import Path
from threading import Event, Lock
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple, TypeVar

from .checkpoints import CheckpointJournal
from .config import cfg
from .local_service import local_model_name, translation_endpoint, trusted_service
from .srt_utils import (
    PREVIEW_BLOCK_LIMIT, SentencePairs, SubtitleBlock, split_sentences, sentence_cache_key,
    FileStamp, file_stamp, load_json, save_json, atomic_write_text, is_cjk,
)

logger = logging.getLogger(__name__)
_Result = TypeVar("_Result")

# ── 进程级共享翻译缓存 ──
# 不同文件会创建独立的 TranslationClient，若各自加载/写回同一
# cache 文件，后写会覆盖先写的增量（缓存条目丢失、重复翻译）。
# 这里把缓存提升为进程级单例 + 全局锁：所有 client 共享同一份内存 dict，
# 写盘时串行化，彻底消除互相覆盖。
class _TranslationCache(dict[str, str]):
    """把写入权限绑定到缓存实例，切换路径后旧客户端也不能覆盖异常文件。"""
    writable = True
    warning = ""


_shared_cache_lock = Lock()
_shared_cache = _TranslationCache()
_shared_cache_path: Optional[Path] = None


def _read_cache(path: Path) -> _TranslationCache:
    cache = _TranslationCache()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return cache
    except OSError:
        cache.writable = False
        cache.warning = "无法读取翻译缓存，保留原件，本次仅使用内存缓存"
        return cache
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        data = None
    if isinstance(data, dict):
        for key, text in data.items():
            if (key.strip() and isinstance(text, str) and text.strip()
                    and not re.search(r"[\ud800-\udfff]", key + text)):
                cache[key] = text
        if len(cache) == len(data):
            return cache
    # 回写或清空前必须能恢复原文件，包括无法被 JSON 解析的字节。
    backup = path.with_suffix(f".{uuid.uuid4().hex}.invalid")
    try:
        with backup.open("xb") as stream:
            stream.write(raw)
        cache.warning = f"翻译缓存格式异常，原件已备份为 {backup.name}，保留 {len(cache)} 条有效记录"
    except OSError:
        cache.writable = False
        cache.warning = "翻译缓存格式异常，备份失败，保留原件，本次仅使用内存缓存"
    return cache


def _get_shared_cache(cache_path: Path, post: Optional[Callable] = None) -> _TranslationCache:
    """返回绑定到 cache_path 的进程级共享缓存 dict（懒加载）。"""
    global _shared_cache, _shared_cache_path
    with _shared_cache_lock:
        if _shared_cache_path != cache_path:
            _shared_cache = _read_cache(cache_path)
            _shared_cache_path = cache_path
            if _shared_cache.warning:
                logger.warning("%s", _shared_cache.warning)
        cache = _shared_cache
        warning = cache.warning
        if post is not None:
            cache.warning = ""
    if warning and post is not None:
        post({"type": "log", "level": "WARNING", "message": warning})
    return cache


def shared_cache_snapshot(cache_path: Optional[Path] = None) -> Dict[str, str]:
    """当前共享缓存的快照（缓存管理对话框展示/落盘用）。"""
    cache = _get_shared_cache(cache_path) if cache_path is not None else _shared_cache
    with _shared_cache_lock:
        return dict(cache)


def remove_shared_cache_entries(keys, cache_path: Optional[Path] = None) -> int:
    """从进程级共享缓存移除指定条目（缓存管理对话框逐条删除用）。

    必须就地修改内存 dict：已创建的 client 都持有同一对象的引用，
    若整体重新赋值，它们的写入会落回旧 dict，被删条目在下次写盘时复活。
    """
    cache = _get_shared_cache(cache_path) if cache_path is not None else _shared_cache
    with _shared_cache_lock:
        removed = set(keys).intersection(cache)
        if not removed:
            return 0
        if cache_path is not None and cache.writable:
            # 写盘失败时，所有仍持有同一字典的客户端也应看到原有条目和顺序。
            save_json(cache_path, {k: v for k, v in cache.items() if k not in removed})
        for key in removed:
            del cache[key]
    return len(removed)


# ── 常量（从 config.json 读取）──

API_TIMEOUT = cfg.translation.api_timeout
API_RETRY_COUNT = cfg.translation.retry_count
API_RETRY_BASE = cfg.translation.retry_base_delay
MAX_CACHE_ENTRIES = cfg.translation.max_cache_entries
PARAGRAPH_GAP = cfg.translation.paragraph_gap_seconds
CONTEXT_WINDOW = cfg.translation.context_window
CONTEXT_PREFIX = "（上文）"
MAX_RECURSION_DEPTH = getattr(cfg.translation, "max_recursion_depth", 5)
# 熔断：连续 N 批没有任何有效译文 → 判定 API 不可用/全部拒译，中止本文件
#（防止死 API 或全部拒译时把整批拖进漫长的逐句补翻）
MAX_EMPTY_BATCHES = 3
# 补翻兜底：连续 N 句补翻仍无有效译文 → 放弃剩余补翻（API 大概率不可用）
MISSING_FIX_MAX_CONSEC_FAIL = 20
# 完整状态文件随字幕长度增长；降低重复序列化频率，同时首批和末批仍落盘。
STATE_CHECKPOINT_BATCHES = 5


def _generation_limits(texts: List[str]) -> dict:
    """按原文长度限制生成量，避免短字幕重复生成耗尽整个上下文。"""
    return {
        "max_tokens": min(2048, max(128, sum(len(t) for t in texts) * 2 + len(texts) * 32)),
        "repeat_penalty": 1.1,
    }


def _response_content(resp: dict) -> str:
    choices = resp.get("choices") or []
    if not choices:
        return ""
    choice = choices[0]
    if choice.get("finish_reason") == "length":
        raise RuntimeError("翻译输出达到长度上限，拆小批次重试")
    content = choice.get("message", {}).get("content", "")
    if re.search(r"([^\s])\1{23,}", content):
        raise RuntimeError("翻译输出出现异常重复，拆小批次重试")
    return content

LANG_NAMES = {k: v for k, v in cfg.translation_lang_names.__dict__.items()}

def parse_name_glossary(text: str) -> Dict[str, str]:
    """解析设置界面的每行「原名=译名」，拒绝含糊或重复的规则。"""
    names: Dict[str, str] = {}
    for line_no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        source, separator, target = line.partition("=")
        source, target = source.strip(), target.strip()
        if not separator or not source or not target:
            raise ValueError(f"人名译法第 {line_no} 行应为：原名=译名")
        if source in names:
            raise ValueError(f"人名译法第 {line_no} 行重复：{source}")
        names[source] = target
    return names


def normalize_name_glossaries(value) -> Dict[str, Dict[str, str]]:
    """配置会把 JSON 对象转为 SimpleNamespace；任务只保留普通字典快照。"""
    outer = vars(value) if hasattr(value, "__dict__") else value
    if not isinstance(outer, dict):
        return {}
    result: Dict[str, Dict[str, str]] = {}
    for lang, names in outer.items():
        inner = vars(names) if hasattr(names, "__dict__") else names
        if isinstance(inner, dict):
            result[str(lang)] = {
                str(source): str(target) for source, target in inner.items()
                if str(source).strip() and str(target).strip()
            }
    return result


@lru_cache(maxsize=1024)
def _name_pattern(name: str) -> str:
    """ASCII 英文姓名要求单词边界；日文姓名允许后接助词。"""
    escaped = re.escape(name)
    if re.fullmatch(r"[\u3040-\u309f]+", name):
        prefix = (r"(?<![A-Za-z0-9\u3040-\u30ff\u3400-\u9fff])"
                  if len(name) <= 2 else r"(?<![\u3040-\u309f])")
        return prefix + escaped
    if re.fullmatch(r"[\u30a0-\u30ff]+", name):
        return r"(?<![\u30a0-\u30ff])" + escaped + r"(?![\u30a0-\u30ff])"
    if name.isascii() and any(c.isalpha() for c in name):
        return r"(?<![A-Za-z0-9_])" + escaped + r"(?![A-Za-z0-9_])"
    return escaped


@lru_cache(maxsize=64)
def _name_regex(names: tuple[str, ...]) -> Optional[re.Pattern]:
    """按名称顺序缓存组合表达式，保留同长度名称的匹配优先级。"""
    ordered = sorted(filter(None, names), key=len, reverse=True)
    if not ordered:
        return None
    return re.compile("|".join(f"(?:{_name_pattern(name)})" for name in ordered))


def _name_spans(text: str, names: Iterable[str]) -> List[re.Match]:
    pattern = _name_regex(tuple(names))
    return list(pattern.finditer(text)) if pattern else []


@lru_cache(maxsize=8)
def _validation_patterns(entries: tuple[tuple[str, str], ...]) -> tuple[re.Pattern, ...]:
    # 校验仍按原顺序逐个移除姓名，避免改变重叠姓名的判定。
    names = dict(entries)
    ordered = sorted(set(names) | set(names.values()), key=len, reverse=True)
    return tuple(re.compile(_name_pattern(name)) for name in ordered)


def _active_names(texts: Iterable[str], names: Dict[str, str]) -> Dict[str, str]:
    pattern = _name_regex(tuple(names))
    if not pattern:
        return {}
    found = {match.group() for text in texts for match in pattern.finditer(text)}
    return {name: target for name, target in names.items() if name in found}


def _same_text(source: str, translated: str) -> bool:
    """忽略标点、大小写和空白，识别模型复述的原文。"""
    def content(text):
        for char in text:
            if not char.isspace() and not unicodedata.category(char).startswith("P"):
                yield from char.casefold()

    return source == translated or all(a == b for a, b in zip_longest(content(source), content(translated)))


def _enforce_name_translations(source: str, translated: str,
                               names: Dict[str, str]) -> str:
    """保护正确译名，按最长匹配一次替换，避免串名和级联替换。"""
    matched = _active_names([source], names)
    # 仅替换复述原文中的人名，会使未翻译的整句被误判为成功。
    if not matched or _same_text(source, translated):
        return translated
    # 已配置译名始终原样保护，不能把译名内部的短原名再次翻译。
    replacements = {target: target for target in names.values()}
    replacements.update(matched)
    # 若已有本句的正确姓名，不猜测额外姓名的身份，避免误改补充语境。
    present = _name_spans(translated, list(matched) + list(matched.values()))
    if len(matched) == 1 and not present:
        selected = next(iter(matched.values()))
        for name, target in names.items():
            if name not in matched:
                replacements.setdefault(name, selected)
                replacements[target] = selected
    # 正确译名优先于与它同形的原名；不支持从文本推断这种歧义。
    for target in matched.values():
        replacements[target] = target
    spans = _name_spans(translated, replacements)
    pieces = []
    previous = 0
    for match in spans:
        pieces.extend((translated[previous:match.start()], replacements[match.group()]))
        previous = match.end()
    pieces.append(translated[previous:])
    return "".join(pieces)


def make_prompt(target_lang: str, names: Optional[Dict[str, str]] = None,
                *, plain_text: bool = False) -> str:
    lang_name = LANG_NAMES.get(target_lang, "简体中文")
    name_rule = ("指定人名必须按下方译法；未指定的专有名词保留原文"
                 if names else "专有名词保留原文")
    input_rule = "以下文本" if plain_text else "以下数组中的字幕文本逐条"
    output_rule = ("5. 只返回译文，不要其他内容" if plain_text else
                   '5. 返回格式严格为 JSON 数组，保持顺序，每个元素为对应译文\n示例：["你好", "世界"]')
    prompt = (
        f"你是严谨的字幕翻译器。将{input_rule}翻译为{lang_name}。"
        "要求：\n"
        "1. 保留原文语义和语气\n"
        f"2. 译文符合{lang_name}表达习惯，自然流畅\n"
        "3. 注意上下文连贯\n"
        f"4. {name_rule}\n"
        f"{output_rule}"
    )
    if names:
        prompt += "\n指定人名译法（同名必须使用相同译法）：\n"
        prompt += "\n".join(f"{source} → {target}" for source, target in names.items())
    return prompt

# ── 自定义异常 ──


class ApiUnavailableError(RuntimeError):
    """本机翻译服务不可达/请求超时等「服务暂时不可用」错误。

    与普通失败的区别：拆小批重试无济于事（问题不在批次大小），
    _translate_batch 收到后直接抛出，不进入递归拆分，让上层快速失败。
    """
    pass


@contextmanager
def _executor_scope(max_workers: int):
    """ThreadPoolExecutor 上下文：异常/停止时立即释放，不等待在途批次。

    默认 `with ThreadPoolExecutor` 的 __exit__ 会 shutdown(wait=True)，
    等待所有已提交任务跑完——正在执行的批次阻塞在 API 请求
    （最多 api_timeout=600s）无法中断，用户停止/熔断后 UI 会被拖住。
    这里改为：正常完成才等待（此时已无在途任务，立即返回）；
    异常路径 shutdown(wait=False, cancel_futures=True) 立即返回。
    在途请求无法中断，会在后台自然结束（工作线程非 daemon，但通常
    本地模型单请求秒级完成；极端超时场景下最多拖到 api_timeout）。
    """
    ex = ThreadPoolExecutor(max_workers=max_workers)
    try:
        yield ex
    except BaseException:
        ex.shutdown(wait=False, cancel_futures=True)
        raise
    else:
        ex.shutdown(wait=True)


class TranslationStopped(RuntimeError):
    """用户主动停止：翻译循环检测到 stop_check 后抛出，调用方静默处理（不算失败）。"""
    pass


class IncompleteTranslation(RuntimeError):
    """保留部分译文，让输出层暂停发布并保留续翻状态。"""

    def __init__(self, texts: List[str], missing_count: int):
        super().__init__(f"仍有 {missing_count} 句无有效译文，已保留断点，请重试")
        self.texts = texts
        self.missing_count = missing_count


def _valid_translation(source: str, translated: Optional[str], target_lang: str,
                       names: Optional[Dict[str, str]] = None) -> bool:
    if not isinstance(translated, str) or not translated.strip():
        return False

    if _same_text(source, translated):
        return False
    if names:
        # 模型可能另译姓名或改用代词。原文和译文都按最长姓名匹配，
        # 避免「安莉」同时满足「安」和「安莉」两个译名。
        required = {names[m.group()] for m in _name_spans(source, names)}
        if required and not required.issubset(m.group() for m in _name_spans(translated, names.values())):
            return False
    if not target_lang.startswith("zh"):
        return True
    if re.search(r"(?:无法|不能|不便)(?:为你|为您)?(?:翻译|提供翻译)|"
                 r"I (?:cannot|can't|am unable to) (?:translate|assist|help)",
                 translated, re.IGNORECASE):
        return False
    # 指定姓名允许保留假名。其他片假名专名与中文共存时交给人工检查。
    remainder = translated
    if names:
        for pattern in _validation_patterns(tuple(names.items())):
            remainder = pattern.sub("", remainder)
    if re.search(r"[\u3041-\u3096]{2,}", remainder):
        return False
    if re.search(r"[\u3040-\u30ff]", remainder) and not re.search(r"[\u3400-\u9fff]", remainder):
        return False
    return True


def _extract_error(resp: dict) -> str:
    """从本地翻译服务响应中提取错误消息

    本地 llama-server 遵循标准 OpenAI 错误格式：{"error": {"message": "..."}}。
    不做多厂商兼容——本项目不存在外部 API。
    """
    err = resp.get("error")
    if isinstance(err, dict):
        msg = err.get("message", "") or err.get("msg", "") or str(err)
        return msg or ""
    if isinstance(err, str):
        return err
    return ""


# ── TranslationClient ──


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def checkpoint_source_language(source_srt: Path) -> Optional[str]:
    """仅在对应原稿未被换掉时复用断点记录的源语言。"""
    state = load_json(source_srt.with_suffix(".translate_state.json"))
    if (not isinstance(state, dict) or not isinstance(state.get("originals", {}), dict)
            or not isinstance(state.get("done", {}), dict)):
        return None
    lang = state.get("source_lang")
    if not isinstance(lang, str) or not re.fullmatch(r"[A-Za-z]{2,3}", lang):
        return None
    if "source_stamp" in state:
        try:
            if state["source_stamp"] != list(file_stamp(source_srt)):
                return None
        except OSError:
            return None
    return lang.lower()


@dataclass
class _TranslationPlan:
    """单个文件的句子位置、恢复结果和待翻译句子。重复原文只提交一次。"""
    blocks: List[SubtitleBlock]
    flat: List[Tuple[int, int, str]]
    paragraphs: List[int]
    originals: Dict[str, str]
    translated: Dict[int, str]
    pending: Dict[str, List[int]]
    is_bilingual: bool
    state_path: Optional[Path]
    source_lang: str = "auto"
    source_stamp: Optional[FileStamp] = None
    journal: Optional[CheckpointJournal] = None
    dirty: set[int] = field(default_factory=set)


class TranslationClient:
    """翻译客户端：句子级缓存 + 批量翻译 + 断点续翻

    端点固定为本机 llama-server（local_service.translation_endpoint），
    构造函数不接受任何地址参数，因此无需 API 密钥与鉴权头，
    也就不存在把请求发往外部服务器的代码路径。
    """

    def __init__(self, cache_path: Path, post_ui: Callable,
                 batch_size: int = None, target_lang: str = "zh",
                 send_all: bool = False,
                 name_translations: Optional[Dict[str, str]] = None,
                 prepare_service: Optional[Callable[[], None]] = None):
        if batch_size is None:
            batch_size = cfg.translation.batch_size
        # 钳位：0/负数会导致分批 `range(0, len, 0)` 抛 ValueError、`// 0` 抛 ZeroDivisionError
        try:
            self.batch_size = max(1, int(batch_size))
        except (TypeError, ValueError):
            self.batch_size = max(1, int(cfg.translation.batch_size or 20))
        self.send_all = send_all
        self.endpoint = translation_endpoint()   # 固定本机 llama-server，无外部地址
        self.model = local_model_name()
        self.target_lang = target_lang
        self.name_translations = dict(name_translations or {})
        self._prepare_service = prepare_service
        fingerprint = hashlib.sha256(json.dumps(
            self.name_translations, ensure_ascii=False, sort_keys=True
        ).encode("utf-8")).hexdigest() if self.name_translations else ""
        fingerprint = f"v2:{fingerprint}" if fingerprint else ""
        self._glossary_fingerprint = fingerprint
        self._cache_model = f"{self.model}:names:{fingerprint}" if fingerprint else self.model
        # 冻结人名表后预编译原文匹配与译文校验所需的表达式。
        if self.name_translations:
            _name_regex(tuple(self.name_translations))
            _validation_patterns(tuple(self.name_translations.items()))
        # 进程级共享缓存：并发流水线中所有 client 共享同一内存 dict，
        # 配合全局锁保证写盘串行，避免后写覆盖先写导致缓存丢失
        self.cache = _get_shared_cache(cache_path, post_ui)
        self.cache_path = cache_path
        self.post_ui = post_ui
        self._cache_lock = _shared_cache_lock
        self._stop_check: Optional[Callable[[], bool]] = None

    def translate_blocks(self, blocks: List[SubtitleBlock], source_lang: str,
                         is_bilingual: bool, state_path: Optional[Path] = None,
                         translation_concurrency: int = 1,
                         stop_check: Optional[Callable[[], bool]] = None, *,
                         fallback_indexes: Optional[set[int]] = None,
                         sentence_pairs: Optional[SentencePairs] = None,
                         on_preview: Optional[Callable[[List[str]], None]] = None) -> List[str]:
        self._stop_check = stop_check
        if source_lang.startswith("zh") and self.target_lang.startswith("zh"):
            return [block.text for block in blocks]
        plan = self._prepare_translation(blocks, is_bilingual, state_path, source_lang)
        flat, sent_trans = plan.flat, plan.translated
        if not flat:
            return [block.text for block in blocks]

        preview_blocks = blocks[:PREVIEW_BLOCK_LIMIT] if on_preview else []
        preview_sentences = list(takewhile(lambda entry: entry[1] < len(preview_blocks), flat))
        last_preview = [""] * len(preview_blocks)

        def publish_preview(first_id: int = 0) -> None:
            nonlocal last_preview
            # 句子按原文顺序去重，最早一句已越过预览区时整批都不影响预览。
            if on_preview is None or first_id >= len(preview_sentences):
                return
            with self._cache_lock:
                translations = {gsid: sent_trans.get(gsid, "") for gsid, _, _ in preview_sentences}
            pending = {index for gsid, index, _ in preview_sentences if not translations[gsid]}
            texts = _reassemble_blocks(preview_blocks, preview_sentences, translations)
            texts = ["" if index in pending or text == block.text else text
                     for index, (block, text) in enumerate(zip(preview_blocks, texts))]
            if texts != last_preview:
                last_preview = texts
                on_preview(texts)

        publish_preview()
        if not plan.pending:
            # 断点、人名表或缓存已提供全部译文。
            result_texts = _reassemble_blocks(blocks, flat, sent_trans, sentence_pairs)
            self.post_ui({
                "type": "progress", "percent": 100,
                "stage": "翻译", "detail": f"翻译完成（复用已有译文，共 {len(blocks)} 条）",
                "total": len(blocks), "cache": len(self.cache),
            })
            return result_texts

        try:
            if stop_check and stop_check():
                raise TranslationStopped()
            if self._prepare_service:
                self._prepare_service()
            self._translate_batches(plan, translation_concurrency, publish_preview)
            if stop_check and stop_check():
                raise TranslationStopped()
        except Exception:
            # 停止、服务中断、空批熔断都保留已完成的译文。
            self._save_state(plan)
            self._save_cache()
            raise

        missing_indexes = [block_index for gsid, block_index, _ in flat if not sent_trans.get(gsid, "").strip()]
        missing_count = len(missing_indexes)
        if missing_count == len(flat):
            self._save_cache()
            raise IncompleteTranslation(_reassemble_blocks(blocks, flat, sent_trans), missing_count)
        if missing_count:
            if fallback_indexes is not None:
                fallback_indexes.update(missing_indexes)
            self.post_ui({
                "type": "log",
                "message": f"补翻后仍有 {missing_count}/{len(flat)} 句无有效译文，"
                           "这些句子保留原文，继续输出字幕与视频内嵌",
                "level": "WARNING",
            })

        # 补翻结束后告知 UI 完成，缺失句由组装逻辑保留原文。
        self.post_ui({
            "type": "progress", "percent": 100,
            "stage": "翻译", "detail": (
                f"翻译处理完成（共 {len(blocks)} 条，{missing_count} 句保留原文）"
                if missing_count else f"翻译完成（共 {len(blocks)} 条）"),
            "total": len(blocks), "cache": len(self.cache),
        })

        # 拼回块（允许部分句成功时仍输出已有译文，不再整块丢弃）
        result_texts = _reassemble_blocks(blocks, flat, sent_trans, sentence_pairs)

        self._save_cache()
        return result_texts

    def _prepare_translation(self, blocks: List[SubtitleBlock], is_bilingual: bool,
                             state_path: Optional[Path], source_lang: str = "auto") -> _TranslationPlan:
        """按时间划分段落，优先复用有效断点、指定姓名和句子缓存。"""
        source_stamp = None
        if state_path and state_path.name.endswith(".translate_state.json"):
            source = state_path.with_name(state_path.name.removesuffix(".translate_state.json") + ".srt")
            try:
                source_stamp = file_stamp(source)
            except OSError:
                # 纯内存调用不一定有源文件，仍可按原文逐句恢复。
                pass
        flat: List[Tuple[int, int, str]] = []
        gsid_to_para: List[int] = []
        para = 0
        for bidx, block in enumerate(blocks):
            if bidx and block.start - blocks[bidx - 1].end > PARAGRAPH_GAP:
                para += 1
            for sent in split_sentences(block.text):
                flat.append((len(flat), bidx, sent))
                gsid_to_para.append(para)

        # 缓存命中 + 断点恢复（空串不算已完成，避免永久漏翻）
        sent_trans: Dict[int, str] = {}
        # 构建原文映射（用于断点恢复时的内容校验）
        sent_originals: Dict[str, str] = {str(gsid): sent for gsid, _, sent in flat}
        if state_path and state_path.exists():
            state = load_json(state_path, False)
            if (not isinstance(state, dict) or not isinstance(state.get("done", {}), dict)
                    or not isinstance(state.get("originals", {}), dict)):
                saved = state_path.with_suffix(f".{uuid.uuid4().hex}.invalid")
                state_path.rename(saved)
                self.post_ui({"type": "log", "level": "WARNING",
                              "message": f"断点格式异常，已保留为 {saved.name}，重新翻译"})
                state = {}
            saved_originals = state.get("originals", {})
            done = {}
            if (state.get("model") == self.model
                    and state.get("target_lang") == self.target_lang
                    and state.get("name_glossary", "") == self._glossary_fingerprint):
                done = state.get("done", {})
                for record in CheckpointJournal(state_path).records():
                    entries = record.get("done")
                    if not isinstance(entries, dict) or not all(
                            key in saved_originals and isinstance(value, str) and value.strip()
                            for key, value in entries.items()):
                        logger.warning("翻译增量内容无效，仅恢复此前有效记录：%s", state_path.name)
                        break
                    done.update(entries)
            for gsid, _, _ in flat:
                gsid_str = str(gsid)
                zh_done = done.get(gsid_str, "")
                if (
                    isinstance(zh_done, str)
                    and saved_originals.get(gsid_str) == sent_originals[gsid_str]
                    and _valid_translation(sent_originals[gsid_str], zh_done,
                                           self.target_lang, self.name_translations)
                ):
                    sent_trans[gsid] = zh_done.strip()

            if sent_trans:
                self.post_ui({"type": "log", "level": "INFO",
                              "message": f"断点续翻：已恢复 {len(sent_trans)}/{len(flat)} 句"})

        # 在一次规划中复用最近的整句命中，不跨文件保留原文或跳过断点校验。
        @lru_cache(maxsize=512)
        def lookup(sent: str) -> Optional[tuple[str, str]]:
            key = sentence_cache_key(sent, self._cache_model, is_bilingual, self.target_lang)
            cached = self.cache.get(key)
            if cached is not None and _valid_translation(
                    sent, cached, self.target_lang, self.name_translations):
                return key, cached.strip()
            if key in self.cache:
                with self._cache_lock:
                    if self.cache.get(key) == cached:
                        self.cache.pop(key, None)
            return None

        pending: Dict[str, List[int]] = {}
        for gsid, _, sent in flat:
            # 仅整句恰好为人名时直接使用指定译法；短日文名字不能做裸子串替换，
            # 否则可能把普通词中的相同假名误替换。句内人名由提示词指导模型。
            exact_name = self.name_translations.get(sent.strip())
            if exact_name:
                sent_trans[gsid] = exact_name
                continue
            if gsid in sent_trans:
                continue
            hit = lookup(sent)
            if hit:
                key, sent_trans[gsid] = hit
                with self._cache_lock:
                    if key in self.cache:
                        # 触碰一次（重新插入移到末尾=最近使用端），淘汰时才按 LRU 而非插入序
                        self.cache[key] = self.cache.pop(key)
            else:
                sent_trans[gsid] = ""
                pending.setdefault(sent, []).append(gsid)

        return _TranslationPlan(blocks, flat, gsid_to_para, sent_originals, sent_trans,
                                pending, is_bilingual, state_path, source_lang, source_stamp)

    def _save_state(self, plan: _TranslationPlan, *, final: bool = True) -> None:
        """首批、收尾写完整 JSON，中间只追加上次快照后写入的有效译文。"""
        path = plan.state_path
        if not path:
            return
        if not final and plan.journal:
            # 工作线程可能乱序完成或一次回填多个重复句，不能用批号推断增量。
            with self._cache_lock:
                delta = {str(i): plan.translated[i] for i in plan.dirty}
                plan.dirty.clear()
            if not delta:
                return
            try:
                plan.journal.append({"done": delta})
                return
            except OSError as error:
                logger.warning("翻译增量写入失败，改存完整断点：%s", error)

        with self._cache_lock:
            done = _nonempty_done(plan.translated)
            plan.dirty.clear()
        state = {
            "model": self.model,
            "source_lang": plan.source_lang,
            "source_stamp": plan.source_stamp,
            "target_lang": self.target_lang,
            "name_glossary": self._glossary_fingerprint,
            "done": done,
            "originals": plan.originals,
            "updated_at": datetime.now().isoformat(),
        }
        # 不采用原地复制回退。若替换失败，旧快照和配套日志仍然可用。
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps(state, ensure_ascii=False, separators=(",", ":")))
        journal = CheckpointJournal(path)
        plan.journal = None
        if final:
            journal.clear()
        else:
            try:
                journal.start()
                plan.journal = journal
            except OSError as error:
                logger.warning("无法初始化翻译增量日志，已保存完整断点：%s", error)

    def _batch_context(self, plan: _TranslationPlan, first_id: int) -> str:
        """只取首句之前同段的已译句，缓存、断点和重复句也按原文位置取值。"""
        lines = []
        with self._cache_lock:
            for pos in range(first_id - 1, -1, -1):
                if len(lines) >= CONTEXT_WINDOW or plan.paragraphs[pos] != plan.paragraphs[first_id]:
                    break
                if text := plan.translated.get(pos):
                    lines.append(f"{CONTEXT_PREFIX}{text}\n")
        return "".join(reversed(lines))

    def _translate_batches(self, plan: _TranslationPlan, concurrency: int,
                           publish_preview: Callable[[int], None]) -> None:
        texts = iter(plan.pending)
        size = len(plan.pending) if self.send_all else self.batch_size
        total = (len(plan.pending) + size - 1) // size
        gates: Dict[int, concurrent.futures.Future] = {}
        inflight = deque()
        unavailable = Event()
        cancelled = Event()
        stop_check = self._stop_check

        def run_batch(batch, dependencies, first_id):
            if stop_check and stop_check():
                raise TranslationStopped()
            # 只等待本段前一批。其他段可以并行，已回填的重复句仍按位置读取。
            for previous in dependencies:
                previous.result()
            if cancelled.is_set():
                raise TranslationStopped()
            if unavailable.is_set():
                raise ApiUnavailableError("本地翻译服务不可用")
            try:
                translations = self._translate_batch(batch, self._batch_context(plan, first_id), 0)
            except ApiUnavailableError:
                unavailable.set()
                raise
            applied = _apply_batch_translations(
                batch, translations, plan.pending, plan.translated, self.cache,
                self._cache_lock, self._cache_model, plan.is_bilingual,
                self.target_lang, self.name_translations, dirty=plan.dirty if plan.state_path else None,
                cancelled=cancelled)
            return sum(1 for _, text in applied if text)

        self.post_ui({"type": "log", "level": "INFO",
                      "message": f"开始提交翻译批次：共 {total} 批（{len(plan.pending)} 句）"})
        with _executor_scope(concurrency) as executor:
            try:
                # 只提交当前并发窗口。按原文顺序收取结果，先处理停止、熔断和断点再补位。
                consecutive_empty = 0
                for number in range(1, total + 1):
                    while len(inflight) < min(concurrency, total - number + 1):
                        if stop_check and stop_check():
                            raise TranslationStopped()
                        batch = list(islice(texts, size))
                        first_id = plan.pending[batch[0]][0]
                        paragraphs = ({plan.paragraphs[i] for text in batch for i in plan.pending[text]}
                                      if concurrency > 1 else ())
                        dependencies = {gates[p] for p in paragraphs if p in gates}
                        future = executor.submit(run_batch, batch, dependencies, first_id)
                        for p in paragraphs:
                            gates[p] = future
                        inflight.append((future, first_id, paragraphs))

                    future, first_id, paragraphs = inflight[0]
                    count = self._wait_for_batch(future, number, total, len(plan.blocks))
                    inflight.popleft()
                    for p in paragraphs:
                        if gates[p] is future:
                            del gates[p]
                    consecutive_empty = 0 if count else consecutive_empty + 1
                    if consecutive_empty >= MAX_EMPTY_BATCHES:
                        self.post_ui({
                            "type": "log", "level": "ERROR",
                            "message": f"连续 {MAX_EMPTY_BATCHES} 批无任何有效译文，"
                                       "判定本地翻译服务不可用，中止本文件（已完成的批次已保存）",
                        })
                        missing = sum(not text for text in plan.translated.values())
                        raise IncompleteTranslation(
                            _reassemble_blocks(plan.blocks, plan.flat, plan.translated), missing)
                    if count:
                        publish_preview(first_id)
                    if number in (1, total) or number % STATE_CHECKPOINT_BATCHES == 0:
                        self._save_state(plan, final=number == total)
                    self.post_ui({
                        "type": "progress", "percent": number / total * 95,
                        "stage": "翻译", "detail": f"批次 {number}/{total} 完成",
                        "total": len(plan.blocks), "cache": len(self.cache),
                    })
                # 批次已全部收齐。补翻沿用同一线程池，逐句等待，停止时无需等推理结束。
                self._repair_missing(plan, publish_preview, executor)
            except Exception:
                cancelled.set()
                # 下一轮队列会重置全局停止信号，本文件尚未结束的请求仍须停止重试。
                self._stop_check = cancelled.is_set
                for future, _, _ in inflight:
                    future.cancel()
                raise

    def _wait_for_batch(self, future: concurrent.futures.Future[_Result], number: int,
                        total: int, block_count: int, *, repair: bool = False) -> _Result:
        # 停止检查与进度心跳分开，避免慢请求使停止按钮等待 15 秒。
        timeout = 0.25 if self._stop_check else 15
        next_report = time.monotonic() + 15
        while True:
            if self._stop_check and self._stop_check():
                raise TranslationStopped()
            try:
                return future.result(timeout=timeout)
            except concurrent.futures.TimeoutError:
                if future.done():
                    # 超时也可能是任务本身的异常，已完成的任务不能无限轮询。
                    return future.result()
                now = time.monotonic()
                if now < next_report:
                    continue
                next_report = now + 15
                fraction = (number - 1) / total
                self.post_ui({
                    "type": "progress", "percent": 95 + 4 * fraction if repair else fraction * 95,
                    "stage": "翻译",
                    "detail": (f"正在补翻第 {number}/{total} 句（本地模型推理中）" if repair else
                               f"批次 {number}/{total} 仍在翻译中（本地模型推理中，已完成 {number - 1}/{total} 批）"),
                    "total": block_count, "cache": len(self.cache),
                })

    def _repair_missing(self, plan: _TranslationPlan, publish_preview: Callable[[int], None],
                        executor: ThreadPoolExecutor) -> None:
        flat, sent_trans = plan.flat, plan.translated
        is_bilingual = plan.is_bilingual
        stop_check = self._stop_check
        missing = [(gsid, sent) for gsid, bidx, sent in flat
                   if not str(sent_trans.get(gsid, "")).strip()]
        if not missing:
            return

        self.post_ui({
            "type": "log",
            "message": f"检测到 {len(missing)} 句未译成功，开始单条补翻…",
            "level": "WARNING",
        })
        # 按原文去重后逐条补
        miss_map: Dict[str, List[int]] = {}
        for gsid, sent in missing:
            miss_map.setdefault(sent, []).append(gsid)

        def request(number: int, fn: Callable, *args) -> List[Dict]:
            if stop_check and stop_check():
                raise TranslationStopped()
            result = self._wait_for_batch(executor.submit(fn, *args), number, len(miss_map),
                                          len(plan.blocks), repair=True)
            # 请求返回与点击停止可能同时发生，提交给缓存和断点前再核对。
            if stop_check is not None and stop_check():
                raise TranslationStopped()
            return result

        consec_fail = 0
        for i, (orig, gsids) in enumerate(miss_map.items(), 1):
            got_translation = False
            try:
                items = request(i, self._translate_batch, [orig], "", 0)
                zh = ""
                if items:
                    it = items[0]
                    if not it.get("zh") and it.get("en"):
                        it["zh"] = it["en"]
                    zh = _enforce_name_translations(
                        orig, str(it.get("zh") or "").strip(), self.name_translations)
                if not _valid_translation(orig, zh, self.target_lang, self.name_translations):
                    # 纯文本请求也在返回前纠正姓名。
                    plain = request(i, self._call_api_single_plain, orig)
                    if plain:
                        zh = str(plain[0].get("zh") or "").strip()
                if _valid_translation(orig, zh, self.target_lang, self.name_translations):
                    key = sentence_cache_key(orig, self._cache_model, is_bilingual, self.target_lang)
                    with self._cache_lock:
                        self.cache[key] = zh
                    for gsid in gsids:
                        sent_trans[gsid] = zh
                    got_translation = True
                else:
                    logger.warning("单条补翻仍无有效译文，句子编号 %d", gsids[0])
            except (TranslationStopped, ApiUnavailableError):
                raise
            except Exception as e:
                logger.warning("单条补翻失败，句子编号 %d，%s", gsids[0], type(e).__name__)
            if got_translation:
                publish_preview(gsids[0])
            # 熔断统计：异常/无译文/译文=原文（拒译）都算无进展，
            # 连续过多说明 API 不可用，放弃剩余补翻避免拖死整个文件
            consec_fail = 0 if got_translation else consec_fail + 1
            if consec_fail >= MISSING_FIX_MAX_CONSEC_FAIL:
                self.post_ui({
                    "type": "log",
                    "message": f"连续 {consec_fail} 句补翻无有效译文，放弃剩余补翻"
                               f"（{len(miss_map) - i} 句未补，无译文处将保留原文）",
                    "level": "WARNING",
                })
                break
            if i % 10 == 0 or i == len(miss_map):
                self.post_ui({
                    "type": "progress",
                    "percent": 95 + 4 * (i / max(len(miss_map), 1)),
                    "stage": "翻译",
                    "detail": f"补翻进度 {i}/{len(miss_map)}",
                    "total": len(plan.blocks), "cache": len(self.cache),
                })
        self._save_state(plan)

    def _translate_batch(self, texts: List[str], context: str = "", depth: int = 0) -> List[Dict]:
        """批量翻译，带递归深度限制防止栈溢出"""
        if self._stop_check is not None and self._stop_check():
            raise TranslationStopped()
        active_names = _active_names(texts, self.name_translations)
        instruction = make_prompt(self.target_lang, active_names)
        if context:
            instruction += "\n以下是已翻译的上文，仅用于理解语境。只翻译用户消息中的数组，不要复述上文。\n" + context.rstrip()
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": instruction},
                {"role": "user", "content": json.dumps(texts, ensure_ascii=False)},
            ],
            "temperature": cfg.translation.temperature,
            "stream": False,
            **_generation_limits(texts),
        }
        headers = {"Content-Type": "application/json"}
        try:
            resp_data = self._call_api(payload, headers)
        except (TranslationStopped, ApiUnavailableError):
            # 网络不可达/超时：拆小批不解决问题（_call_api 内部已重试 3 次），
            # 直接失败交给上层熔断/停止，避免 2^depth 个子请求各重试一轮
            raise
        except Exception as e:
            # 修正缩进：正确处理递归拆分，增加深度限制
            if len(texts) > 1 and depth < MAX_RECURSION_DEPTH:
                logger.warning("批量翻译失败（深度 %d），拆分为小批次重试: %s", depth, type(e).__name__)
                return self._translate_split(texts, depth)
            elif depth >= MAX_RECURSION_DEPTH:
                logger.error("翻译递归深度超过限制 %d，返回原文", MAX_RECURSION_DEPTH)
                return [{"id": i + 1, "zh": t} for i, t in enumerate(texts)]
            else:
                # 单句失败，尝试纯文本模式
                logger.warning("单句翻译失败，尝试纯文本模式: %s", type(e).__name__)
                return self._call_api_single_plain(texts[0])

        # 响应解析（独立 try，确保解析失败也触发递归拆分）
        try:
            translations = self._parse_translation_response(resp_data)
            ids = [item.get("id") for item in translations if isinstance(item, dict)]
            numeric_ids = [int(sid) for sid in ids]
            if (len(translations) != len(texts) or len(ids) != len(texts)
                    or any(str(sid) != str(number) for sid, number in zip(ids, numeric_ids))
                    or set(numeric_ids) != set(range(1, len(texts) + 1))):
                raise RuntimeError("翻译响应条数或 ID 不匹配")
            if context and any(str(item["zh"]).lstrip().startswith(CONTEXT_PREFIX) for item in translations):
                raise RuntimeError("翻译响应复述了上文")
            return translations
        except Exception as e:
            if context:
                logger.warning("带上文的翻译响应无效，移除上文后重试本批: %s", type(e).__name__)
                return self._translate_batch(texts, depth=depth)
            if len(texts) > 1 and depth < MAX_RECURSION_DEPTH:
                logger.warning("翻译响应解析失败（深度 %d），拆分为小批次重试: %s", depth, type(e).__name__)
                return self._translate_split(texts, depth)
            elif depth >= MAX_RECURSION_DEPTH:
                logger.error("翻译响应解析失败，超过递归深度限制 %d，返回原文", MAX_RECURSION_DEPTH)
                return [{"id": i + 1, "zh": t} for i, t in enumerate(texts)]
            else:
                logger.warning("单句翻译响应解析失败，尝试纯文本模式: %s", type(e).__name__)
                return self._call_api_single_plain(texts[0])

    def _translate_split(self, texts: List[str], depth: int) -> List[Dict]:
        """拆半重试时只发送各自的待译句，并修正第二个子批的编号。"""
        mid = len(texts) // 2
        left = self._translate_batch(texts[:mid], depth=depth + 1)
        right = self._translate_batch(texts[mid:], depth=depth + 1)
        # 两个子批的 id 都从 1 开始；不重排会导致按 id 回填时后批覆盖前批、译文串位。
        # 偏移必须用 mid（右半批在原批次中的真实起点）而非 len(left)：
        # 左半批 API 少返回条目时（截断丢项），len(left) < mid 会让右半批译文整体前移错位
        offset = mid
        renumbered = []
        for item in right:
            if isinstance(item, dict) and item.get("id") is not None:
                try:
                    item = {**item, "id": int(item["id"]) + offset}
                except (TypeError, ValueError):
                    pass
            renumbered.append(item)
        return left + renumbered

    def _call_api(self, payload: dict, headers: dict) -> dict:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.endpoint, data=data, headers=headers, method="POST")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        last_err: Optional[Exception] = None
        for attempt in range(1, API_RETRY_COUNT + 1):
            if self._stop_check is not None and self._stop_check():
                raise TranslationStopped()
            if self.endpoint != translation_endpoint() or not trusted_service():
                raise ApiUnavailableError("无法核实本机 Hy-MT3 服务身份，已停止发送字幕")
            try:
                with opener.open(req, timeout=API_TIMEOUT) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                e.close()
                # 请求格式或体积错误时原样重发无益，直接由上层拆批或尝试纯文本。
                if e.code in (400, 413, 422):
                    raise RuntimeError(f"HTTP {e.code}") from e
                if e.code == 403:
                    last_err = RuntimeError(f"HTTP {e.code}")
                else:
                    last_err = ApiUnavailableError(f"本地翻译服务不可用：HTTP {e.code}")
                logger.warning("本地服务 HTTP 错误 (尝试 %d/%d): %s", attempt, API_RETRY_COUNT, e.code)
            except urllib.error.URLError as e:
                last_err = ApiUnavailableError(f"本地服务连接失败: {type(e.reason).__name__}")
                logger.warning("本地服务连接失败 (尝试 %d/%d): %s", attempt, API_RETRY_COUNT, type(e.reason).__name__)
            except TimeoutError:
                last_err = ApiUnavailableError("本地服务请求超时")
                logger.warning("本地服务超时 (尝试 %d/%d)", attempt, API_RETRY_COUNT)
            except Exception as e:
                last_err = ApiUnavailableError(f"本地服务请求失败: {type(e).__name__}")
                logger.warning("API 请求异常 (尝试 %d/%d): %s", attempt, API_RETRY_COUNT, type(e).__name__)
            if attempt < API_RETRY_COUNT:
                delay = API_RETRY_BASE * (2 ** (attempt - 1))
                logger.info("等待 %.1f 秒后重试...", delay)
                time.sleep(delay)
        if last_err is None:
            last_err = ApiUnavailableError("API 请求失败（无具体错误）")
        raise last_err

    def _call_api_single_plain(self, text: str) -> List[Dict]:
        active_names = _active_names([text], self.name_translations)
        instruction = make_prompt(self.target_lang, active_names, plain_text=True)
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": instruction},
                {"role": "user", "content": text},
            ],
            "temperature": cfg.translation.temperature, "stream": False,
            **_generation_limits([text]),
        }
        headers = {"Content-Type": "application/json"}
        try:
            resp_data = self._call_api(payload, headers)
            # 先检测 API 错误
            error_msg = _extract_error(resp_data)
            if error_msg:
                logger.warning("纯文本翻译 API 返回错误")
            else:
                choices = resp_data.get("choices")
                if choices and isinstance(choices, list) and len(choices) > 0:
                    content = _response_content(resp_data)
                    if content:
                        return [{"id": 1, "zh": _enforce_name_translations(
                            text, content.strip(), self.name_translations)}]
        except (TranslationStopped, ApiUnavailableError):
            raise
        except Exception as e:
            logger.warning("纯文本单句翻译也失败: %s，返回原文", type(e).__name__)
        return [{"id": 1, "zh": text}]

    def _parse_translation_response(self, resp_data: dict) -> List[Dict]:
        items = None

        # 先检测 API 错误响应
        error_msg = _extract_error(resp_data)
        if error_msg:
            raise RuntimeError("翻译 API 返回错误")

        try:
            choices = resp_data.get("choices")
            if choices and isinstance(choices, list) and len(choices) > 0:
                content = _response_content(resp_data)
            else:
                content = ""
            if content:
                parsed = _extract_json(content)
                if parsed:
                    if isinstance(parsed, list):
                        items = parsed
                    else:
                        items = parsed.get("items") or parsed.get("translations") or parsed.get("result") or parsed
        except Exception as e:
            logger.warning("解析翻译响应内容失败: %s", type(e).__name__)
        if items is None:
            items = resp_data.get("items") or resp_data.get("translations") or resp_data.get("result") or resp_data.get("data")
        if isinstance(items, list):
            if items and isinstance(items[0], str):
                return [{"id": i + 1, "zh": t} for i, t in enumerate(items)]
            if items and isinstance(items[0], dict):
                result = []
                for item in items:
                    id_val = item.get("id", len(result) + 1)
                    zh_val = item.get("zh") or item.get("text") or item.get("translation") or item.get("en") or ""
                    result.append({"id": id_val, "zh": zh_val})
                return result
        if items is None:
            logger.error("无法解析翻译响应，响应字段数 %d", len(resp_data))
            raise RuntimeError("本地模型返回的译文格式无效或输出被截断")
        return items if isinstance(items, list) else []

    def _save_cache(self) -> None:
        with _shared_cache_lock:
            if len(self.cache) > MAX_CACHE_ENTRIES:
                # LRU 裁剪：命中即触碰（重新插入移到末尾），dict 头部即最久未用；
                # 超额时裁掉一半最久未用的，保留高频句（旧 FIFO 会误裁高频但早插入的句子）
                excess = len(self.cache) - MAX_CACHE_ENTRIES // 2
                keys_to_remove = list(islice(self.cache, excess))
                for k in keys_to_remove:
                    del self.cache[k]
            if self.cache.writable:
                save_json(self.cache_path, self.cache)

    def get_cache_size(self) -> int:
        return len(self.cache)


# ── JSON 提取辅助 ──

def _extract_json(text: str) -> Optional[Any]:
    """从文本中提取并解析 JSON（支持对象和数组）"""
    text = text.strip()
    # 模型偶尔把分隔符写成中文标点；仅修复字符串外的标点，保留译文原样。
    normalized = []
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            normalized.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            normalized.append({"，": ",", "：": ":"}.get(ch, ch))
    text = "".join(normalized)
    # 同时尝试解析 JSON 对象（{...}）和 JSON 数组（[...]）
    for prefix, close in [("{", "}"), ("[", "]")]:
        if text.startswith(prefix):
            depth = 0
            start = -1
            i = 0
            while i < len(text):
                ch = text[i]
                # 跳过字符串字面量（避免括号嵌套在字符串中干扰计数）
                if ch == '"':
                    i += 1
                    while i < len(text):
                        if text[i] == '\\':
                            i += 2  # 跳过转义字符
                            continue
                        if text[i] == '"':
                            break
                        i += 1
                elif ch == prefix:
                    if start < 0:
                        start = i
                    depth += 1
                elif ch == close:
                    depth -= 1
                    if depth == 0 and start >= 0:
                        try:
                            return json.loads(text[start:i+1])
                        except json.JSONDecodeError:
                            break
                i += 1
    # 尝试代码块中的 JSON
    m = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            pass
    # 尝试正则提取对象（贪婪：匹配到最后一个 }，容忍 JSON 前有说明文字；
    # 非贪婪会在第一个 } 截断导致必然解析失败）
    m = re.search(r"(\{.*\})", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    # 尝试正则提取数组（同为贪婪匹配）
    m = re.search(r"(\[.*\])", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    return None


# ── 句子组合辅助 ──

def _compose_sentences(sentences: List[str]) -> str:
    parts = []
    for s in sentences:
        s = s.strip()
        if not s:
            continue
        if parts and is_cjk(s[0]):
            parts.append(s)
        elif parts:
            parts.append(" " + s)
        else:
            parts.append(s)
    return "".join(parts)


def _nonempty_done(sent_trans: Dict[int, str]) -> Dict[str, str]:
    """断点 state 只持久化非空译文，避免空串污染后续续翻。"""
    return {
        str(k): v.strip()
        for k, v in sent_trans.items()
        if isinstance(v, str) and v.strip()
    }


def _apply_batch_translations(
    batch: List[str],
    translations: List[Dict],
    t2g: Dict[str, List[int]],
    sent_trans: Dict[int, str],
    cache: dict,
    cache_lock: Lock,
    model: str,
    is_bilingual: bool = True,
    target_lang: str = "zh",
    name_translations: Optional[Dict[str, str]] = None,
    *, dirty: Optional[set[int]] = None,
    cancelled: Optional[Event] = None,
) -> List[Tuple[str, str]]:
    """把一批 API 结果写回 sent_trans / cache。

    优先用 id 对齐；若 id 缺失或错乱，按返回顺序对齐 batch。
    空译文不写缓存、不覆盖已有非空结果。返回成功应用的 (原文, 译文) 列表。
    """
    applied: List[Tuple[str, str]] = []
    if not translations:
        return applied

    # 规范化字段
    norm: List[Dict] = []
    for item in translations:
        if not isinstance(item, dict):
            continue
        it = dict(item)
        if not it.get("zh") and it.get("en"):
            it["zh"] = it["en"]
        if not it.get("zh") and it.get("text"):
            it["zh"] = it["text"]
        if not it.get("zh") and it.get("translation"):
            it["zh"] = it["translation"]
        norm.append(it)

    # 仅完全无 ID 且等长时允许按顺序回填。显式 ID 必须唯一且合法。
    ids = [it.get("id") for it in norm]
    if all(sid is None for sid in ids):
        if len(norm) != len(batch):
            return applied
        by_id = {i + 1: it.get("zh", "") for i, it in enumerate(norm)}
    else:
        try:
            numeric_ids = [int(sid) for sid in ids]
        except (TypeError, ValueError):
            return applied
        if (len(set(numeric_ids)) != len(numeric_ids)
                or any(str(sid) != str(number) or not 1 <= number <= len(batch)
                       for sid, number in zip(ids, numeric_ids))):
            return applied
        by_id = {sid: it.get("zh", "") for sid, it in zip(numeric_ids, norm)}

    for i, orig_text in enumerate(batch):
        zh = by_id.get(i + 1, "")
        if not isinstance(zh, str) or not zh.strip():
            continue
        zh = zh.strip()
        zh = _enforce_name_translations(orig_text, zh, name_translations or {})
        if not _valid_translation(orig_text, zh, target_lang, name_translations):
            # 模型把原文当译文返回（拒译/未答）：不当有效译文，不写缓存，留待单条补翻
            applied.append((orig_text, ""))
            continue
        key = sentence_cache_key(orig_text, model, is_bilingual, target_lang)
        # sent_trans 与 cache 同锁保护：主线程保存断点时会迭代 sent_trans，
        # worker 并发写入必须持同一把锁，否则迭代侧抛 "dictionary changed size"
        with cache_lock:
            if cancelled is not None and cancelled.is_set():
                return applied
            cache[key] = zh
            for gsid in t2g.get(orig_text, []):
                # 不覆盖已有更好结果
                if not str(sent_trans.get(gsid, "")).strip() or sent_trans.get(gsid) == orig_text:
                    sent_trans[gsid] = zh
                    if dirty is not None:
                        dirty.add(gsid)
        applied.append((orig_text, zh))
    return applied


def _reassemble_blocks(blocks: List[SubtitleBlock], flat: List[Tuple[int, int, str]],
                       sent_trans: Dict[int, str], sentence_pairs: Optional[SentencePairs] = None) -> List[str]:
    """将句子级翻译结果拼回字幕块级。

    规则：
    - 全部句有非空译文 → 拼合译文
    - 部分句有译文 → 有译用译、无译保留该句原文再拼合（不再整块丢弃）
    - 全部无译文 → 回退整块原文
    """
    # 规划和预览都按原文块顺序展开。直接消费连续的一组句子，无需重建两份全文索引。
    result = [block.text for block in blocks]
    start = 0
    while start < len(flat):
        gsid, bidx, _ = flat[start]
        end = start + 1
        while end < len(flat) and flat[end][1] == bidx:
            end += 1
        if end == start + 1:
            if text := str(sent_trans.get(gsid) or "").strip():
                result[bidx] = text
            start = end
            continue
        pieces: List[str] = []
        any_zh = False
        complete = True
        for i in range(start, end):
            sid, _, original = flat[i]
            zh = str(sent_trans.get(sid) or "").strip()
            if zh:
                pieces.append(zh)
                if zh != original:
                    any_zh = True
            else:
                complete = False
                pieces.append(original)
        if complete and sentence_pairs is not None:
            # 过滤已有译文后 bidx 已改变，字幕编号仍和完整原文一致。
            sentence_pairs[blocks[bidx].index] = [
                (flat[i][2], text) for i, text in enumerate(pieces, start)]
        if any_zh or complete:
            result[bidx] = _compose_sentences(pieces)
        start = end
    return result
