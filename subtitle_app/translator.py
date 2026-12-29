#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
翻译阶段编排：调用 TranslationClient，组装双语/纯译文，落盘与 MKV 内嵌
（注意：翻译客户端本身位于 translation.py，本模块仅负责 worker 侧流程编排）
"""
import filecmp
import json
import logging
import shutil
import sqlite3
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

from .checkpoints import CheckpointJournal
from .config import cfg
from .handoff import queue_video_history
from .srt_utils import (
    SUB_EXTS, PREVIEW_BLOCK_LIMIT, SentencePairs, SubtitleBlock, safe_stem, parse_srt, sanitize_blocks, write_srt,
    has_chinese, to_simplified,
    FileStamp, file_stamp, require_unchanged, publish_new_file, valid_saved_path, save_json, IGNORE_FILE,
    match_video_for_subtitle, split_bilingual_subtitles, collapse_repeated_letters,
)
from .translation import TranslationClient, TranslationStopped, IncompleteTranslation
from .muxer import SourceRetention, embed_subtitles_to_video
from .local_service import ensure_running, service_url_prefix

logger = logging.getLogger(__name__)


class PauseResponse:
    """用于工作线程与 UI 线程之间的暂停-确认通信"""
    def __init__(self):
        self.event = threading.Event()
        self.action = "embed"  # "embed" | "skip"
        self.modified_text: Optional[str] = None  # None 表示未修改
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True
        self.action = "skip"
        self.event.set()


# ── 备份目录：统一存到 logs/srt_backup（相对于项目根目录）──
_BACKUP_DIR = Path(__file__).resolve().parent.parent / "logs" / "srt_backup"

# ── 进度文件写锁 ──
# 并行翻译阶段多个 worker 同时收尾写 cache/.subtitle_ignore.json：
# 无锁读改写会互相覆盖（丢已完成条目），且共用 tmp 名写盘会抛异常中止整轮。
_progress_file_lock = threading.Lock()


def _copy_unique_backup(source: Path, backup_dir: Path, name: str) -> Path:
    """独占创建备份目标；同秒冲突继续递增，绝不覆盖已有副本。"""
    target = backup_dir / name
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    number = 0
    while True:
        try:
            destination = target.open("xb")
            break
        except FileExistsError:
            number += 1
            suffix = f"_{timestamp}" + (f"_{number}" if number > 1 else "")
            target = backup_dir / f"{Path(name).stem}{suffix}{Path(name).suffix}"
    try:
        with destination, source.open("rb") as original:
            shutil.copyfileobj(original, destination)
        if not filecmp.cmp(source, target, shallow=False):
            raise OSError("备份内容校验失败")
    except OSError:
        target.unlink(missing_ok=True)
        raise
    return target


def load_history(path: Path, *, for_update: bool = False) -> dict:
    """兼容早期对象数组，丢弃无效路径，保留其它有效条目。"""
    damaged = False
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        data = {}
    except OSError:
        if for_update:
            raise
        logger.warning("历史无法读取，保留原件：%s", path)
        data = {}
    else:
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except (ValueError, RecursionError):
            damaged = True
            data = {}
    if not isinstance(data, dict):
        damaged = True
        data = {}
    for key in ("done", "ignored"):
        values = data.get(key)
        paths = []
        for value in values if isinstance(values, list) else ():
            value = value.get("path") if isinstance(value, dict) else value
            if valid_saved_path(value):
                paths.append(value)
        if key in data and (not isinstance(values, list) or len(paths) != len(values)):
            damaged = True
        data[key] = paths
    if not isinstance(data.get("outputs"), dict):
        damaged |= "outputs" in data
        data["outputs"] = {}
    if damaged and for_update:
        if path.read_bytes() != raw:
            raise OSError("历史已被外部修改，保留原件")
        backup = _copy_unique_backup(path, path.parent, "history.recovery.json")
        logger.warning("历史异常，原件已备份到 %s", backup)
    return data


def _record_progress(work_dir, item: Path, output: Optional[Path] = None,
                     opts: Optional[dict] = None) -> None:
    """记录已处理文件到 cache/.subtitle_ignore.json（加锁，防并行覆盖丢条目）"""
    with _progress_file_lock:
        progress_file = Path(work_dir) / IGNORE_FILE
        progress_data = load_history(progress_file, for_update=True)
        done_list = progress_data["done"]
        abs_path = str(item.resolve())
        if abs_path not in done_list:
            done_list.append(abs_path)
        if output is not None and opts is not None:
            translated = opts.get("translate_enabled", True)
            progress_data["outputs"][abs_path] = {
                "path": str(output.resolve()),
                "source_stamp": opts.get("_input_stamp") or (file_stamp(item) if item.is_file() else None),
                "output_stamp": opts.get("_output_stamp") or file_stamp(output),
                "translated": translated,
                "target_lang": opts.get("target_lang", "zh") if translated else None,
                "translation_only": opts.get("translation_only", False) if translated else False,
            }
        # 清理历史里遗留的费用字段（功能已移除）
        progress_data.pop("file_cost", None)
        save_json(progress_file, progress_data)


def _prune_backups(backup_dir: Path, max_files: int) -> None:
    """保留最近 max_files 份 SRT 备份，超出部分按修改时间删除最旧的。

    防止 logs/srt_backup 无限膨胀；max_files<=0 表示不清理。
    """
    if max_files <= 0:
        return
    try:
        files = sorted(backup_dir.glob("*.srt"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    for old in files[max_files:]:
        try:
            old.unlink(missing_ok=True)
        except OSError:
            pass


def _preview_translation(src: str, t: str) -> str:
    """翻译预览译文列文本。

    双语模式下 final_texts 元素已是"原文\\n译文"合并文本（见 translate_stage），
    若译文行以原文开头则去掉原文前缀，避免预览表格译文列重复显示原文。
    """
    if "\n" in t:
        head, _, tail = t.partition("\n")
        if head.strip() == src.strip():
            return tail.strip()
    return t.strip()


def _paired_preview_text(blocks: Iterable[SubtitleBlock], translations: Iterable[str]) -> str:
    rows = []
    for block, translation in zip(blocks, translations):
        source = " ".join(line.strip() for line in block.text.splitlines() if line.strip())
        rows.append(f"{block.index}\n{block.timing}\n{source}\n{translation}".rstrip())
    return "\n\n".join(rows)


def translate_stage(result: dict, opts: dict, post: Callable) -> None:
    """翻译阶段入口：消费转写结果，执行翻译+整理输出"""
    post({"type": "translate_status", "file": result["item"].name,
          "idx": result["idx"], "total": result["total"]})
    translate_only(
        result["source_srt"], result["output_dir"], result["item"],
        result["idx"], result["total"],
        {**opts, "_detected_lang": result["detected_lang"],
         "_ffmpeg": result.get("_ffmpeg"), "_input_stamp": result.get("_input_stamp")},
        post,
    )


def _prepare_translation_service(post: Callable, stop_check: Optional[Callable[[], bool]]) -> None:
    """有缓存未命中的句子时才检查服务，启动期间只轮询停止信号。"""
    post({"type": "log", "message": "检查本地 Hy-MT3 服务…", "level": "INFO"})
    ok, detail, first = ensure_running(stop_check=stop_check, on_progress=lambda sec: post({
        "type": "log",
        "message": f"正在启动本地模型服务… 已等待 {sec}s（首次加载通常 10~60 秒）",
        "level": "INFO",
    }))
    if stop_check and stop_check():
        raise TranslationStopped()
    if not ok:
        raise RuntimeError(f"本地模型服务不可用：{detail}。"
                           f"请检查 tools\\llama-cpp 与 models\\hy-mt3 目录是否完整，"
                           f"或确认 {service_url_prefix()} 未被其它程序占用。")
    if first:
        post({"type": "log", "message": "本地 Hy-MT3 服务已自动启动（首次加载模型需数秒），开始翻译",
              "level": "INFO"})


def _translate_cues(blocks: list[SubtitleBlock], source_srt: Path, item: Path,
                    detected_lang: str, opts: dict, post: Callable,
                    sentence_pairs: Optional[SentencePairs] = None) -> tuple[list[str], set[int], int]:
    """只提交需要翻译的字幕，返回与原文对齐的译文、回退行号及缓存大小。"""
    work_dir = Path(opts["work_dir"])
    translation_only = opts.get("translation_only", False)
    is_stopped = opts.get("_is_stopped")
    post({"type": "log", "message": f"开始翻译（{len(blocks)} 条字幕）...", "level": "INFO"})
    cache_path = work_dir / "cache" / ".subtitle_translation_cache.json"
    # 首次翻译也需要提供断点路径，成功发布后才清除。
    state_path = source_srt.with_name(source_srt.stem + ".translate_state.json")
    if state_path.exists():
        post({"type": "log", "message": "发现断点续翻文件，将校验原文和翻译设置", "level": "INFO"})
    target_lang = opts.get("target_lang", "zh")
    need_translate_idx = [i for i, block in enumerate(blocks)
                          if not (target_lang.startswith("zh") and has_chinese(block.text, detected_lang))]
    skipped = len(blocks) - len(need_translate_idx)
    if skipped:
        post({"type": "log", "message": f"检测到 {skipped} 条已有中文翻译，跳过翻译", "level": "INFO"})

    preview_blocks = blocks[:PREVIEW_BLOCK_LIMIT]

    def show_translation_preview(translations=()):
        translated = dict(zip(need_translate_idx, translations))
        post({"type": "translation_preview", "file": str(item), "total_segments": len(blocks),
              "message": _paired_preview_text(
            preview_blocks, (translated.get(i, "") for i in range(len(preview_blocks))))})

    show_translation_preview()

    # 服务加载期间不要在服务锁内等待 UI 恢复。正常批次仍在暂停检查点等待。
    stop_requested = opts.get("_stop_requested", is_stopped)
    client = TranslationClient(
        cache_path, post, batch_size=opts.get("translation_batch_size", cfg.translation.batch_size or 20),
        target_lang=target_lang, send_all=opts.get("send_all", False),
        name_translations=opts.get("name_glossaries", {}).get(target_lang, {}),
        prepare_service=lambda: _prepare_translation_service(post, stop_requested),
    )
    zh_texts = [block.text for block in blocks]
    if not need_translate_idx:
        return zh_texts, set(), client.get_cache_size()

    fallback_indexes: set[int] = set()
    try:
        need_texts = client.translate_blocks(
            [blocks[i] for i in need_translate_idx], detected_lang, not translation_only, state_path,
            stop_check=is_stopped, fallback_indexes=fallback_indexes, on_preview=show_translation_preview,
            sentence_pairs=sentence_pairs)
    except IncompleteTranslation as e:
        partial_texts = [b.text for b in blocks]
        for i, text in zip(need_translate_idx, e.texts):
            partial_texts[i] = collapse_repeated_letters(text)
        if not translation_only:
            partial_blocks, partial_texts = split_bilingual_subtitles(
                blocks, partial_texts, collapse_repeats=True)
        else:
            partial_blocks = blocks
        # 即使没有 .delta，独立的转写快照也可能是唯一副本。部分译文始终另存。
        with tempfile.NamedTemporaryFile(dir=source_srt.parent, prefix=source_srt.stem + ".",
                                         suffix=".translated.partial.srt", delete=False) as tmp:
            partial_path = Path(tmp.name)
        write_srt(partial_path, partial_blocks, partial_texts)
        post({"type": "preview", "partial": True, "file": str(item), "source_path": str(partial_path),
              "total_segments": len(partial_blocks), "message": partial_path.read_text(encoding="utf-8-sig")})
        post({"type": "log", "level": "WARNING",
              "message": f"{e}；部分字幕保存至 {partial_path.name}，已暂停内嵌与清理"})
        post({"type": "output_path", "path": str(partial_path.resolve())})
        raise
    for j, i in enumerate(need_translate_idx):
        zh_texts[i] = collapse_repeated_letters(need_texts[j])
    return zh_texts, {need_translate_idx[i] for i in fallback_indexes}, client.get_cache_size()


def translate_only(source_srt: Path, output_dir: Path, item: Path,
                   idx: int, total: int, opts: dict, post: Callable) -> None:
    """只执行翻译+输出，不转写 — 用于断点续翻"""
    translate_enabled = opts.get("translate_enabled", True)
    translation_only = opts.get("translation_only", False)
    language = opts["language"]
    detected_lang = opts.get("_detected_lang", language)
    is_stopped = opts.get("_is_stopped")

    if is_stopped and is_stopped():
        return

    if not source_srt.is_file():
        raise FileNotFoundError(f"源字幕不存在，无法继续处理：{source_srt}")
    inputs = {source_srt: file_stamp(source_srt)}
    if item != source_srt and (opts.get("_input_stamp") or item.is_file()):
        inputs[item] = opts.get("_input_stamp") or file_stamp(item)
        require_unchanged(inputs)

    post({"type": "log", "message": f"解析字幕: {source_srt.name}", "level": "INFO"})
    blocks = parse_srt(source_srt)
    for block in blocks:
        block.text = collapse_repeated_letters(block.text)
    sanitize_blocks(blocks)  # 过滤空文本条目
    if not blocks:
        raise ValueError(f"字幕没有有效区块，请检查格式或编码: {source_srt}")

    if is_stopped and is_stopped():
        return

    if translate_enabled:
        sentence_pairs = None if translation_only else {}
        try:
            zh_texts, fallback_rows, cache_size = _translate_cues(
                blocks, source_srt, item, detected_lang, opts, post, sentence_pairs)
        except TranslationStopped:
            # 本文件保留在队列，最终状态由 pipeline 统一发送。
            return

        simplify_chinese = (opts.get("target_lang", "zh").startswith("zh")
                            and (detected_lang or language).startswith("zh"))
        if translation_only:
            final_texts = zh_texts
        elif not simplify_chinese:
            missing_zh = sum(not (zh or "").strip() for zh in zh_texts)
            original_count = len(blocks)
            source_indexes = [] if fallback_rows else None
            blocks, final_texts = split_bilingual_subtitles(
                blocks, zh_texts, source_indexes=source_indexes, collapse_repeats=True,
                sentence_pairs=sentence_pairs)
            if source_indexes is not None:
                fallback_rows = {row for row, source_index in enumerate(source_indexes) if source_index in fallback_rows}
            if missing_zh:
                post({
                    "type": "log",
                    "message": f"⚠ 仍有 {missing_zh}/{original_count} 条字幕无有效译文（已保留原文）",
                    "level": "WARNING",
                })
        else:
            final_texts = zh_texts

        if simplify_chinese:
            post({"type": "log", "message": "检测到中文源，转换为简体中文...", "level": "INFO"})
            final_texts = [collapse_repeated_letters(to_simplified(t)) for t in final_texts]

        preview_texts = (
            "" if b.text.strip() == text.strip() else _preview_translation(b.text, text)
            for b, text in zip(blocks, final_texts)
        )
        post({"type": "preview", "message": _paired_preview_text(blocks, preview_texts),
              "translation_only": translation_only, "total_segments": len(blocks),
              "fallback_rows": sorted(fallback_rows), "paired_preview": True, "file": str(item)})

    else:
        cache_size = 0
        final_texts = [block.text for block in blocks]
        # 预览也会被分页编辑器另存，单语字幕必须保留原始换行且只出现一次。
        preview = "\n\n".join(f"{b.index}\n{b.timing}\n{b.text}" for b in blocks)
        post({"type": "preview", "message": preview, "paired_preview": False, "file": str(item)})
        post({"type": "log", "message": "AI 翻译已关闭，使用原文字幕嵌入", "level": "INFO"})

    if is_stopped and is_stopped():
        return

    directory = Path(tempfile.mkdtemp(prefix=".subtitle_output_", dir=source_srt.parent))
    translated_srt = directory / "translated.srt"
    try:
        require_unchanged(inputs)
        write_srt(translated_srt, blocks, final_texts)
        inputs[translated_srt] = file_stamp(translated_srt)
        _finish_output(source_srt, translated_srt, output_dir, item, idx, total, opts, post,
                       blocks, final_texts, cache_size, inputs)
    finally:
        # 暂停期间用户可能改写工作字幕。只移除本次生成且未被改动的文件和空目录。
        try:
            if translated_srt in inputs and translated_srt.exists():
                require_unchanged({translated_srt: inputs[translated_srt]})
                translated_srt.unlink()
            directory.rmdir()
        except (OSError, RuntimeError) as error:
            post({"type": "log", "level": "WARNING", "message": f"已保留字幕工作目录 {directory}：{error}"})


def _confirm_embed(item: Path, blocks: list[SubtitleBlock], final_texts: list[str],
                   post: Callable, is_stopped: Optional[Callable[[], bool]]) -> PauseResponse:
    # 读取翻译后的字幕全文用于预览
    pause_text = "\n\n".join(
        f"{b.index}\n{b.timing}\n{t}"
        for b, t in zip(blocks, final_texts)
    )
    pause_resp = PauseResponse()
    post({
        "type": "pause_before_embed",
        "text": pause_text,
        "file_name": item.name,
        "response": pause_resp,
    })
    # 等待用户确认（最长 1 小时）
    deadline = time.monotonic() + 3600
    while not pause_resp.event.wait(timeout=0.2):
        if is_stopped and is_stopped():
            pause_resp.cancel()
            return pause_resp
        if time.monotonic() >= deadline:
            post({"type": "log", "message": "等待用户确认超时，自动继续嵌入", "level": "WARNING"})
            break
    if is_stopped and is_stopped():
        pause_resp.cancel()
    return pause_resp


def _publish_sidecar(out_dir: Path, item_stem: str, source_srt: Path, translated_srt: Path,
                     backups_ready: Callable[[], bool], post: Callable) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    final_srt = out_dir / f"{item_stem}.srt"

    # 仅在原稿有可验证的副本时替换它。其它已有输出一律避让。
    if final_srt == source_srt and backups_ready():
        translated_srt.replace(final_srt)
        return final_srt
    try:
        publish_new_file(translated_srt, final_srt)
    except FileExistsError:
        # 输出与备份分开处理，备份目录不可写时依然可以在媒体目录发布。
        with tempfile.NamedTemporaryFile(dir=out_dir, prefix=f"{item_stem}.translated.",
                                         suffix=".srt", delete=False) as reserved:
            final_srt = Path(reserved.name)
        try:
            translated_srt.replace(final_srt)
        except OSError:
            final_srt.unlink(missing_ok=True)
            raise
        post({"type": "log", "message": f"保留已有字幕，另存为 {final_srt.name}", "level": "WARNING"})
    return final_srt


def _finish_output(source_srt: Path, translated_srt: Path, output_dir: Path, item: Path,
                   idx: int, total: int, opts: dict, post: Callable,
                   blocks: list[SubtitleBlock], final_texts: list[str], cache_size: int,
                   inputs: dict[Path, FileStamp]) -> None:
    language = opts["language"]
    ffmpeg = opts.get("_ffmpeg")
    is_stopped = opts.get("_is_stopped")
    item_stem = safe_stem(item.name)
    input_stamp = inputs.get(item)
    is_video = item.suffix.lower() in set(cfg.srt.video_exts)

    def backup(path: Path, name: str, label: str) -> Optional[Path]:
        try:
            _BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            copy = _copy_unique_backup(path, _BACKUP_DIR, name)
            _prune_backups(_BACKUP_DIR, opts.get("backup_max_files", 50))
            post({"type": "log", "message": f"{label}已备份至 logs/srt_backup/{copy.name}", "level": "INFO"})
            return copy
        except OSError as error:
            post({"type": "log", "message": f"备份{label}失败，保留源文件：{error}", "level": "WARNING"})
            return None

    original_copy = backup(source_srt, f"{safe_stem(source_srt.name)}{source_srt.suffix}", "原文字幕")
    output_copy = backup(translated_srt, f"{item_stem}.translated.srt", "翻译字幕")

    pause_resp: Optional[PauseResponse] = None
    if is_video and ffmpeg and opts.get("pause_before_embed", False) and translated_srt.exists():
        pause_resp = _confirm_embed(item, blocks, final_texts, post, is_stopped)
        if pause_resp.cancelled:
            return
        if pause_resp.action == "skip":
            post({"type": "log", "message": "用户选择跳过嵌入，仅保留外挂字幕", "level": "INFO"})
        if pause_resp.modified_text is not None:
            # 确认嵌入、主动保留外挂和失败回退都使用用户最后确认的版本。
            require_unchanged(inputs)
            translated_srt.write_text(pause_resp.modified_text, encoding="utf-8")
            inputs[translated_srt] = file_stamp(translated_srt)
            output_copy = backup(translated_srt, f"{item_stem}.edited.srt", "修改后的字幕")
            post({"type": "preview", "message": pause_resp.modified_text, "paired_preview": False, "file": str(item)})
            post({"type": "log", "message": "使用修改后的字幕输出", "level": "INFO"})

    # ── 优先尝试内嵌字幕到 MKV ──
    # 视频文件：直接内嵌自身；字幕文件：找同名视频（找不到则只输出外挂字幕）
    if is_stopped and is_stopped():
        return

    def backups_ready() -> bool:
        try:
            return bool(original_copy and output_copy and
                        filecmp.cmp(original_copy, source_srt, shallow=False) and
                        filecmp.cmp(output_copy, translated_srt, shallow=False))
        except OSError:
            return False

    video_path = None
    if ffmpeg and translated_srt.exists() and not (pause_resp and pause_resp.action == "skip"):
        if is_video:
            video_path = item if item.exists() else output_dir / item.name
        elif item.suffix.lower() in SUB_EXTS:
            video_path = match_video_for_subtitle(item, item.parent)

    output = None
    require_unchanged(inputs)
    if video_path:
        if video_path not in inputs:
            inputs[video_path] = file_stamp(video_path)
        retention = SourceRetention()
        mkv_path, trusted = embed_subtitles_to_video(
            video_path, translated_srt, ffmpeg, post,
            register_proc=opts.get("_register_proc"),
            unregister_proc=opts.get("_unregister_proc"), stop_check=is_stopped, keep_unverified=False,
            retention=retention)
        # is_stopped 也可能等待暂停恢复，必须先记录刚刚验证过的成品。
        if trusted and mkv_path and mkv_path.is_file():
            inputs[mkv_path] = file_stamp(mkv_path)
            output = mkv_path
        if is_stopped and is_stopped():
            return
        if output is not None:
            require_unchanged(inputs)
            post({"type": "output_path", "path": str(output.resolve())})
            post({"type": "log", "message": f"✓ 内嵌字幕 MKV 完成: {output.name}", "level": "INFO"})
            if is_stopped and is_stopped():
                return
            require_unchanged(inputs)
            if retention.reason:
                post({"type": "log", "message": retention.reason, "level": "WARNING"})
            elif not backups_ready():
                post({"type": "log", "message": "备份不完整，保留原视频及源字幕", "level": "WARNING"})
            else:
                # 保留两种入口原有的清理顺序，每次删除前都检查停止。
                cleanup = [(translated_srt, "翻译临时字幕"), (source_srt, "原文字幕"), (video_path, "原视频")]
                if not is_video:
                    cleanup = [(video_path, "原视频"), (source_srt, "翻译字幕"), (translated_srt, "翻译临时字幕")]
                _cleanup_files(post, cleanup, inputs, stop_check=is_stopped)
        else:
            post({"type": "log", "message": "内嵌失败或验证未通过，保留原件并回退外挂字幕", "level": "WARNING"})
    if is_stopped and is_stopped():
        return
    # ── 内嵌失败或非视频 → 整理输出外挂字幕 ──
    if output is None:
        post({"type": "progress", "percent": 100, "stage": "组织输出", "idx": idx, "total": total})
        post({"type": "log", "message": "正在整理输出文件...", "level": "INFO"})
        require_unchanged(inputs)
        output = _publish_sidecar(output_dir, item_stem, source_srt, translated_srt, backups_ready, post)
        inputs[output] = inputs.pop(translated_srt)
        post({"type": "progress", "percent": 100, "stage": "完成",
              "detail": f"字幕保存至: {output}", "idx": idx, "total": total})
        post({"type": "output_path", "path": str(output.resolve())})

    require_unchanged(inputs)
    # ── 记录进度 ──
    if opts.get("translate_enabled", True):
        state_path = source_srt.with_name(source_srt.stem + ".translate_state.json")
        try:
            if state_path.exists():
                state_path.unlink()
                post({"type": "log", "message": "翻译状态文件已清除", "level": "INFO"})
            CheckpointJournal(state_path).clear()
        except OSError as e:
            logger.warning("删除翻译状态文件失败: %s", e)
    try:
        _record_progress(opts["work_dir"], item, output,
                         {**opts, "_input_stamp": input_stamp, "_output_stamp": inputs[output]})
    except OSError as error:
        post({"type": "log", "level": "WARNING",
              "message": f"输出已完成，但保存完成记录失败，重试时可能重新处理：{error}"})
    if is_video and opts.get("translate_enabled", True):
        try:
            video = output if output.suffix.lower() == ".mkv" else item
            queue_video_history(Path(opts["work_dir"]), item, video)
        except (OSError, sqlite3.Error, ValueError) as error:
            post({"type": "log", "level": "WARNING",
                  "message": f"字幕已完成，但写入下载历史失败：{error}"})
    # 上报真实翻译完成计数（pipeline 提供回调；旧实现用文件序号，并行下失真）
    bump_translated = opts.get("_bump_translated")
    if bump_translated:
        try:
            bump_translated(cache_size)
        except Exception as e:
            logger.warning("上报翻译完成计数失败: %s", e)
    post({"type": "language", "message": f"语言：{language}"})
    post({"type": "file_completed", "path": str(item)})


def _safe_unlink(path: Path, post: Callable = None, label: str = "") -> None:
    """安全删除文件，带日志"""
    try:
        path.unlink(missing_ok=True)
        if post and label:
            post({"type": "log", "message": f"{label}已删除: {path.name}", "level": "INFO"})
    except OSError as e:
        logger.warning("删除%s失败: %s", label or path.name, e)
        if post:
            post({"type": "log", "message": f"警告：{label}删除失败: {e}", "level": "WARNING"})


def _cleanup_files(post: Callable, paths: list, inputs: dict[Path, FileStamp], stop_check=None) -> None:
    """批量安全删除文件"""
    for p, label in paths:
        if stop_check and stop_check():
            return
        require_unchanged(inputs)
        if p and p.exists():
            _safe_unlink(p, post, label)
            inputs.pop(p, None)
