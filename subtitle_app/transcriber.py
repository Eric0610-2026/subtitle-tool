#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
转写模块：音频提取 + Whisper 模型加载/缓存 + 语音转写
"""
import gc
import logging
import math
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .checkpoints import CheckpointJournal, TranscriptCheckpoint, TranscriptConflict, replay_transcript
from .config import cfg
from .srt_utils import (
    make_post_mapper, safe_stem, fmt_duration, seconds_to_srt_time,
    SubtitleBlock, sanitize_blocks, parse_srt, atomic_write_text, split_sentences,
    PREVIEW_BLOCK_LIMIT, collapse_repeated_letters,
)

logger = logging.getLogger(__name__)


def _safe_checkpoint_interval(value) -> int:
    """钳位断点写入间隔：0/负数/非法值会导致 `% 0` 崩溃，统一回退到 30"""
    try:
        interval = int(value)
        return interval if interval > 0 else 30
    except (TypeError, ValueError, OverflowError):
        return 30

# 延迟导入 faster_whisper（C 扩展加载 ~3s），避免拖慢应用启动
_WHISPER_AVAILABLE = None

def _ensure_whisper():
    global _WHISPER_AVAILABLE, WhisperModel
    if _WHISPER_AVAILABLE is not None:
        return _WHISPER_AVAILABLE
    try:
        from faster_whisper import WhisperModel
        _WHISPER_AVAILABLE = True
    except ImportError:
        WhisperModel = None
        _WHISPER_AVAILABLE = False
    return _WHISPER_AVAILABLE

def _get_whisper_model():
    if not _ensure_whisper():
        raise RuntimeError("缺少 faster-whisper，请运行: pip install faster-whisper\n"
                           "如遇外部包管理冲突，可加 --break-system-packages 参数")
    return WhisperModel

# 各模型相对速度因子（越大越慢），用于进度条权重估算（静态表，来自 config）
_MODEL_SPEED: Dict[str, float] = {k: v for k, v in cfg.whisper.model_speed_factors.__dict__.items()}
# 模型加载锁，防止并发加载同一模型
_model_load_lock = threading.Lock()

# ffmpeg stderr 进度行示例：time=00:00:04.110000000（小数位数不固定：3/6/9 位等）
_FFMPEG_TIME_RE = re.compile(r"time=(\d+):(\d+):(\d+)\.(\d+)")


def _parse_ffmpeg_time(line: str) -> Optional[float]:
    """解析 ffmpeg 进度时间，返回秒。

    小数位数不固定，不能当作固定 6 位微秒；按实际位数换算（如 4.110000000 -> 4.11）。
    """
    m = _FFMPEG_TIME_RE.search(line)
    if m:
        h, mi, s, frac = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
        return h * 3600 + mi * 60 + s + int(frac) / (10 ** len(frac))
    return None


class Transcriber:
    """封装音频提取、模型缓存与 Whisper 转写"""

    # 由 pipeline 注入的停止检查回调
    stop_check = None

    def __init__(self):
        self._model_cache: dict = {}
        self._cache_lock = threading.Lock()
        # 子进程注册回调（由 pipeline 注入，用于停止时清理）
        self._register_proc = None
        self._unregister_proc = None
        # 语言检测缓存：同一批同语种视频，第一次检测后后续直接复用
        self._cached_auto_lang: Optional[str] = None

    def attach_proc_handlers(self, register, unregister) -> None:
        self._register_proc = register
        self._unregister_proc = unregister

    def is_loaded(self) -> bool:
        """检查模型是否已加载到缓存中"""
        with self._cache_lock:
            return bool(self._model_cache)

    def loaded_model_name(self) -> Optional[str]:
        """返回实际驻留模型的目录名，不受后续设置变更影响。"""
        with self._cache_lock:
            if not self._model_cache:
                return None
            model_key = next(iter(self._model_cache))
            model_dir = model_key.rsplit("|", 2)[0]
            return Path(model_dir).name or "Whisper"

    def release_model(self) -> None:
        """手动卸载模型，释放显存。供 UI 手工卸载按钮和 app 退出时调用。"""
        with _model_load_lock, self._cache_lock:
            self._cached_auto_lang = None
            # 纯外挂字幕批次无需为释放空缓存而加载 torch 和初始化 CUDA。
            if not self._model_cache:
                return
            self._model_cache.clear()
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                gc.collect()
                torch.cuda.empty_cache()
        except (ImportError, RuntimeError):
            pass
        logger.info("Whisper 模型已卸载，显存已释放")

    def clear_cache(self) -> None:
        """轻量级清理：仅清空 CUDA 缓存，不卸载模型（模型在批次间持久驻留）。
        模型生命周期现由 release_model() 管理（手工卸载 / app 退出时自动释放）。"""
        try:
            import torch
            if torch.cuda.is_available():
                gc.collect()
                torch.cuda.empty_cache()
        except (ImportError, RuntimeError):
            pass

    @staticmethod
    def _read_stderr_loop(stream, lines, lock, done):
        if stream is None:
            done.set()
            return
        try:
            for line in stream:
                with lock:
                    lines.append(line)
        except (ValueError, OSError):
            pass
        finally:
            done.set()

    def extract_audio_with_progress(self, video: Path, ffmpeg: str, duration: float,
                                    audio_path: Path, post: Callable) -> float:
        """ffmpeg 提取音频 + stderr 进度解析，返回最终进度时间"""
        cmd = [ffmpeg, "-y", "-i", str(video), "-vn",
               "-acodec", cfg.whisper.audio_codec, "-ar", str(cfg.whisper.audio_sample_rate),
               "-ac", str(cfg.whisper.audio_channels), str(audio_path)]
        post({"type": "progress", "percent": 0, "stage": "提取音频", "detail": "ffmpeg 提取音频中..."})
        proc = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW)
        if self._register_proc:
            self._register_proc(proc)
        stderr_lines: list = []
        stderr_lock = threading.Lock()
        stderr_done = threading.Event()

        reader = threading.Thread(target=self._read_stderr_loop,
                                  args=(proc.stderr, stderr_lines, stderr_lock, stderr_done),
                                  daemon=True)
        reader.start()

        last_progress_time = 0.0
        last_report = float("-inf")
        last_reported_time = 0.0

        try:
            while True:
                if self.stop_check and self.stop_check():
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
                    raise RuntimeError("用户停止")

                finished = stderr_done.is_set() and proc.poll() is not None
                with stderr_lock:
                    new_lines = list(stderr_lines)
                    stderr_lines.clear()
                for line in reversed(new_lines):
                    progress_time = _parse_ffmpeg_time(line)
                    if progress_time is not None:
                        last_progress_time = progress_time
                        break

                now = time.monotonic()
                if (duration > 0 and last_progress_time != last_reported_time
                        and (finished or now - last_report >= 0.5)):
                    percent = min(100, (last_progress_time / duration) * 100)
                    post({"type": "progress", "percent": percent, "stage": "提取音频",
                          "detail": f"音频提取 {fmt_duration(last_progress_time)}/{fmt_duration(duration)}"})
                    last_report = now
                    last_reported_time = last_progress_time

                if finished:
                    break

                time.sleep(0.05)

            proc.wait()
        finally:
            if self._unregister_proc:
                self._unregister_proc(proc)

        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg 返回错误码 {proc.returncode}")
        if not audio_path.exists():
            raise RuntimeError("音频文件未生成")
        return last_progress_time

    def load_whisper_model(self, model_dir: Path, device: str, compute_type: str, post: Callable):
        """加载 faster-whisper 模型，优先使用缓存（线程安全）。
        仅输出日志与状态，不产生 progress 事件（模型加载不体现在进度条中）。"""
        post({"type": "log", "message": f"加载 Whisper 模型（{device}/{compute_type}）...", "level": "INFO"})

        model_key = f"{model_dir}|{device}|{compute_type}"

        with self._cache_lock:
            cached = self._model_cache.get(model_key)
        if cached:
            model = cached[2]
            post({"type": "log", "message": "使用已加载的模型缓存", "level": "INFO"})
            return model

        with _model_load_lock:
            with self._cache_lock:
                cached = self._model_cache.get(model_key)
            if cached:
                model = cached[2]
                post({"type": "log", "message": "使用已加载的模型缓存", "level": "INFO"})
                return model

            WhisperModel = _get_whisper_model()
            # 清除不同 key 的旧模型以释放显存，但不影响正在缓存中的模型
            with self._cache_lock:
                old_keys = [k for k in self._model_cache if k != model_key]
                for k in old_keys:
                    try:
                        _, _, m = self._model_cache.pop(k)
                        del m
                    except (KeyError, AttributeError):
                        pass
                if old_keys:
                    # 淘汰旧模型后清空 CUDA 缓存，避免显存碎片累计
                    self.clear_cache()
            try:
                model = WhisperModel(str(model_dir), device=device, compute_type=compute_type)
                with self._cache_lock:
                    self._model_cache[model_key] = (device, compute_type, model)
                post({"type": "log", "message": "Whisper 模型加载完成，已缓存到显存", "level": "INFO"})
                post({"type": "model_loaded"})
            except Exception as e:
                if "CUDA" in str(e) or "cuda" in str(e):
                    post({"type": "log", "message": (
                        f"CUDA 加载失败: {e}\n"
                        "可能是 CUDA 环境问题。请尝试切换到 CPU 模式。"
                    ), "level": "WARNING"})
                raise RuntimeError(f"Whisper 模型加载失败: {e}")
        return model

    @staticmethod
    def _estimate_weights(duration: float, model_dir: Path) -> Dict[str, float]:
        """按音频时长 + 模型大小估算各阶段耗时权重，用于动态分配进度条"""
        name = model_dir.stem.lower() if model_dir else "large-v3-turbo"
        model_name = next((k for k in _MODEL_SPEED if k in name), "large-v3-turbo")
        speed = _MODEL_SPEED.get(model_name, 1.5)
        return {
            "extract": duration * 0.15,
            "model": 15.0,
            "transcribe": duration * speed,
        }

    @staticmethod
    def _read_checkpoint(path: Path, post: Callable) -> Tuple[List[SubtitleBlock], float]:
        if not path.exists():
            return [], 0.0
        try:
            parsed = parse_srt(path)
            replay_transcript(path, parsed)
            if parsed:
                for block in parsed:
                    block.text = collapse_repeated_letters(block.text)
                resume_offset = parsed[-1].end
                post({"type": "log",
                      "message": (f"🔁 断点续转：已保存 {len(parsed)} 段，"
                                  f"从 {fmt_duration(resume_offset)} 处恢复"),
                      "level": "INFO"})
                return parsed, resume_offset
            logger.warning("断点文件为空，从头转写")
        except Exception as e:
            logger.warning("解析断点文件失败: %s，从头转写", e)
        return [], 0.0

    def _trim_for_resume(self, audio_path: Path, temp_dir: Path, ffmpeg: Optional[str],
                         resume_offset: float, post: Callable) -> Tuple[Path, float]:
        if not ffmpeg:
            # 无法裁剪时若继续沿用旧段落，会从整段开头再转一遍旧内容导致 SRT 重复。
            logger.warning("缺少 ffmpeg，无法按断点裁剪音频续转，回退为从头转写，避免字幕重复")
            return audio_path, 0.0
        trimmed_path = temp_dir / "audio_trimmed.wav"
        trim_cmd = [
            ffmpeg, "-y",
            "-ss", str(resume_offset),
            "-i", str(audio_path),
            "-acodec", cfg.whisper.audio_codec,
            "-ar", str(cfg.whisper.audio_sample_rate),
            "-ac", str(cfg.whisper.audio_channels),
            str(trimmed_path),
        ]
        trim_proc = subprocess.Popen(
            trim_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        if self._register_proc:
            self._register_proc(trim_proc)
        trim_ok = True
        try:
            trim_proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            # 裁剪超时：终止进程，回退为从头转写。
            # 旧实现让 TimeoutExpired 直接向上传播（转写失败），
            # 且进程未被 kill 会残留运行，停止时也清理不到它。
            trim_proc.kill()
            try:
                trim_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            logger.warning("音频裁剪超时（60s），已终止进程，回退为从头转写")
            trim_ok = False
        finally:
            if self._unregister_proc:
                self._unregister_proc(trim_proc)
        if not trim_ok or trim_proc.returncode != 0 or not trimmed_path.exists():
            logger.warning("音频裁剪失败，回退为从头转写")
            return audio_path, 0.0
        post({"type": "log",
              "message": f"音频已裁剪：从 {fmt_duration(resume_offset)} 开始",
              "level": "INFO"})
        return trimmed_path, resume_offset

    @staticmethod
    def _append_segment(blocks: List[SubtitleBlock], seg, resume_offset: float) -> Optional[SubtitleBlock]:
        """跳过空段，将时间戳还原到原片，并限制静音期间上一条字幕的延长时间。"""
        text = collapse_repeated_letters(seg.text.strip())
        if not text:
            return None
        # ── 偏移时间戳 ──
        seg_start = seg.start + resume_offset
        seg_end = seg.end + resume_offset
        # 静音补时不能改变同文段之间的间隔，也不能延长刚合并的末段。
        if (blocks and blocks[-1].text != text
                and seg_start - blocks[-1].end > cfg.whisper.silence_gap_seconds
                and not (len(blocks) >= 2 and _is_duplicate(blocks[-2], blocks[-1]))):
            # 延长前一块字幕到下一段开始前 0.3 秒，
            # 但限制延长不超过 silence_gap_seconds，防止长静音造出超长字幕
            new_end = seg_start - 0.3
            max_end = blocks[-1].end + cfg.whisper.silence_gap_seconds
            if new_end > max_end:
                new_end = max_end
            blocks[-1] = SubtitleBlock(blocks[-1].index, blocks[-1].start,
                                       new_end, blocks[-1].text)
        block = SubtitleBlock(len(blocks) + 1, seg_start, seg_end, text)
        blocks.append(block)
        return block

    @staticmethod
    def _save_interrupted_transcript(partial_srt: Path, blocks: List[SubtitleBlock],
                                     journal: Optional[TranscriptCheckpoint], post: Callable) -> None:
        # ── 异常时保存断点 ──
        if journal:
            try:
                try:
                    Transcriber._write_partial_srt(journal.snapshot, blocks, before_publish=journal.check)
                except TranscriptConflict as error:
                    journal.separate(str(error))
                    Transcriber._write_partial_srt(journal.snapshot, blocks, replace=False)
                partial_srt = journal.snapshot
                journal.saved()
                journal.check()
                journal.clear()
                logger.info("异常时已保存断点: %s (%d 段)", partial_srt, len(blocks))
            except Exception as save_err:
                logger.warning("保存断点失败: %s", save_err)
                journal.warn(f"断点保存失败，请另存预览：{save_err}")
        # 实时事件只发送前 100 段；中断时补齐全文，仍由界面保留冻结显示。
        # 保存必须回写断点，不能生成会被下一次任务误认成品的同名 SRT。
        try:
            text = _preview_text(_dedupe_adjacent_blocks(blocks))
            post({"type": "preview", "message": text,
                  "source_path": str(partial_srt)})
        except Exception as preview_err:
            logger.warning("同步中断字幕预览失败: %s", preview_err)

    def transcribe_video(self, video: Path, output_dir: Path, opts: dict) -> Tuple[Path, str]:
        post = opts["post"]
        checkpoint = opts.get("_is_stopped") or self.stop_check
        ffmpeg = opts["_ffmpeg"]
        ffprobe = opts.get("_ffprobe")
        model_dir = Path(opts["model_dir"])
        device = opts["device"]
        compute_type = opts["compute_type"]
        language = opts["language"]
        extract_audio = opts.get("extract_audio", True)
        vad_enabled = opts.get("vad_filter", True)
        is_audio = opts.get("_is_audio", False)
        idx = opts.get("_idx", 0)
        total = opts.get("_total", 0)

        # ── 断点续转配置 ──
        checkpoint_enabled = opts.get("checkpoint_enabled",
                                       getattr(cfg.whisper, "checkpoint_enabled", True))
        checkpoint_interval = _safe_checkpoint_interval(opts.get("checkpoint_interval",
                                                                 getattr(cfg.whisper, "checkpoint_interval", 30)))
        use_word_timestamps = opts.get("word_timestamps",
                                        getattr(cfg.whisper, "word_timestamps", False))
        with tempfile.TemporaryDirectory(prefix="subtitle_") as temp_dir_str:
            temp_dir = Path(temp_dir_str)
            audio_path = temp_dir / "audio.wav"

            # ── 检查断点文件 ──
            partial_srt = output_dir / f"{safe_stem(video.name)}.partial.srt"
            journal = (TranscriptCheckpoint(partial_srt, video, language, model_dir, post)
                       if checkpoint_enabled else None)
            blocks, resume_offset = [], 0.0
            try:
                duration = self.get_duration(video, ffprobe) if ffprobe else 0.0
                if checkpoint and checkpoint():
                    raise RuntimeError("用户停止")
                if journal:
                    journal.check_media()
                    try:
                        if journal.can_resume():
                            saved, offset = self._read_checkpoint(partial_srt, post)
                            journal.check()
                            if not saved or offset <= 0 or (duration > 0 and offset > duration):
                                journal.archive("转写断点无效或超出媒体时长")
                            else:
                                blocks, resume_offset = saved, offset
                                if journal.edited:
                                    journal.separate("转写快照曾被编辑，将按当前字幕继续转写")
                    except TranscriptConflict as error:
                        journal.separate(str(error))
                if extract_audio and not is_audio:
                    weights = self._estimate_weights(duration, model_dir)
                    total_w = sum(weights.values())
                    e_end = weights["extract"] / total_w * 100
                    # 模型加载不体现在进度条中：转写阶段直接从音频提取结束处开始
                    t_start = e_end

                    last_progress_time = self.extract_audio_with_progress(
                        video, ffmpeg, duration, audio_path,
                        make_post_mapper(post, 0, e_end))
                    post({"type": "log", "message": f"音频提取完成（{fmt_duration(last_progress_time)}）", "level": "INFO"})
                    if checkpoint and checkpoint():
                        raise RuntimeError("用户停止")
                elif extract_audio and is_audio:
                    post({"type": "log", "message": "音频文件，转换为标准格式...", "level": "INFO"})
                    if ffmpeg:
                        # 用 ffprobe 探测真实时长做进度基准；探测失败退回 300s 估计值
                        #（旧实现固定按 300s 算，长音频进度条几乎不动、短音频直接满格）
                        self.extract_audio_with_progress(
                            video, ffmpeg, duration if duration > 0 else 300.0, audio_path,
                            make_post_mapper(post, 0, 15))
                    else:
                        audio_path = video
                    post({"type": "log", "message": f"音频转换完成（{fmt_duration(duration)}）", "level": "INFO"})
                    t_start = 15
                    weights = None
                else:
                    post({"type": "log", "message": "跳过音频提取，直接使用源文件...", "level": "INFO"})
                    audio_path = video
                    t_start = 0
                    weights = None

                if checkpoint and checkpoint():
                    raise RuntimeError("用户停止")
                # ── 断点续转：裁剪音频（从已转写位置之后开始）──
                if checkpoint_enabled and resume_offset > 0.0:
                    audio_path, resume_offset = self._trim_for_resume(
                        audio_path, temp_dir, ffmpeg, resume_offset, post)

                if checkpoint and checkpoint():
                    raise RuntimeError("用户停止")
                if not resume_offset:
                    blocks.clear()

                model = self.load_whisper_model(
                    model_dir, device, compute_type, post)

                if checkpoint and checkpoint():
                    raise RuntimeError("用户停止")
                t_post = make_post_mapper(post, t_start, 100)
                t_post({"type": "log", "message": "开始转写...", "level": "INFO"})
                t_post({"type": "progress", "percent": 0, "stage": "转写中", "detail": "正在转写，请稍候..."})
                t_post({"type": "preview_clear"})

                # ── 构建 initial_prompt（断点续转时提供上文语境）──
                init_prompt: Optional[str] = None
                if resume_offset > 0.0 and blocks:
                    context_n = min(5, len(blocks))
                    context_texts = [b.text for b in blocks[-context_n:]]
                    init_prompt = " ".join(context_texts)
                    post({"type": "log",
                          "message": f"传递上文语境（{context_n} 句）给 Whisper",
                          "level": "INFO"})

                # 开启语言复用时，仅采纳同批首次成功识别出字幕的检测结果。
                reuse_lang = opts.get(
                    "reuse_auto_lang", getattr(cfg.whisper, "reuse_auto_lang", True))
                if language and language != "auto":
                    transcribe_lang = language
                elif resume_offset and journal and journal.detected:
                    transcribe_lang = journal.detected
                elif reuse_lang and self._cached_auto_lang:
                    transcribe_lang = self._cached_auto_lang
                    post({"type": "log",
                          "message": f"复用语言检测结果：{self._cached_auto_lang}（跳过语言检测）",
                          "level": "INFO"})
                else:
                    transcribe_lang = None  # 交给 Whisper 自动检测

                segments, info = model.transcribe(
                    str(audio_path), beam_size=cfg.whisper.beam_size, vad_filter=vad_enabled,
                    language=transcribe_lang,
                    initial_prompt=init_prompt,
                    word_timestamps=use_word_timestamps)
                if duration <= 0:
                    remaining_duration = getattr(info, "duration", 0.0) or 0.0
                    if remaining_duration > 0:
                        duration = resume_offset + remaining_duration
                detected_lang = info.language
                if journal:
                    journal.detected = detected_lang
                if language == "auto":
                    post({"type": "log",
                          "message": f"检测到视频语言：{detected_lang}",
                          "level": "INFO"})
                t_post({"type": "language", "message": f"语言：{detected_lang}"})

                source_srt = output_dir / f"{safe_stem(video.name)}.{detected_lang}.srt"
                # 断点按原始段保存，预览单独合并，避免改变增量日志的段数和续转位置。
                preview = _dedupe_adjacent_blocks(blocks, limit=PREVIEW_BLOCK_LIMIT + 1)
                if preview:
                    t_post({"type": "preview", "message": _preview_text(preview[:PREVIEW_BLOCK_LIMIT])})
                saved_count = 0
                resumed_count = len(blocks)
                for seg in segments:
                    if checkpoint and checkpoint():
                        # 公共异常处理保存 checkpoint，避免停止时重复写盘。
                        raise RuntimeError("用户停止")
                    block = self._append_segment(blocks, seg, resume_offset)
                    if block is None:
                        continue
                    pct_inner = (block.end / duration) * 100 if duration > 0 else 0
                    seg_time_str = seconds_to_srt_time(block.start).split(",")[0]
                    time_info = f"{seg_time_str} / {fmt_duration(duration)}" if duration > 0 else seg_time_str
                    t_post({"type": "progress", "percent": min(pct_inner, 100), "stage": "转写中",
                            "detail": f"{len(blocks)} 段 | {time_info} | {detected_lang}",
                            "generated": idx, "total": total})
                    if len(preview) <= PREVIEW_BLOCK_LIMIT:
                        if _append_or_merge(preview, block):
                            # 已显示的末行时间变化，沿用整页刷新事件，避免追加重复行。
                            t_post({"type": "preview", "message": _preview_text(preview)})
                        elif len(preview) <= PREVIEW_BLOCK_LIMIT:
                            t_post({"type": "preview_append", "message": _preview_text(preview[-1:])})
                    # ── 定期写入断点文件 ──
                    if journal is not None and len(blocks) % checkpoint_interval == 0:
                        try:
                            saved_count = self._checkpoint_segments(journal, blocks, saved_count)
                        except TranscriptConflict as error:
                            journal.separate(str(error))
                            saved_count = self._checkpoint_segments(journal, blocks, 0)
                if checkpoint and checkpoint():
                    raise RuntimeError("用户停止")
                finished = _finalize_transcript(blocks)
                if not finished:
                    # 空的语言后缀 SRT 会被重试误当作已有原稿，同时导致旧断点被清理。
                    raise RuntimeError("未识别到有效字幕，请检查音轨或语音活动检测设置后重试")
                # 开始转写后才出现的同名字幕可能是用户手工保存的，不能当作本次断点覆盖。
                Transcriber._write_partial_srt(source_srt, finished, replace=False,
                                               before_publish=journal.check_media if journal else None)
                if (language == "auto" and reuse_lang and self._cached_auto_lang is None
                        and len(blocks) > resumed_count):
                    self._cached_auto_lang = detected_lang
                t_post({"type": "preview", "message": _preview_text(finished)})
                # ── 转写完成，清理断点文件 ──
                if journal is not None:
                    try:
                        journal.cleanup()
                        logger.debug("断点文件已清理: %s", partial_srt)
                    except TranscriptConflict as error:
                        journal.warn(f"{error}，已保留原断点，本轮转写已保存至 {source_srt}")
                    except OSError as error:
                        logger.warning("转写断点清理失败: %s", error)
                t_post({"type": "progress", "percent": 100, "stage": "转写完成",
                        "detail": f"转写完成：{len(finished)} 段字幕（{detected_lang}）"})
                t_post({"type": "log", "message": f"转写完成：{len(finished)} 段字幕（{detected_lang}）", "level": "INFO"})
                return source_srt, detected_lang
            except Exception:
                if blocks:
                    self._save_interrupted_transcript(partial_srt, blocks, journal, post)
                raise

    @staticmethod
    def _checkpoint_segments(journal: CheckpointJournal, blocks: List[SubtitleBlock],
                             saved_count: int) -> int:
        """返回已提交的段数，0 表示下次需要重新写完整快照。"""
        if saved_count:
            # 静音可能延长上批最后一段，其余旧段不变。
            rows = [[round(b.start * 1000), round(b.end * 1000), b.text] for b in blocks[saved_count:]]
            # Whisper 偶尔产生零时长片段，保留其旧版 SRT 恢复语义。
            if all(0 <= start < end for start, end, _ in rows):
                try:
                    journal.append({"count": saved_count, "segments": rows,
                                    "tail_ms": round(blocks[saved_count - 1].end * 1000)})
                    return len(blocks)
                except OSError as error:
                    logger.warning("转写增量写入失败，改存完整断点：%s", error)
        try:
            check = journal.check if isinstance(journal, TranscriptCheckpoint) else None
            Transcriber._write_partial_srt(journal.snapshot, blocks, before_publish=check)
            journal.start()
            return len(blocks)
        except OSError as error:
            logger.warning("转写断点保存或增量日志初始化失败：%s", error)
            return 0

    @staticmethod
    def _write_partial_srt(path: Path, blocks: List[SubtitleBlock], *, replace: bool = True,
                           before_publish: Optional[Callable[[], None]] = None) -> None:
        """原子写入部分 SRT 文件（用于断点续转），自动过滤空文本条目并重编号"""
        lines = []
        idx = 0
        for b in blocks:
            text = b.text.strip()
            if not text:
                continue
            idx += 1
            lines.append(str(idx))
            lines.append(b.timing)
            lines.append(text)
            lines.append("")
        atomic_write_text(path, "\n".join(lines), replace=replace, before_publish=before_publish)

    def get_duration(self, video: Path, ffprobe: str) -> float:
        proc = None
        try:
            cmd = [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, encoding="utf-8", errors="replace",
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            if self._register_proc:
                self._register_proc(proc)
            try:
                stdout, stderr = proc.communicate(timeout=cfg.translation.ffprobe_timeout)
                if proc.returncode == 0:
                    duration = float(stdout.strip())
                    if math.isfinite(duration) and duration > 0:
                        return duration
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        except Exception as e:
            logger.warning("获取视频时长失败: %s", e)
        finally:
            if proc is not None and self._unregister_proc:
                self._unregister_proc(proc)
        return 0.0


# ── 转写预览和字幕后处理 ──

MAX_BLOCK_DURATION = 15.0  # 单条字幕最大时长（秒）
DUPLICATE_GAP_MS = 500


def _preview_text(blocks: List[SubtitleBlock]) -> str:
    return "\n\n".join(f"{b.index}\n{b.timing}\n{b.text}" for b in blocks)


def _is_duplicate(previous: SubtitleBlock, current: SubtitleBlock) -> bool:
    """按 SRT 毫秒精度比较，允许重叠，但不跨越乱序的起点。"""
    return (previous.text.strip() == current.text.strip()
            and previous.start <= current.start
            and round(current.start * 1000) - round(previous.end * 1000) <= DUPLICATE_GAP_MS)


def _append_or_merge(result: List[SubtitleBlock], block: SubtitleBlock) -> bool:
    """向独立的字幕列表追加一段，合并到末行时返回 True。"""
    if result and _is_duplicate(result[-1], block):
        result[-1].end = max(result[-1].end, block.end)
        return True
    result.append(SubtitleBlock(len(result) + 1, block.start, block.end, block.text.strip()))
    return False


def _dedupe_adjacent_blocks(blocks: List[SubtitleBlock], *,
                            limit: Optional[int] = None) -> List[SubtitleBlock]:
    """合并连续同文段，保留首段起点和最晚终点。"""
    result: List[SubtitleBlock] = []
    for b in blocks:
        if b.text.strip():
            _append_or_merge(result, b)
            if limit is not None and len(result) >= limit:
                break
    return result


def _finalize_transcript(blocks: List[SubtitleBlock]) -> List[SubtitleBlock]:
    """先按原始间隔合并。仅独立段应用常规的最短显示时间和长句切分。"""
    merged: List[SubtitleBlock] = []
    repeated: set[int] = set()
    for block in sorted(blocks, key=lambda b: b.start):
        if block.text.strip() and _append_or_merge(merged, block):
            repeated.add(len(merged) - 1)

    for i, block in enumerate(merged):
        if i not in repeated:
            block.end = max(block.end, block.start + 0.5)
    # 先处理重叠和零时长，防止把实际较短的段按未裁剪的时长切开。
    sanitize_blocks(merged, min_duration=0.001)
    result: List[SubtitleBlock] = []
    for i, block in enumerate(merged):
        if i not in repeated and block.end - block.start > MAX_BLOCK_DURATION:
            result.extend(_dedupe_adjacent_blocks(split_long_blocks([block])))
        else:
            result.append(block)
    return sanitize_blocks(result, min_duration=0.001)


def _timed_sentences(block: SubtitleBlock) -> List[SubtitleBlock]:
    """按累计字数定位句末，并给后续每句预留至少 0.5 秒。"""
    sentences = [s.strip() for s in split_sentences(block.text) if s.strip()]
    if len(sentences) <= 1:
        return [block]

    duration = block.end - block.start
    capacity = max(1, int(duration / 0.5))
    if len(sentences) > capacity:
        # 句子太密时均匀合并相邻句，不能把后几句挤到下一条字幕的时间内。
        grouped = []
        for i in range(capacity):
            group = sentences[i * len(sentences) // capacity:(i + 1) * len(sentences) // capacity]
            grouped.append("".join(s if s.endswith(("。", "！", "？", "．", "｡", "…")) else s + " "
                                   for s in group).strip())
        sentences = grouped

    total_chars = sum(map(len, sentences))
    consumed = 0
    start = block.start
    result = []
    for i, sent in enumerate(sentences, 1):
        consumed += len(sent)
        remaining = len(sentences) - i
        target = block.start + duration * consumed / total_chars
        end = min(block.end - remaining * 0.5, max(start + 0.5, target)) if remaining else block.end
        result.append(SubtitleBlock(i, start, end, sent))
        start = end
    return result


def split_long_blocks(blocks: List[SubtitleBlock], max_duration: float = MAX_BLOCK_DURATION) -> List[SubtitleBlock]:
    """将时长超过 max_duration 的块按句子切分为多条。

    句子长度占比决定时间分配，确保每条 >= 0.5s。
    强制切分时保证每段都有非空文本，避免产出只有时间轴的空字幕。
    """
    result: List[SubtitleBlock] = []
    for original in blocks:
        text = original.text.strip()
        if not text:
            continue
        if original.end - original.start <= max_duration:
            if text != original.text:
                result.append(SubtitleBlock(original.index, original.start, original.end, text))
            else:
                result.append(original)
            continue
        for block in _timed_sentences(original):
            text = block.text.strip()
            dur = block.end - block.start
            if dur <= max_duration:
                result.append(block)
                continue
            # 分句后仍然超长：按字符均分到不超过 n 段，且段数不超过字符数，
            # 杜绝 chars_per_chunk==0 时产生空 text 的 15s 占位条。
            n = max(2, int((dur + max_duration - 0.001) // max_duration))
            # 防止短文本被切成单字符块：每段至少 2 个字符；文本过短（<=3 字符）整块保留
            n = min(n, len(text) // 2)
            if n <= 1:
                # 文本太短无法再切：保留原文，但把显示时长压到 max_duration
                result.append(SubtitleBlock(
                    len(result) + 1, block.start,
                    min(block.end, block.start + max_duration), text))
                continue
            allocated = []
            cur_start = block.start
            # 每段目标时长不超过 max_duration，且总覆盖不超过原 end
            chunk_dur = min(max_duration, dur / n)
            for i in range(n):
                # 整数边界切分，保证每段至少 1 个字符
                a = i * len(text) // n
                b = (i + 1) * len(text) // n
                chunk_text = text[a:b].strip()
                if not chunk_text:
                    continue
                chunk_end = min(block.end, cur_start + chunk_dur)
                if i == n - 1:
                    # 最后一段可收到原 end，但仍限制不超过 max_duration
                    chunk_end = min(block.end, max(chunk_end, cur_start + 0.5))
                    if chunk_end - cur_start > max_duration:
                        chunk_end = cur_start + max_duration
                else:
                    chunk_end = max(chunk_end, cur_start + 0.5)
                    if chunk_end > block.end:
                        chunk_end = block.end
                if chunk_end <= cur_start:
                    chunk_end = min(block.end, cur_start + 0.5)
                allocated.append(SubtitleBlock(len(result) + len(allocated) + 1,
                                               cur_start, chunk_end, chunk_text))
                cur_start = chunk_end
                if cur_start >= block.end:
                    break
            result.extend(allocated)
    # 重编号
    for i, b in enumerate(result):
        b.index = i + 1
    return result
