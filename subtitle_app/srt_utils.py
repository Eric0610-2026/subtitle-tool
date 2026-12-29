#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SRT 解析/写入、句子处理、繁简转换、字幕文件查找等工具函数
"""

import ctypes
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Tuple

from .config import cfg

logger = logging.getLogger(__name__)

# 转写时仅发送前 100 段实时预览，完成或中断时会另发全文。
PREVIEW_BLOCK_LIMIT = 100

# 统一表意文字及扩展 A/B、部首、标点、全角字符、假名与韩文。
_CJK_RE = re.compile(
    r"[\u4e00-\u9fff\u3400-\u4dbf\U00020000-\U0002a6df\u2e80-\u2eff"
    r"\u3000-\u303f\uff00-\uffef\u3040-\u309f\u30a0-\u30ff\uac00-\ud7af]"
)
_CJK_RUN_RE = re.compile(_CJK_RE.pattern + "+")


def _cjk_count(text: str) -> int:
    """按连续区间计数，不为每个汉字单独分配字符串。"""
    if text.isascii():
        return 0
    return sum(m.end() - m.start() for m in _CJK_RUN_RE.finditer(text))

# ── 常量（从 config.json 读取）──

VIDEO_EXTS = set(cfg.srt.video_exts)
AUDIO_EXTS = set(getattr(cfg.srt, "audio_exts", []))
SUB_EXTS = set(cfg.srt.sub_exts)
MAX_FILENAME_STEM = cfg.srt.max_filename_stem

_ABBREVIATIONS = set(cfg.srt.abbreviations)
IGNORE_FILE = "cache/.subtitle_ignore.json"

# 单行最大字符数：写 SRT 时超过此宽度的行会被折成多行，
# 避免播放器中一行字幕过长被强制挤压换行，影响观看。<=0 表示不折行。
# 中文场景每行 20~30 字较舒适，默认 25。显式配 0 表示关闭折行。
_raw_line_max = getattr(cfg.srt, "line_max_chars", 25)
SUBTITLE_LINE_MAX_CHARS = max(0, int(_raw_line_max if _raw_line_max is not None else 25))

# 扩充的繁简转换表（常用繁体字）
_SIMPLE_T2S = {
    "爲": "为", "偽": "伪", "偉": "伟", "傳": "传", "傷": "伤",
    "僅": "仅", "優": "优", "關": "关", "係": "系", "個": "个",
    "們": "们", "會": "会", "體": "体", "學": "学", "國": "国",
    "開": "开", "發": "发", "與": "与", "時": "时", "書": "书",
    "長": "长", "門": "门", "問": "问", "說": "说", "話": "话",
    "東": "东", "樂": "乐", "氣": "气", "電": "电", "視": "视",
    "見": "见", "親": "亲", "愛": "爱", "萬": "万", "無": "无",
    "幾": "几", "從": "从", "來": "来", "兩": "两", "還": "还",
    "這": "这", "裏": "里", "後": "后", "點": "点", "麵": "面",
    "幹": "干", "準": "准", "複": "复", "復": "复", "鬥": "斗",
    "儘": "尽", "盡": "尽", "歷": "历", "曆": "历", "願": "愿",
    "響": "响", "黨": "党", "當": "当", "噹": "当", "髒": "脏",
    "臟": "脏", "臺": "台", "檯": "台", "颱": "台", "灣": "湾",
    "雲": "云", "纔": "才", "採": "采", "衆": "众", "種": "种",
    "蟲": "虫", "衝": "冲", "劃": "划",
    "曬": "晒", "灑": "洒", "網": "网", "羣": "群", "峯": "峰",
    "跡": "迹", "蹟": "迹", "勳": "勋", "嘆": "叹", "啓": "启",
    "匯": "汇", "彙": "汇", "徧": "遍", "佈": "布", "餵": "喂",
    "煙": "烟", "菸": "烟", "遊": "游", "餘": "余", "鬱": "郁",
    "慾": "欲", "讚": "赞", "證": "证", "癥": "症", "糉": "粽",
    "藴": "蕴",
    "產": "产", "業": "业", "華": "华",
    "單": "单", "雙": "双", "參": "参", "變": "变", "條": "条",
    "過": "过", "達": "达", "進": "进", "運": "运",
    "動": "动", "務": "务", "處": "处", "備": "备",
    "價": "价", "環": "环", "選": "选", "擇": "择", "據": "据",
    "數": "数", "較": "较", "車": "车", "輛": "辆", "輪": "轮",
    "軟": "软", "軍": "军", "載": "载", "輕": "轻", "轉": "转",
    "輸": "输", "農": "农", "豐": "丰", "識": "识", "語": "语",
    "讀": "读", "請": "请", "議": "议", "謝": "谢", "講": "讲",
    "護": "护", "獲": "获", "獨": "独", "獻": "献",
    "狀": "状", "將": "将", "獎": "奖", "醬": "酱", "壯": "壮",
    "裝": "装", "節": "节", "爺": "爷", "傑": "杰", "經": "经",
    "勁": "劲", "徑": "径", "莖": "茎", "逕": "迳", "頸": "颈",
    "觀": "观", "歡": "欢", "權": "权", "勸": "劝", "歎": "叹",
    "難": "难", "漢": "汉", "艱": "艰", "熾": "炽",
    "職": "职", "織": "织", "幟": "帜", "積": "积", "績": "绩",
    "責": "责", "漬": "渍", "帻": "帻", "賊": "贼", "鴨": "鸭",
    "壓": "压", "莊": "庄", "嚴": "严", "廠": "厂", "場": "场",
    "楊": "杨", "暢": "畅", "樣": "样", "鹽": "盐", "監": "监",
    "鑒": "鉴", "鑑": "鉴", "覽": "览", "攬": "揽", "纜": "缆",
    "榄": "榄", "暫": "暂", "鑿": "凿", "棗": "枣", "叢": "丛",
    "縱": "纵", "聰": "聪", "總": "总", "樅": "枞", "鏨": "錾",
    "倉": "仓", "艙": "舱", "蒼": "苍", "傖": "伧", "瘡": "疮",
    "搶": "抢", "槍": "枪", "嗆": "呛", "戧": "戗", "創": "创",
    "滄": "沧", "愴": "怆", "鎗": "锵", "層": "层", "贈": "赠",
    "罾": "罾", "增": "增", "憎": "憎", "繒": "缯", "矰": "矰",
    "曾": "曾",
}

_JAPANESE_SPECIFIC_KANJI = {
    '駅', '辻', '込', '畑', '峠', '栃', '埼', '榊', '笹', '匂',
    '丼', '働', '塀', '姫', '穂', '瀬', '咲', '鋸', '凧', '凩',
    '匁', '俣', '樺', '櫛', '脇', '禿', '鱈', '鮭', '鯛', '鰻',
}

# ── 时间工具 ──

def seconds_to_srt_time(sec: float) -> str:
    if sec is None or sec < 0:
        return "00:00:00,000"
    total_ms = int(round(sec * 1000))
    h = total_ms // 3600000
    total_ms %= 3600000
    m = total_ms // 60000
    total_ms %= 60000
    s = total_ms // 1000
    ms = total_ms % 1000
    # ms 理论上绝不会超出 0-999，钳位仅作防御
    ms = 999 if ms > 999 else (0 if ms < 0 else ms)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


_SRT_TIME = r"\d+:\d{1,2}:\d{1,2}[,.]\d{1,3}"
_SRT_TIME_RE = re.compile(_SRT_TIME)


def _timestamp_ms(value: str) -> int:
    """调用方已按 _SRT_TIME 匹配，无需对两个端点重复执行正则。"""
    clock, fraction = value.replace(".", ",").split(",")
    hours, minutes, seconds = clock.split(":")
    if len(hours) > 9:
        raise ValueError("字幕时间戳小时字段过长")
    return ((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int(fraction.ljust(3, "0"))


def srt_time_to_seconds(t_str: str) -> float:
    match = _SRT_TIME_RE.match(t_str.strip())
    return _timestamp_ms(match[0]) / 1000 if match else 0.0


# 时间轴行：HH:MM:SS,mmm --> HH:MM:SS,mmm
SRT_TIMING_LINE_RE = re.compile(
    rf"(?<![^\r\n])([ \t]*)({_SRT_TIME})[ \t]*-->[ \t]*({_SRT_TIME})")


def shift_srt_timestamps(text: str, offset: float) -> str:
    """把 SRT 文本中所有时间轴行整体平移 offset 秒（正=延后，负=提前），不改动其他内容。

    预览区时间偏移与编辑对话框共用，避免两份正则+平移逻辑漂移。
    """
    def _shift(m):
        start = _timestamp_ms(m[2]) / 1000 + offset
        end = _timestamp_ms(m[3]) / 1000 + offset
        return f"{m[1]}{seconds_to_srt_time(start)} --> {seconds_to_srt_time(end)}"

    return SRT_TIMING_LINE_RE.sub(_shift, text)


def fmt_duration(sec: Optional[float]) -> str:
    if sec is None or sec == float("inf"):
        return "--:--"
    total_s = int(sec)
    h, m, s = total_s // 3600, (total_s % 3600) // 60, total_s % 60
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def estimate_eta(start_ts: float, fraction: float) -> Tuple[str, str]:
    if fraction <= 0:
        return "--:--", "--:--"
    elapsed = time.time() - start_ts
    total_est = elapsed / fraction if fraction > 0 else 0
    remain = max(0, total_est - elapsed)
    finish_time = datetime.fromtimestamp(start_ts + total_est)
    return fmt_duration(remain), finish_time.strftime("%H:%M")


# ── JSON 读写 ──

def valid_saved_path(value: Any) -> bool:
    """缓存中的路径必须能传给文件系统及 UTF-8 桌面协议。"""
    return isinstance(value, str) and bool(value.strip()) and not re.search(r"[\x00\ud800-\udfff]", value)


def load_json(path: Path, default: Any = None) -> Any:
    if default is None:
        default = {}
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, RecursionError, OSError) as e:
        logger.warning("JSON 读取失败 %s: %s", path, e)
        return default


FileStamp = tuple[int, int, int, int]


def file_stamp(path: Path) -> FileStamp:
    """记录文件身份、长度和修改时间，避免长任务结束时清理已被换掉的文件。"""
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def require_unchanged(files: Mapping[Path, Optional[FileStamp]]) -> None:
    """None 代表开始时不存在的配套文件，处理期间出现也视作外部更改。"""
    for path, original in files.items():
        try:
            if file_stamp(path) == original:
                continue
        except OSError as error:
            if original is None and isinstance(error, FileNotFoundError):
                continue
            raise OSError(f"处理期间文件已移走或无法访问，停止清理：{path.name}") from error
        raise RuntimeError(f"处理期间文件已更改，停止清理：{path.name}")


def publish_new_file(candidate: Path, target: Path) -> None:
    """在同一文件系统内发布新文件，目标已存在就失败，绝不覆盖。"""
    if os.name == "nt":
        candidate.rename(target)
    else:
        os.link(candidate, target)
        candidate.unlink()


def atomic_write_text(path: Path, text: str, *, replace: bool = True,
                      before_publish: Optional[Callable[[], None]] = None) -> None:
    """只在同目录临时文件写入并关闭成功后替换目标，失败时保留原文件。"""
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", mode="w",
                                      encoding="utf-8", delete=False)
    try:
        with tmp:
            tmp.write(text)
        if before_publish is not None:
            before_publish()
        if replace:
            Path(tmp.name).replace(path)
        else:
            publish_new_file(Path(tmp.name), path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def save_subtitle(path: Path, text: str, *, replace: bool = True,
                  before_publish: Optional[Callable[[], None]] = None) -> None:
    atomic_write_text(path, text, replace=replace, before_publish=before_publish)


def save_json(path: Path, data: Any, *, indent: Optional[int] = 2) -> None:
    # 临时文件名带线程标识：并行场景下多个线程可能同时写同一文件，
    # 共用同一 tmp 名会互相截断/删除导致异常；唯一名保证各自原子替换（后写者胜）。
    tmp = path.with_suffix(path.suffix + ".tmp." + str(threading.get_ident()))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=indent), encoding="utf-8")
        # Windows 并发场景下目标文件可能被其它线程瞬时占用（replace 期间出现
        # 共享冲突抛 PermissionError），短暂重试即可恢复，属于常态抖动而非故障
        for attempt in range(5):
            try:
                tmp.replace(path)
                return
            except OSError:
                # 临时文件与目标同目录。替换失败时禁止原地复制，避免截断旧配置或队列。
                if attempt == 4:
                    raise
                time.sleep(0.01 * (attempt + 1))
    except Exception as e:
        logger.error("保存 JSON 失败 %s: %s", path, e)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


# ── 数据模型 ──

@dataclass
class SubtitleBlock:
    index: int
    start: float
    end: float
    text: str

    @property
    def timing(self) -> str:
        return f"{seconds_to_srt_time(self.start)} --> {seconds_to_srt_time(self.end)}"


# ── SRT 解析与写入 ──

# 改进的 SRT 解析正则：
# - 支持任意小时位数（\d+ 而非 \d{1,2}），兼容超长视频
# - 时间戳后允许更多空白字符
# - 字幕文本支持包含单独的 \r（非连续换行）
# - 使用宽松的行分割策略
SRT_BLOCK_RE = re.compile(
    r"^(?:(\d+)[ \t]*\n)?[ \t]*"
    rf"({_SRT_TIME})[ \t]*-->[ \t]*({_SRT_TIME})[^\n]*(?:\n|$)",
    re.MULTILINE,
)


def _cue_ranges(text: str) -> Iterator[tuple[re.Match, int]]:
    """逐段给出时间轴匹配和正文终点，只保留相邻两个匹配。"""
    previous = None
    for match in SRT_BLOCK_RE.finditer(text):
        if previous:
            yield previous, match.start()
        previous = match
    if previous:
        yield previous, len(text)


def split_srt_blocks(text: str) -> List[str]:
    """按时间轴识别块边界，保留正文内空行与非字幕前缀。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    starts = [match.start() for match in SRT_BLOCK_RE.finditer(text)]
    if not starts:
        return [text.strip()] if text.strip() else []
    if text[:starts[0]].strip():
        starts.insert(0, 0)
    return [text[start:end].strip() for start, end in zip(starts, starts[1:] + [len(text)])]


def subtitle_fallback_key(block: str) -> Optional[Tuple[str, str]]:
    match = SRT_BLOCK_RE.match(block)
    if match:
        return match.group(1) or "", block[match.end():].strip()
    return None


def check_subtitle_quality(
    blocks: List[str], fallback_blocks: set[Tuple[str, str]], paired_preview: bool = False,
) -> List[Tuple[int, str, str, List[str]]]:
    """检查全文，返回问题的块位置、字幕编号、时间轴和提示；不修改原字幕。"""
    issues: Dict[int, List[str]] = {}
    intervals = []
    previous = None
    for row, block in enumerate(blocks):
        match = SRT_BLOCK_RE.match(block)
        if not match:
            continue
        messages: List[str] = []
        text = block[match.end():].strip()
        if fallback_blocks and (match[1] or "", text) in fallback_blocks:
            messages.append("此字幕段含未译句（保留原文）")
        try:
            start_ms = _timestamp_ms(match[2])
            end_ms = _timestamp_ms(match[3])
        except ValueError:
            messages.append("无效时间戳")
            issues[row] = messages
            continue
        duration = (end_ms - start_ms) / 1000
        if duration <= 0:
            messages.append("结束时间不晚于开始时间")
            issues[row] = messages
            continue
        intervals.append((start_ms, end_ms, row))
        # 比较整段（双语时包含两行），只标记相邻且时间接近的后一个段落。
        normalized = " ".join(text.casefold().split())
        if previous and normalized:
            prev_row, prev_start, prev_end, prev_text = previous
            if (row == prev_row + 1 and prev_start <= start_ms <= prev_end + 2000
                    and normalized == prev_text):
                messages.append(f"疑似重复字幕（与第 {row} 段相同）")
        previous = row, start_ms, end_ms, normalized
        if duration < 0.8:
            messages.append(f"停留太短（{duration:.2f} 秒）")
        segments = text.split("\n", 1) if paired_preview else (text,)
        for segment in segments:
            if len(segment) <= 12 * duration:
                continue
            chars = "".join(segment.split())
            cps = len(chars) / duration
            if cps <= 12:
                continue
            max_cps = 12 if _cjk_count(chars) * 2 >= len(chars) else 20
            if cps > max_cps:
                messages.append(f"阅读速度过快（{cps:.1f} 字符/秒，提示线 {max_cps}）")
                break
        if messages:
            issues[row] = messages

    latest_end = -1
    latest_row = -1
    overlapping = set()
    intervals.sort()
    for start_ms, end_ms, row in intervals:
        if start_ms < latest_end:
            overlapping.update((latest_row, row))
        if end_ms > latest_end:
            latest_end, latest_row = end_ms, row
    for row in overlapping:
        issues.setdefault(row, []).append("时间轴重叠")
    # 只为有问题的字幕生成展示信息。重叠按时间发现，仍按原文位置返回。
    result = []
    for row in sorted(issues):
        match = SRT_BLOCK_RE.match(blocks[row])
        result.append((row, match[1] or str(row + 1), f"{match[2]} --> {match[3]}", issues[row]))
    return result


def _read_text_auto(path: Path) -> str:
    return read_subtitle_text(path)[0]


def read_subtitle_text(path: Path) -> tuple[str, str]:
    """读取一次文件，识别 Unicode BOM/UTF-16 后回退 UTF-8、GBK、Latin-1。

    Windows 常见的中文 SRT 是 GBK/ANSI 编码，只按 UTF-8 读会抛
    UnicodeDecodeError 导致整批翻译中止；latin-1 永不失败，保证总有内容可解析。
    """
    data = path.read_bytes()
    unicode_encoding = None
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        unicode_encoding = "utf-32"
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        unicode_encoding = "utf-16"
    elif data and len(data) % 2 == 0:
        # SRT 时间轴/序号是 ASCII，无 BOM UTF-16 在固定字节位出现大量 NUL。
        sample = data[:4096]
        if sample[1::2].count(0) > len(sample) // 4:
            unicode_encoding = "utf-16-le"
        elif sample[::2].count(0) > len(sample) // 4:
            unicode_encoding = "utf-16-be"
    encodings = (unicode_encoding,) if unicode_encoding else ("utf-8-sig", "gbk", "latin-1")
    for enc in encodings:
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            if unicode_encoding:
                raise ValueError(f"字幕 Unicode 编码损坏: {path}")
            continue
    # 与 Path.read_text 的通用换行行为一致，预览也会直接使用此函数。
    return text.replace("\r\n", "\n").replace("\r", "\n"), enc


def parse_srt(path: Path) -> List[SubtitleBlock]:
    text = _read_text_auto(path)
    blocks = parse_srt_text(text)
    if text.strip() and not blocks:
        logger.warning("非空字幕未解析出有效区块，请检查格式或编码: %s", path)
    return blocks


def parse_srt_text(text: str) -> List[SubtitleBlock]:
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    blocks = []
    for position, (m, content_end) in enumerate(_cue_ranges(text), 1):
        idx = int(m[1]) if m[1] else position
        start = _timestamp_ms(m[2]) / 1000
        end = _timestamp_ms(m[3]) / 1000
        content = text[m.end():content_end].strip()
        blocks.append(SubtitleBlock(index=idx, start=start, end=end, text=content))
    return blocks


def sanitize_blocks(blocks: List[SubtitleBlock],
                     min_duration: float = 0.5) -> List[SubtitleBlock]:
    """按起始时间稳定排序后净化，保证 start>=0、start 单调、end>start。

    同时过滤掉空文本的 block，并重编号。
    这能避免转写结果中偶发的 end<=start / 时间回退导致 SRT 非法、进而 ffmpeg 内嵌失败。"""
    result: List[SubtitleBlock] = []
    # 乱序文件仅调整块顺序，不把较早的合法时间强行挪到后面的时间点。
    # 相同起始时间保持原顺序；排序使用与净化一致的非负起点。
    for b in sorted(blocks, key=lambda block: max(0.0, block.start)):
        text = b.text.strip()
        if not text:
            continue  # 跳过空文本
        start = max(0.0, b.start)
        if result and result[-1].end > start and start > result[-1].start:
            result[-1].end = start
        end = max(start + min_duration, b.end)
        if end <= start:
            end = start + min_duration
        result.append(SubtitleBlock(len(result) + 1, start, end, text))
    blocks.clear()
    blocks.extend(result)
    return blocks


_REPEATED_CHARACTER_RE = re.compile(r"(.)\1{3,}")


def collapse_repeated_letters(text: str) -> str:
    """将连续四次及以上的同一文字压成一次，保留数字、标点和短重复。"""
    return _REPEATED_CHARACTER_RE.sub(
        lambda match: match[1] if match[1].isalpha() else match[0], text)


# ── 字幕换行（防止播放器中长行被挤压强制折行）──

_CJK_PUNCTUATION = "。，、；：！？…"


@cache
def _system_word_breaker():
    """只加载系统提供的 ICU。旧版 Windows 或其他平台没有时沿用原切法。"""
    if os.name != "nt":
        return None
    try:
        icu = ctypes.CDLL("icu.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
        icu.ubrk_open.argtypes = [ctypes.c_int32, ctypes.c_char_p, ctypes.c_wchar_p, ctypes.c_int32,
                                 ctypes.POINTER(ctypes.c_int32)]
        icu.ubrk_open.restype = ctypes.c_void_p
        icu.ubrk_next.argtypes = [ctypes.c_void_p]
        icu.ubrk_next.restype = ctypes.c_int32
        icu.ubrk_close.argtypes = [ctypes.c_void_p]
        icu.ubrk_close.restype = None
        return icu
    except (AttributeError, OSError):
        return None


def _cjk_word_breaks(text: str) -> set[int]:
    """每行单独创建分词器，不跨线程共享指针或保留字幕。ICU 位置以 UTF-16 为单位。"""
    if not _CJK_RE.search(text) or not (icu := _system_word_breaker()):
        return set()
    buffer = ctypes.create_unicode_buffer(text)
    status = ctypes.c_int32()
    iterator = icu.ubrk_open(1, b"zh", buffer, len(buffer) - 1, ctypes.byref(status))  # UBRK_WORD
    if not iterator:
        return set()
    try:
        if status.value > 0:
            return set()
        positions = set(iter(lambda: icu.ubrk_next(iterator), -1))
    finally:
        icu.ubrk_close(iterator)
    if len(buffer) - 1 == len(text):
        return positions
    # emoji 和扩展汉字可能占两个 UTF-16 单元，切点须换回 Python 字符下标。
    offsets = set()
    units = 0
    for index, ch in enumerate(text, 1):
        units += 2 if ord(ch) > 0xffff else 1
        if units in positions:
            offsets.add(index)
    return offsets


def wrap_subtitle_text(text: str,
                   max_chars: int = SUBTITLE_LINE_MAX_CHARS) -> str:
    """把字幕块文本中的过长行折成多行，每行不超过 max_chars 字符。

    CJK（中日韩）语言无词边界：优先在标点（含逗号）后换行，且每行长度
    <= max_chars；找不到合适断点时退化为按 max_chars 硬切，保证不超宽。
    Latin 文字按单词边界折行。max_chars<=0 表示不折行，原样返回。
    """
    if max_chars <= 0:
        return text
    out_lines: List[str] = []
    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if len(line) <= max_chars:
            out_lines.append(line)
            continue
        if _cjk_count(line) >= max(1, len(line) // 2):
            out_lines.extend(_wrap_cjk_line(line, max_chars))
        else:
            out_lines.extend(_wrap_latin_line(line, max_chars))
    return "\n".join(out_lines)


def _wrap_cjk_line(line: str, max_chars: int) -> List[str]:
    """按原文下标折行，避免超长行递归和反复复制剩余全文。"""
    line = line.strip()
    result = []
    start = 0
    while len(line) - start > max_chars:
        n = len(line) - start
        # 最后两行尽量均分。更长的行沿用原来的标点搜索范围。
        half = (n + 1) // 2
        low = half if half <= max_chars else max(2, n // 3)
        cut = min(half, max_chars)
        for i in range(max_chars, low - 1, -1):
            if line[start + i - 1] in _CJK_PUNCTUATION:
                cut = i
                break
        result.append(line[start:start + cut].rstrip())
        start += cut
        while start < len(line) and line[start].isspace():
            start += 1
    if start < len(line):
        result.append(line[start:])
    return result


def _wrap_latin_line(line: str, max_chars: int) -> List[str]:
    """按单词边界折一行 Latin 文本；单个超长词硬切。"""
    words = line.split()
    result: List[str] = []
    current = ""
    for w in words:
        candidate = w if not current else f"{current} {w}"
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            result.append(current)
        # 最后一段留给下一个词继续拼接，包括长度恰好为行宽的情况。
        if len(w) <= max_chars:
            current = w
        else:
            tail = (len(w) - 1) // max_chars * max_chars
            for start in range(0, tail, max_chars):
                result.append(w[start:start + max_chars])
            current = w[tail:]
    if current:
        result.append(current)
    return result


# 按净化后的字幕编号保存同一段内的原句和译句，仅用于本轮双语切分。
SentencePairs = Dict[int, List[Tuple[str, str]]]


def split_bilingual_subtitles(
    blocks: List[SubtitleBlock], translations: List[str],
    max_chars: int = SUBTITLE_LINE_MAX_CHARS, *, source_indexes: Optional[List[int]] = None,
    collapse_repeats: bool = False, sentence_pairs: Optional[SentencePairs] = None,
) -> Tuple[List[SubtitleBlock], List[str]]:
    """双语长句拆为连续短段，原文/译文各一行；时间按文本比例分配。

    优先保留完整的句对。单句内部按标点和词边界近似切分，不代表逐词对齐。
    两种语言长度极不均衡时，较短一侧的片段会跨段保留，避免空行。
    """
    output_blocks: List[SubtitleBlock] = []
    output_texts: List[str] = []

    def single_line(text: str) -> str:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        separator = "" if _CJK_RE.search(text) else " "
        joined = separator.join(lines)
        return collapse_repeated_letters(joined) if collapse_repeats else joined

    def parts(line: str, count: int) -> List[str]:
        # 每段至少保留一个字符，且剩余文本能在余下段数内放下。
        if count == 1:
            return [line]
        start = 0
        result = []
        boundaries = None
        tolerance = max(1, max_chars // 3)
        for left in range(min(count, len(line)), 1, -1):
            remaining = len(line) - start
            if remaining < left:
                # 切掉分隔空格后可用字符可能减少，按剩余字符数继续切，不能把长尾整段塞进末行。
                continue
            low = max(1, remaining - (left - 1) * max_chars)
            high = min(max_chars, remaining - left + 1)
            cut = low
            if low < high:
                target = remaining / left
                candidates = range(low, high + 1)
                nearby = [i for i in candidates
                          if abs(i - target) <= tolerance
                          and (line[start + i - 1] in _CJK_PUNCTUATION + ".!?;,:"
                               or line[start + i - 1].isspace()
                               or line[start + i].isspace())]
                if not nearby:
                    if boundaries is None:
                        boundaries = _cjk_word_breaks(line)
                    if boundaries:
                        nearby = [i for i in candidates if start + i in boundaries
                                  and line[start + i] not in _CJK_PUNCTUATION + "」』）】”’"
                                  and line[start + i - 1] not in "「『（【“‘"
                                  and abs(i - target) <= max(1, target / 2)]
                cut = min(nearby or candidates, key=lambda i: abs(i - target))
            result.append(line[start:start + cut].rstrip())
            start += cut
            while start < len(line) and line[start].isspace():
                start += 1
        result.append(line[start:])
        if len(result) == count:
            return result
        # 极短的一侧延续显示，长的一侧仍保持单行且不丢字。
        return [result[min(len(result) - 1, i * len(result) // count)]
                for i in range(count)]

    def aligned_parts(source: str, target: str, pairs: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
        # 只使用能逐句还原两侧全文的对应关系，不靠译文里的标点猜测边界。
        groups = []
        src_pos = dst_pos = 0
        src_start = dst_start = 0
        for src, dst in pairs:
            src, dst = single_line(src), single_line(dst)
            if (not src or not dst or not source.startswith(src, src_pos)
                    or not target.startswith(dst, dst_pos)):
                return []
            src_end, dst_end = src_pos + len(src), dst_pos + len(dst)
            # 能同时放下的相邻短句合并显示，避免连续闪过几个极短字幕。
            if src_pos > src_start and max(src_end - src_start, dst_end - dst_start) > max_chars:
                groups.append((source[src_start:src_pos].rstrip(), target[dst_start:dst_pos].rstrip()))
                src_start, dst_start = src_pos, dst_pos
            src_pos, dst_pos = src_end, dst_end
            while src_pos < len(source) and source[src_pos].isspace():
                src_pos += 1
            while dst_pos < len(target) and target[dst_pos].isspace():
                dst_pos += 1
        if src_pos != len(source) or dst_pos != len(target):
            return []
        groups.append((source[src_start:], target[dst_start:]))
        result = []
        for src, dst in groups:
            n = (max(len(src), len(dst)) + max_chars - 1) // max_chars
            result.extend(zip(parts(src, n), parts(dst, n)))
        return result

    for source_index, (block, translated) in enumerate(zip(blocks, translations)):
        source = single_line(block.text)
        target = single_line(translated or "")
        if target == source:
            target = ""
        if not source:
            continue
        count = (max(len(source), len(target)) + max_chars - 1) // max_chars if max_chars > 0 else 1
        if not target or count <= 1:
            output_blocks.append(SubtitleBlock(len(output_blocks) + 1, block.start, block.end, source))
            output_texts.append(f"{source}\n{target}" if target else source)
            if source_indexes is not None:
                source_indexes.append(source_index)
            continue
        start_ms, end_ms = round(block.start * 1000), round(block.end * 1000)
        if end_ms - start_ms < count:
            raise ValueError("字幕时间过短，无法拆成有效的双语短段")
        segments = []
        if sentence_pairs and block.index in sentence_pairs:
            segments = aligned_parts(source, target, sentence_pairs[block.index])
        if not segments or len(segments) > end_ms - start_ms:
            segments = list(zip(parts(source, count), parts(target, count)))
        count = len(segments)
        weights = [max(len(src), len(dst)) for src, dst in segments]
        total_weight = sum(weights)
        consumed = 0
        current_ms = start_ms
        for i, ((src, dst), weight) in enumerate(zip(segments, weights)):
            consumed += weight
            next_ms = end_ms if i == count - 1 else min(
                end_ms - (count - i - 1),
                max(current_ms + 1, start_ms + round((end_ms - start_ms) * consumed / total_weight)),
            )
            output_blocks.append(SubtitleBlock(len(output_blocks) + 1, current_ms / 1000, next_ms / 1000, src))
            output_texts.append(f"{src}\n{dst}")
            if source_indexes is not None:
                source_indexes.append(source_index)
            current_ms = next_ms
    return output_blocks, output_texts


def write_srt(path: Path, blocks: List[SubtitleBlock], texts: List[str]) -> None:
    lines = []
    idx = 0
    for block, text in zip(blocks, texts):
        # 统一在落盘处折行：所有输出路径（翻译落盘/繁简转换/外挂输出/内嵌前清洗）
        # 都经过本函数，保证 SRT 中不出现超宽长行
        text = wrap_subtitle_text(text.strip())
        if not text:
            continue  # 跳过空文本条目
        idx += 1
        lines.append(str(idx))
        lines.append(block.timing)
        lines.append(text)
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


# ── 句子级处理 ──

_CJK_SENTENCE_BREAK = re.compile(r"(?<=[。！？．｡…])")
_ENGLISH_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


def split_sentences(text: str) -> List[str]:
    if not text or not text.strip():
        return [text] if text else []
    paragraphs = text.split("\n")
    all_sentences = []
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        # 日文与中文共用 U+3002；补充日文常用的 ．｡… 全角/半角句点，避免长句无法断句
        for part in _CJK_SENTENCE_BREAK.split(para):
            part = part.strip()
            if part:
                all_sentences.extend(_split_english_sentences(part))
    merged = _merge_short_sentences(all_sentences)
    return merged if merged else [text]


def _split_english_sentences(text: str) -> List[str]:
    result = []
    start = 0
    for mark in _ENGLISH_SENTENCE_END.finditer(text):
        if _is_sentence_end(text, mark.start()):
            result.append(text[start:mark.end()].strip())
            start = mark.end()
    if tail := text[start:].strip():
        result.append(tail)
    return result if result else [text.strip()]


def _is_sentence_end(text: str, pos: int) -> bool:
    if text[pos] != ".":
        return True
    # 仅检查句点前的末词，避免每句重新复制、分割整个段落前缀。
    end = pos
    while end > 0 and text[end - 1].isspace():
        end -= 1
    start = end
    while start > 0 and not (text[start - 1].isspace() or text[start - 1] in ",;:"):
        start -= 1
    raw_word = text[start:end].strip("()[]{}「」『』【】\"'")
    last_word = raw_word.lower()
    if last_word in _ABBREVIATIONS:
        return False
    if re.match(r"^[A-Z]\.?$", raw_word):
        return False
    return True


def _merge_short_sentences(sentences: List[str]) -> List[str]:
    if len(sentences) <= 1:
        return sentences
    result = []
    for s in sentences:
        s = s.strip()
        if not s:
            continue
        if result and _is_short_and_no_endmark(s):
            result[-1] = result[-1] + " " + s
        else:
            result.append(s)
    return result


def _is_short_and_no_endmark(s: str) -> bool:
    if len(s) <= 3:
        return not any(c in s for c in ".!?。！？")
    return False


def sentence_cache_key(sentence: str, model: str, is_bilingual: bool,
                       target_lang: str = "zh") -> str:
    mode = "bilingual" if is_bilingual else "chinese_only"
    text = sentence.strip()
    # 单独出现的短缩写（如 US、IT）可能与普通单词同形。
    # 大小写两侧都换键，避免 us 继续命中旧版 US 的译文。
    short_word = re.fullmatch(r"[^\w]*[A-Za-z]{2,4}[^\w]*", text)
    version = "v3" if short_word else "v2"
    normalized = text if short_word and text.isupper() else text.lower()
    payload = f"{version}\n{model}\n{mode}\n{target_lang}\n{normalized}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# ── CJK 字符检测（统一导出，供其他模块使用）──

def is_cjk(ch: str) -> bool:
    """检测单个字符是否为 CJK 字符（统一函数，避免重复定义）"""
    return _CJK_RE.fullmatch(ch) is not None


# ── 繁简转换 ──

# 缓存 opencc 转换器，避免重复初始化
_opencc_converter = None
_opencc_tried = False


def _get_opencc_converter():
    """获取 opencc 转换器（带缓存）"""
    global _opencc_converter, _opencc_tried
    if _opencc_tried:
        return _opencc_converter
    _opencc_tried = True
    try:
        import opencc
        _opencc_converter = opencc.OpenCC("t2s")
    except ImportError:
        logger.info("opencc 未安装，使用内置繁简转换表（转换质量有限）")
        _opencc_converter = None
    return _opencc_converter


def to_simplified(text: str) -> str:
    converter = _get_opencc_converter()
    if converter is not None:
        try:
            return converter.convert(text)
        except Exception as e:
            logger.warning("opencc 转换失败: %s，回退到内置表", e)
    return "".join(_SIMPLE_T2S.get(ch, ch) for ch in text)


# ── 字幕文件查找 ──

def is_source_subtitle_stem(candidate: str, media: str) -> bool:
    """统一原文字幕匹配：忽略大小写，排除媒体名后面的生成文件标记。"""
    candidate, media = candidate.lower(), media.lower()
    if candidate == media:
        return True
    if not candidate.startswith(media + "."):
        return False
    suffix = candidate[len(media) + 1:]
    # 不把前缀相同的另一集（如 film.part2.en / film.01）当成当前视频的字幕。
    if any(marker in suffix for marker in ("backup", "bak", "translated", "partial", "edited")):
        return False
    return all(re.fullmatch(r"[a-z]{2,3}(?:[-_][a-z0-9]{2,4})*|source|original|forced|default|"
                            r"english|chinese|japanese|简体|繁体|简中|繁中|中文|英文|日文|双语", part)
               for part in suffix.split("."))


def find_existing_subtitle(video: Path, *, directory: Optional[Path] = None,
                           resume_stems: Optional[set[str]] = None) -> Optional[Path]:
    """精确匹配优先，续翻优先使用断点对应的带后缀原稿。排除归属更长媒体名的字幕。"""
    directory = directory or video.parent
    stem = safe_stem(video.name)
    direct = directory / f"{stem}.srt"
    if resume_stems is None and direct.is_file():
        return direct
    prefix = stem.lower() + "."
    candidates = []
    other_media = set()
    with os.scandir(directory) as entries:
        for entry in entries:
            if not entry.name.lower().startswith(prefix):
                continue
            name, ext = os.path.splitext(entry.name)
            if ext.lower() in SUB_EXTS and is_source_subtitle_stem(name, stem) and entry.is_file():
                candidates.append(directory / entry.name)
            elif (ext.lower() in VIDEO_EXTS | AUDIO_EXTS and name.lower() != stem.lower()
                  and entry.is_file()):
                other_media.add(name.lower())
    excluded = direct.resolve() if resume_stems is not None else None
    for path in sorted(candidates, key=lambda p: (
            bool(resume_stems and p.stem.lower() not in resume_stems), p.stem.lower() != stem.lower(), p)):
        if excluded is not None and path.resolve() == excluded:
            continue
        name = path.stem.lower()
        if not any(name == other or name.startswith(other + ".") for other in other_media):
            return path
    return None


def match_video_for_subtitle(subtitle: Path, work_dir: Path) -> Optional[Path]:
    """仅接受唯一的最佳匹配，避免同名容器或相似剧集导致误删。"""
    if subtitle.suffix.lower() not in SUB_EXTS:
        return None
    stem = subtitle.stem.casefold()
    for directory in dict.fromkeys((subtitle.parent, work_dir)):
        if not directory.is_dir():
            continue
        matches = []
        # 每次都看目录当前内容，但只检查名称匹配的文件，避免逐个查询无关视频。
        with os.scandir(directory) as entries:
            for entry in entries:
                name, ext = os.path.splitext(entry.name)
                if ext.lower() not in VIDEO_EXTS:
                    continue
                name = name.casefold()
                if stem == name or (stem.startswith(name + ".") and
                                    re.fullmatch(r"[a-z]{2,3}(?:[-.][a-z]{2,4})*", stem[len(name) + 1:])):
                    video = directory / entry.name
                    if video.is_file():
                        matches.append(video)
        if matches:
            longest = max(len(v.stem) for v in matches)
            best = [v for v in matches if len(v.stem) == longest]
            return best[0] if len(best) == 1 else None
    return None


# ── 辅助函数 ──

def safe_stem(name: str) -> str:
    """安全获取文件名主干，防止路径遍历攻击并限制长度"""
    # 先使用 Path.stem 去掉路径和扩展名
    stem = Path(name).stem
    # 移除路径遍历字符和其他危险字符
    stem = stem.replace("..", "_")
    stem = stem.replace("/", "_").replace("\\", "_")
    stem = stem.replace(":", "_").replace("*", "_")
    stem = stem.replace("?", "_").replace('"', "_")
    stem = stem.replace("<", "_").replace(">", "_")
    stem = stem.replace("|", "_")
    # 限制长度
    if len(stem) > MAX_FILENAME_STEM:
        stem = stem[:MAX_FILENAME_STEM]
    # 去除首尾空白和点号（防止隐藏文件）
    stem = stem.strip().strip('.')
    if not stem:
        stem = "subtitle"
    return stem


def fmt_file_size(path: Path, size: Optional[int] = None) -> str:
    try:
        if size is None:
            size = path.stat().st_size
        if size >= 1024 ** 3:
            return f"[{size / 1024 ** 3:.1f} GB]"
        if size >= 1024 ** 2:
            return f"[{size / 1024 ** 2:.1f} MB]"
        if size >= 1024:
            return f"[{size / 1024:.0f} KB]"
        return f"[{size} B]"
    except OSError:
        return ""


def has_chinese(text: str, source_lang: str = "") -> bool:
    """判断字幕块是否已有中文翻译"""
    def _has_han(s: str) -> bool:
        return any(0x4E00 <= ord(c) <= 0x9FFF for c in s)

    if "\n" in text:
        parts = text.split("\n", 1)
        second = parts[1].strip()
        if ((not (source_lang or "").startswith("zh") and re.search(r"[A-Za-z]{2,}", second))
                or any(0x3040 <= ord(c) <= 0x30FF for c in second)
                or any(c in _JAPANESE_SPECIFIC_KANJI for c in second)):
            return False
        if (source_lang or "").startswith("ja"):
            # 「世界」「先生」等两种语言共用的汉字不能作为已有译文的证据。
            # 仅在下行出现明确的中文用字或常用短语时跳过。
            return bool(re.search(r"[你您们吗呢吧这说让请谢对见还为过么谁给听]|謝謝|早上好|没(?:关系|事|有|问题)", second))
        return _has_han(second) or (not second and _has_han(parts[0]))

    is_jp = source_lang and source_lang.startswith("ja")
    has_kana = any(0x3040 <= ord(c) <= 0x30FF for c in text)
    has_jp_specific = any(c in _JAPANESE_SPECIFIC_KANJI for c in text)

    has_foreign_words = (not (source_lang or "").startswith("zh")
                         and re.search(r"[A-Za-z]{2,}", text))
    if is_jp or has_kana or has_jp_specific or has_foreign_words:
        return False
    return _has_han(text)


# ── 文件工具 ──

def find_tool(name: str, base_dir: Path) -> Optional[str]:
    # 先在 base_dir 下查找，再在 base_dir/tools 下查找，最后回退到系统 PATH
    p = base_dir / name
    if p.exists():
        return str(p)
    p = base_dir / "tools" / name
    if p.exists():
        return str(p)
    which = shutil.which(name)
    return which if which else None


# ── 进度映射与跨文件总进度 ──


def make_post_mapper(post: Callable, start: float, end: float) -> Callable:
    """包装 post，将子阶段内部 0-100 映射到目标区间 [start, end]"""
    span = end - start

    def wrapped(msg):
        if isinstance(msg, dict) and msg.get("type") == "progress":
            pct = msg.get("percent", 0)
            msg = {**msg, "percent": start + (pct / 100.0) * span}
        post(msg)

    return wrapped





class OverallProgress:
    """跨文件的整体进度跟踪：当前第几个文件 + 整体完成比例 + 全部文件预计完成时间"""

    def __init__(self, total: int, transcribe_weight: float = 80.0):
        self.total = max(total, 1)
        self.transcribe_weight = max(0.0, min(100.0, transcribe_weight))
        self.translate_weight = 100.0 - self.transcribe_weight
        self._file_progress: list[float] = [0.0] * self.total
        self._progress_sum = 0.0
        self._file_weights: list[Optional[float]] = [None] * self.total
        self.current_idx = 0
        self.current_within = 0.0
        self.start_ts: Optional[float] = None

    def set_file_translation_only(self, idx: int) -> None:
        if 1 <= idx <= self.total:
            self._file_weights[idx - 1] = 0.0

    def start(self) -> None:
        self.start_ts = time.time()

    def tick(self, idx: int, pct: float, stage: str = "") -> float:
        file_idx = idx - 1
        tw = self._file_weights[file_idx] if self._file_weights[file_idx] is not None else self.transcribe_weight
        tlw = 100.0 - tw
        if stage in {"提取音频", "加载模型", "读取字幕", "转写中"}:
            within = pct * tw / 100.0
        elif stage == "转写完成":
            # 转写阶段结束，本文件进度至少走到转写权重上限
            within = tw
        elif stage == "翻译":
            within = tw + pct * tlw / 100.0
        elif stage in {"组织输出", "跳过", "完成"}:
            within = 100.0
        else:
            within = min(100.0, pct)
        # 转写与翻译分阶段回访同一文件，替换旧贡献而非重复累加。
        self._progress_sum = self._progress_sum - self._file_progress[file_idx] + within
        self._file_progress[file_idx] = within
        self.current_idx = idx
        self.current_within = within
        overall = self._progress_sum / self.total
        return max(0.0, min(100.0, overall))

    def set_complete(self) -> None:
        self._file_progress = [100.0] * self.total
        self._progress_sum = 100.0 * self.total
        self.current_idx = self.total
        self.current_within = 100.0

    def eta(self) -> Tuple[str, str]:
        if self.start_ts is None:
            return "--:--", "--:--"
        fraction = self._progress_sum / 100.0 / self.total
        return estimate_eta(self.start_ts, fraction) if fraction > 0 else ("--:--", "--:--")


