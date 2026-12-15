#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
翻译阶段编排：调用 TranslationClient，组装双语/纯译文，落盘与 MKV 内嵌
（注意：翻译客户端本身位于 translation.py，本模块仅负责 worker 侧流程编排）
"""
import filecmp
import logging
import shutil
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

from .config import cfg
from .srt_utils import (
    SUB_EXTS, PREVIEW_BLOCK_LIMIT, SubtitleBlock, safe_stem, parse_srt, sanitize_blocks, write_srt,
    seconds_to_srt_time, has_chinese, to_simplified,
    load_json, save_json, IGNORE_FILE,
    match_video_for_subtitle, split_bilingual_subtitles, collapse_repeated_letters,
)
from .translation import TranslationClient, TranslationStopped, IncompleteTranslation
from .muxer import embed_subtitles_to_video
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


def load_history(path: Path) -> dict:
    """兼容早期对象数组，丢弃无效路径，保留其它有效条目。"""
    data = load_json(path, {})
    if not isinstance(data, dict):
        data = {}
    for key in ("done", "ignored"):
        values = data.get(key)
        paths = []
        for value in values if isinstance(values, list) else ():
            value = value.get("path") if isinstance(value, dict) else value
            if isinstance(value, str) and value.strip() and "\x00" not in value:
                paths.append(value)
        data[key] = paths
    if not isinstance(data.get("outputs"), dict):
        data["outputs"] = {}
    return data


def _record_progress(work_dir, item: Path, output: Optional[Path] = None,
                     opts: Optional[dict] = None) -> None:
    """记录已处理文件到 cache/.subtitle_ignore.json（加锁，防并行覆盖丢条目）"""
    with _progress_file_lock:
        progress_file = Path(work_dir) / IGNORE_FILE
        progress_data = load_history(progress_file)
        done_list = progress_data["done"]
        abs_path = str(item.resolve())
        if abs_path not in done_list:
            done_list.append(abs_path)
        if output is not None and opts is not None:
            translated = opts.get("translate_enabled", True)
            progress_data["outputs"][abs_path] = {
                "path": str(output.resolve()),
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
         "_ffmpeg": result.get("_ffmpeg")},
        post,
    )


def translate_only(source_srt: Path, output_dir: Path, item: Path,
                   idx: int, total: int, opts: dict, post: Callable) -> None:
    """只执行翻译+输出，不转写 — 用于断点续翻"""
    work_dir = Path(opts["work_dir"])
    translate_enabled = opts.get("translate_enabled", True)
    translation_only = opts.get("translation_only", False)
    language = opts["language"]
    detected_lang = opts.get("_detected_lang", language)
    is_stopped = opts.get("_is_stopped")

    if is_stopped and is_stopped():
        return

    if not source_srt.is_file():
        raise FileNotFoundError(f"源字幕不存在，无法继续处理：{source_srt}")

    post({"type": "log", "message": f"解析字幕: {source_srt.name}", "level": "INFO"})
    blocks = parse_srt(source_srt)
    for block in blocks:
        block.text = collapse_repeated_letters(block.text)
    sanitize_blocks(blocks)  # 过滤空文本条目
    if not blocks:
        raise ValueError(f"字幕没有有效区块，请检查格式或编码: {source_srt}")

    if is_stopped and is_stopped():
        return

    fallback_rows = set()
    if translate_enabled:
        post({"type": "log", "message": f"开始翻译（{len(blocks)} 条字幕）...", "level": "INFO"})
        cache_path = work_dir / "cache" / ".subtitle_translation_cache.json"
        # 始终传入 state_path：state 文件由 translate_blocks 在首批落盘时创建，
        # 若只在"已存在"时才传，文件永远不会被创建，断点续翻就成了死功能。
        # 翻译成功后由下方清理逻辑删除；中断时保留供下次续翻。
        state_path = source_srt.with_name(source_srt.stem + ".translate_state.json")
        if state_path.exists():
            post({"type": "log", "message": "发现断点续翻文件，将校验原文和翻译设置", "level": "INFO"})
        already_translated_idx = set()
        need_translate_idx = []
        for i, block in enumerate(blocks):
            if opts.get("target_lang", "zh").startswith("zh") and has_chinese(block.text, detected_lang):
                already_translated_idx.add(i)
            else:
                need_translate_idx.append(i)

        if already_translated_idx:
            post({"type": "log", "message": f"检测到 {len(already_translated_idx)} 条已有中文翻译，跳过翻译", "level": "INFO"})

        preview_blocks = blocks[:PREVIEW_BLOCK_LIMIT]

        def show_translation_preview(translations=()):
            translated = dict(zip(need_translate_idx, translations))
            post({"type": "translation_preview", "file": str(item), "message": _paired_preview_text(
                preview_blocks, (translated.get(i, "") for i in range(len(preview_blocks))))})

        show_translation_preview()

        # 本地 llama-server 以 --parallel 1 运行：批次并发固定 1，
        # 多线程并发只会排队等待，还有把请求拖过 API 超时的风险
        send_all = opts.get("send_all", False)
        # 后端在任务开始前冻结批大小，处理中不回读设置。
        # 否则配置保存/重载会让同一任务的后续文件使用不同批大小。
        _bs = opts.get("translation_batch_size", cfg.translation.batch_size or 20)
        client = TranslationClient(cache_path, post,
                                   batch_size=_bs,
                                   target_lang=opts.get("target_lang", "zh"),
                                    send_all=send_all,
                                    name_translations=opts.get("name_glossaries", {}).get(
                                        opts.get("target_lang", "zh"), {}))
        cache_size = 0
        try:
            if need_translate_idx:
                # 只在确有待翻译字幕时加载模型；中文转换和已有译文无需服务。
                post({"type": "log", "message": "检查本地 Hy-MT2 服务…", "level": "INFO"})
                ok, detail, first = ensure_running(on_progress=lambda sec: post({
                    "type": "log",
                    "message": f"正在启动本地模型服务… 已等待 {sec}s（首次加载通常 10~60 秒）",
                    "level": "INFO",
                }))
                if not ok:
                    post({"type": "log", "message": f"本地模型服务不可用：{detail}。"
                                                    f"请检查 tools\\llama-cpp 与 models\\hy-mt2 目录是否完整，或确认 {service_url_prefix()} 未被其它程序占用。",
                          "level": "ERROR"})
                    raise RuntimeError(f"本地模型服务不可用：{detail}")
                if first:
                    post({"type": "log", "message": "本地 Hy-MT2 服务已自动启动（首次加载模型需数秒），开始翻译", "level": "INFO"})
                need_blocks = [blocks[i] for i in need_translate_idx]
                is_bilingual = not translation_only
                fallback_indexes: set[int] = set()
                need_texts = client.translate_blocks(need_blocks, detected_lang,
                                                     is_bilingual, state_path,
                                                     stop_check=is_stopped,
                                                     fallback_indexes=fallback_indexes,
                                                     on_preview=show_translation_preview)
                fallback_rows = {need_translate_idx[index] for index in fallback_indexes}
                zh_texts = [""] * len(blocks)
                for j, i in enumerate(need_translate_idx):
                    zh_texts[i] = collapse_repeated_letters(need_texts[j])
                for i in already_translated_idx:
                    zh_texts[i] = blocks[i].text
            else:
                zh_texts = [b.text for b in blocks]
            cache_size = client.get_cache_size()
        except IncompleteTranslation as e:
            partial_texts = [b.text for b in blocks]
            for i, text in zip(need_translate_idx, e.texts):
                partial_texts[i] = collapse_repeated_letters(text)
            if not translation_only:
                partial_blocks, partial_texts = split_bilingual_subtitles(
                    blocks, partial_texts, collapse_repeats=True)
            else:
                partial_blocks = blocks
            partial_path = source_srt.with_name(source_srt.stem + ".partial.srt")
            write_srt(partial_path, partial_blocks, partial_texts)
            post({"type": "log", "level": "WARNING",
                  "message": f"{e}；部分字幕保存至 {partial_path.name}，已暂停内嵌与清理"})
            post({"type": "output_path", "path": str(partial_path.resolve())})
            raise
        except TranslationStopped:
            # 用户停止：静默结束本文件（不写输出、不算失败；done 由 pipeline 统一发）
            return
        except RuntimeError as e:
            post({"type": "log", "level": "ERROR", "message": f"断点续翻失败: {e}", "trace": ""})
            raise

        is_chinese_source = detected_lang and (detected_lang.startswith("zh") or language == "zh")
        if translation_only:
            final_texts = zh_texts
        elif not is_chinese_source:
            missing_zh = sum(not (zh or "").strip() for zh in zh_texts)
            original_count = len(blocks)
            source_indexes = [] if fallback_rows else None
            blocks, final_texts = split_bilingual_subtitles(
                blocks, zh_texts, source_indexes=source_indexes, collapse_repeats=True)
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

        if is_chinese_source:
            post({"type": "log", "message": "检测到中文源，转换为简体中文...", "level": "INFO"})
            final_texts = [collapse_repeated_letters(to_simplified(t)) for t in final_texts]

        preview_texts = (
            "" if i in fallback_rows and b.text.strip() == text.strip() else _preview_translation(b.text, text)
            for i, (b, text) in enumerate(zip(blocks, final_texts))
        )
        post({"type": "preview", "message": _paired_preview_text(blocks, preview_texts),
              "fallback_rows": sorted(fallback_rows), "paired_preview": True, "file": str(item)})

    else:
        cache_size = 0
        final_texts = [block.text for block in blocks]
        # 标准 SRT 块结构（序号/时间/原文/译文），供预览表格解析；单语模式译文列即原文
        preview_lines = []
        for b, t in zip(blocks, final_texts):
            preview_lines.append(str(b.index))
            preview_lines.append(b.timing)
            preview_lines.append(b.text)
            preview_lines.append(t)
            preview_lines.append("")
        post({"type": "preview", "message": "\n".join(preview_lines), "paired_preview": True})
        post({"type": "log", "message": "AI 翻译已关闭，使用原文字幕嵌入", "level": "INFO"})

    if is_stopped and is_stopped():
        return

    with tempfile.TemporaryDirectory(prefix=".subtitle_output_", dir=source_srt.parent) as directory:
        translated_srt = Path(directory) / "translated.srt"
        write_srt(translated_srt, blocks, final_texts)
        _finish_output(source_srt, translated_srt, output_dir, item, idx, total, opts, post,
                       blocks, final_texts, cache_size)


def _finish_output(source_srt: Path, translated_srt: Path, output_dir: Path, item: Path,
                   idx: int, total: int, opts: dict, post: Callable,
                   blocks: list[SubtitleBlock], final_texts: list[str], cache_size: int) -> None:
    language = opts["language"]
    ffmpeg = opts.get("_ffmpeg")
    is_stopped = opts.get("_is_stopped")
    item_stem = safe_stem(item.name)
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

    # ── 嵌入前暂停，供用户预览/编辑 ──
    pause_resp: Optional[PauseResponse] = None
    if is_video and ffmpeg and opts.get("pause_before_embed", False):
        srt_for_embed_pause = translated_srt if (translated_srt and translated_srt.exists()) else None
        if srt_for_embed_pause:
            # 读取翻译后的字幕全文用于预览
            pause_text = "\n\n".join(
                f"{b.index}\n{seconds_to_srt_time(b.start)} --> {seconds_to_srt_time(b.end)}\n{t}"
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
                    return
                if time.monotonic() >= deadline:
                    post({"type": "log", "message": "等待用户确认超时，自动继续嵌入", "level": "WARNING"})
                    break
            if is_stopped and is_stopped():
                pause_resp.cancel()
                return
            if pause_resp.action == "skip":
                post({"type": "log", "message": "用户选择跳过嵌入，仅保留外挂字幕", "level": "INFO"})
                # pause_resp.action 保持 "skip"，下游条件会正确处理
            elif pause_resp.modified_text is not None:
                # 嵌入和失败回退共用用户确认的版本。
                translated_srt.write_text(pause_resp.modified_text, encoding="utf-8")
                output_copy = backup(translated_srt, f"{item_stem}.edited.srt", "修改后的字幕")
                post({"type": "log", "message": "使用修改后的字幕嵌入", "level": "INFO"})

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

    mkv_ok = False
    if is_video and ffmpeg and pause_resp is not None and pause_resp.action == "skip":
        pass  # 用户选择跳过嵌入
    elif is_video and ffmpeg:
        video_path = item if item.exists() else (output_dir / item.name)
        srt_for_embed = translated_srt if (translated_srt and translated_srt.exists()) else None
        if srt_for_embed:
            mkv_path, mkv_trusted = embed_subtitles_to_video(
                video_path, srt_for_embed, ffmpeg, post,
                register_proc=opts.get("_register_proc"),
                unregister_proc=opts.get("_unregister_proc"), stop_check=is_stopped)
            if is_stopped and is_stopped():
                return
            if mkv_path and mkv_path.exists():
                if mkv_trusted:
                    mkv_ok = True
                    post({"type": "output_path", "path": str(mkv_path.resolve())})
                    post({"type": "log", "message": f"✓ 内嵌字幕 MKV 完成: {mkv_path.name}", "level": "INFO"})
                    if is_stopped and is_stopped():
                        return
                    if not backups_ready():
                        post({"type": "log", "message": "备份不完整，保留原视频及源字幕", "level": "WARNING"})
                    else:
                        # 清理临时文件
                        _cleanup_files(post, [(translated_srt, "翻译临时字幕"), (source_srt, "原文字幕")],
                                       stop_check=is_stopped)
                        if is_stopped and is_stopped():
                            return
                        if video_path.exists():
                            _safe_unlink(video_path, post, "原视频")
                else:
                    post({"type": "log", "message": "⚠️ 内嵌异常，已保留原文件（时长验证未通过，回退外挂字幕）", "level": "ERROR"})
                    try:
                        mkv_path.unlink(missing_ok=True)
                    except OSError:
                        pass
    elif item.suffix.lower() in SUB_EXTS and ffmpeg:
        # 已有字幕翻译：尝试匹配同名视频做内嵌
        matched_video = match_video_for_subtitle(item, item.parent)
        srt_for_embed = translated_srt if (translated_srt and translated_srt.exists()) else None
        if matched_video and srt_for_embed:
            mkv_path, mkv_trusted = embed_subtitles_to_video(
                matched_video, srt_for_embed, ffmpeg, post,
                register_proc=opts.get("_register_proc"),
                unregister_proc=opts.get("_unregister_proc"), stop_check=is_stopped)
            if is_stopped and is_stopped():
                return
            if mkv_path and mkv_path.exists() and mkv_trusted:
                mkv_ok = True
                post({"type": "output_path", "path": str(mkv_path.resolve())})
                post({"type": "log", "message": f"✓ 内嵌字幕 MKV 完成: {mkv_path.name}", "level": "INFO"})
                if is_stopped and is_stopped():
                    return
                if not backups_ready():
                    post({"type": "log", "message": "备份不完整，保留原视频及源字幕", "level": "WARNING"})
                else:
                    if matched_video.exists():
                        _safe_unlink(matched_video, post, "原视频")
                    if is_stopped and is_stopped():
                        return
                    if source_srt and source_srt.exists():
                        _safe_unlink(source_srt, post, "翻译字幕")
                    _cleanup_files(post, [(translated_srt, "翻译临时字幕")], stop_check=is_stopped)
    if is_stopped and is_stopped():
        return
    # ── 内嵌失败或非视频 → 整理输出外挂字幕 ──
    if not mkv_ok:
        post({"type": "progress", "percent": 100, "stage": "组织输出", "idx": idx, "total": total})
        post({"type": "log", "message": "正在整理输出文件...", "level": "INFO"})
        # 视频/音频/字幕统一：外挂字幕直接输出到文件所在目录（不再建「视频名/」子目录）
        out_dir = output_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        final_srt = out_dir / f"{item_stem}.srt"

        # 仅在原稿有可验证的副本时替换它。其它已有输出一律避让。
        if final_srt.exists() and (final_srt != source_srt or not backups_ready()):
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
        else:
            translated_srt.replace(final_srt)

        post({"type": "progress", "percent": 100, "stage": "完成",
              "detail": f"字幕保存至: {final_srt}", "idx": idx, "total": total})
        post({"type": "output_path", "path": str(final_srt.resolve())})

    # ── 记录进度 ──
    if opts.get("translate_enabled", True):
        state_path = source_srt.with_name(source_srt.stem + ".translate_state.json")
        if state_path.exists():
            try:
                state_path.unlink()
                post({"type": "log", "message": "翻译状态文件已清除", "level": "INFO"})
            except OSError as e:
                logger.warning("删除翻译状态文件失败: %s", e)
        partial_path = source_srt.with_name(source_srt.stem + ".partial.srt")
        if partial_path.exists():
            _safe_unlink(partial_path, post, "旧部分字幕")
    try:
        _record_progress(opts["work_dir"], item, mkv_path if mkv_ok else final_srt, opts)
    except OSError as error:
        post({"type": "log", "level": "WARNING",
              "message": f"输出已完成，但保存完成记录失败，重试时可能重新处理：{error}"})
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


def _cleanup_files(post: Callable, paths: list, stop_check=None) -> None:
    """批量安全删除文件"""
    for p, label in paths:
        if stop_check and stop_check():
            return
        if p and p.exists():
            _safe_unlink(p, post, label)
