#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工作者线程：转写（faster-whisper）+ 翻译管道路由

本模块编排整体流程（串行 / 并行流水线），转写、翻译、内嵌分别委托
transcriber / translator / muxer 模块完成。
"""
import logging
import os
import stat
import subprocess
import tempfile
import threading
import traceback
from functools import cache
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .srt_utils import (
    VIDEO_EXTS, AUDIO_EXTS, SUB_EXTS, safe_stem,
    FileStamp, file_stamp, require_unchanged, find_existing_subtitle, find_tool,
    IGNORE_FILE, is_source_subtitle_stem, parse_srt,
)
from .checkpoints import CheckpointJournal
from .config import cfg
from . import translation
from .muxer import valid_retry_video
from .transcriber import Transcriber
from .translation import TranslationStopped
from .translator import translate_stage

logger = logging.getLogger(__name__)


def _archive_correction_files(item: Path, language: str, post: Callable) -> None:
    """只移开本次转写、翻译会读写的文件，保留其他语种及用户外挂字幕。"""
    stem = safe_stem(item.name)
    files = [item.with_name(f"{stem}.{language}.srt"), item.with_name(f"{stem}.partial.srt.meta.json")]
    for name in (f"{stem}.partial.srt", f"{stem}.{language}.translate_state.json",
                 f"{stem}.{language}.partial.srt"):
        snapshot = item.with_name(name)
        files.extend((snapshot, CheckpointJournal(snapshot).path))
    existing = []
    for path in files:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(mode):
            raise OSError(f"纠正语言时遇到非普通文件，已中止该项：{path}")
        existing.append(path)
    if not existing:
        return
    backup = Path(tempfile.mkdtemp(prefix="语言纠正备份-", dir=item.parent))
    moved = []
    try:
        for path in existing:
            path.rename(backup / path.name)
            moved.append(path)
    except OSError as error:
        for path in reversed(moved):
            try:
                if not path.exists():
                    (backup / path.name).rename(path)
            except OSError:
                logger.exception("恢复失败，原文件保留在 %s", backup)
        raise OSError(f"备份失败，未开始转写，请检查 {backup}：{error}") from error
    post({"type": "log", "level": "INFO",
          "message": f"已备份 {len(moved)} 个旧字幕或断点文件至 {backup}"})


def _retry_state_stems(directory: Path, stem: str) -> set[str]:
    """断点和原稿按同一规则归属，避免把 show.en.mp4 的进度用于 show.mp4。"""
    stem = stem.lower()
    prefix = stem + "."
    states = set()
    other_media = set()
    with os.scandir(directory) as entries:
        for entry in entries:
            name = entry.name.lower()
            if not name.startswith(prefix):
                continue
            if name.endswith(".translate_state.json"):
                candidate = name.removesuffix(".translate_state.json")
                if is_source_subtitle_stem(candidate, stem) and entry.is_file():
                    states.add(candidate)
            else:
                candidate, ext = os.path.splitext(name)
                if candidate != stem and (ext in VIDEO_EXTS or ext in AUDIO_EXTS) and entry.is_file():
                    other_media.add(candidate)
    return {name for name in states
            if not any(name == other or name.startswith(other + ".") for other in other_media)}


def completion_matches(item: Path, record: dict | None) -> bool:
    """旧历史沿用原判定。新历史只探测当前候选及同目录成品。"""
    if not isinstance(record, dict) or "source_stamp" not in record:
        return True
    try:
        output = Path(record["path"])
        return (output.parent == item.parent and output != item
                and list(file_stamp(item)) == record["source_stamp"]
                and list(file_stamp(output)) == record.get("output_stamp"))
    except (KeyError, TypeError, ValueError, OSError):
        return False


def _subtitle_language(language: str, source: Path, stem: str) -> str:
    if language != "auto":
        return language
    saved = translation.checkpoint_source_language(source)
    if saved:
        return saved
    if source.stem.lower().startswith(stem.lower() + "."):
        suffix = source.stem[len(stem) + 1:].lower().split(".")[0].split("-")[0]
        if suffix in vars(cfg.translation_lang_names):
            return suffix
    return language


def _verified_retry_output(
    item: Path, final_srt: Path, opts: dict, ffmpeg: Optional[str], ffprobe: Optional[str],
) -> Optional[tuple[Path, dict[Path, FileStamp]]]:
    """返回匹配当前参数的有效输出及校验前的文件标记，供暂停恢复后复核。"""
    source = item.resolve()
    if source not in opts.get("_completed_paths", ()):
        return None
    output_dir = item.parent
    is_video = item.suffix.lower() in VIDEO_EXTS
    # 旧记录缺少翻译模式，仅允许在不开启翻译时按旧规则检查。
    records = opts.get("_completed_outputs", {})
    key = str(source)
    translated = opts.get("translate_enabled", True)
    done_marker = None
    if key in records:
        record = records[key]
        if not completion_matches(source, record):
            return None
        if (isinstance(record, dict) and record.get("translated") is translated
                and (not translated or (
                    record.get("target_lang") == opts.get("target_lang", "zh")
                    and record.get("translation_only") is opts.get("translation_only", False)))
                and isinstance(record.get("path"), str) and "\x00" not in record["path"]):
            output = Path(record["path"])
            if (output.parent == output_dir.resolve() and output != source
                    and (output.suffix.lower() == ".srt" or
                         (is_video and output.suffix.lower() == ".mkv"))):
                done_marker = output
    elif not translated:
        if is_video:
            suffix = "_subbed.mkv" if item.suffix.lower() == ".mkv" else ".mkv"
            done_marker = output_dir / f"{final_srt.stem}{suffix}"
        elif item.suffix.lower() in AUDIO_EXTS:
            done_marker = final_srt
    if done_marker is None or not done_marker.is_file():
        return None
    checked = {item: file_stamp(item), done_marker: file_stamp(done_marker)}
    try:
        if done_marker.suffix.lower() == ".mkv":
            valid = valid_retry_video(item, done_marker, ffmpeg, ffprobe)
        else:
            valid = any(block.text.strip() for block in parse_srt(done_marker))
        return (done_marker, checked) if valid else None
    except (OSError, ValueError, RuntimeError) as error:
        logger.warning("无法验证已有输出 %s: %s", done_marker, error)
        return None


class SubtitleWorker:
    def __init__(self):
        self._stop_event = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self._progress_file: Optional[Path] = None
        self._active_procs: List[subprocess.Popen] = []
        self._procs_lock = threading.Lock()
        # 真实完成计数（counter 事件的数据源，文件级并发下文件序号≠完成数）
        self._counters_lock = threading.Lock()
        self._counters = {"transcribed": 0, "translated": 0}
        self.transcriber = Transcriber()

    @property
    def stop_requested(self) -> bool:
        return self._stop_event.is_set()

    @stop_requested.setter
    def stop_requested(self, value: bool):
        if value:
            self._stop_event.set()
        else:
            self._stop_event.clear()

    def _register_proc(self, proc) -> None:
        with self._procs_lock:
            self._active_procs.append(proc)

    def _unregister_proc(self, proc) -> None:
        with self._procs_lock:
            try:
                self._active_procs.remove(proc)
            except ValueError:
                pass

    def _terminate_all_procs(self) -> None:
        with self._procs_lock:
            procs = list(self._active_procs)
        for proc in procs:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
            except Exception as e:
                logger.warning("终止子进程失败: %s", e)

    def _idx_post(self, post: Callable, idx: int, total: int) -> Callable:
        """包装 post，为 progress 事件补上当前文件序号 idx（供总进度计算）"""
        def wrapped(e):
            if isinstance(e, dict) and e.get("type") == "progress":
                e = {**e, "idx": idx, "total": total}
            post(e)
        return wrapped

    def start(self, jobs: List[Path], opts: dict) -> None:
        self.stop_requested = False
        # 任务配置在启动瞬间冻结。设置界面之后的改动只影响下一次 start，
        # 避免后台任务在两个文件之间读到不同的配置值。
        opts = dict(opts)
        self._progress_file = Path(opts["work_dir"]) / IGNORE_FILE
        self.transcriber.attach_proc_handlers(
            opts.get("_register_proc", self._register_proc),
            opts.get("_unregister_proc", self._unregister_proc),
        )
        self.transcriber.stop_check = lambda: self.stop_requested
        self.thread = threading.Thread(target=self._run, args=(jobs, opts), daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stop_requested = True
        self._terminate_all_procs()
        # 模型持久驻留，不再在此处释放显存
        # 如需手动卸载，请调用 self.transcriber.release_model()
        # 不阻塞 UI 线程：thread 是 daemon 线程，进程退出时自动清理
        # 用极短 timeout 尝试 join，但不阻塞等待
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=0.5)
            if self.thread.is_alive():
                logger.info("worker 线程正在退出中（daemon 将在进程退出时清理）")

    def _run(self, jobs: List[Path], opts: dict) -> None:
        try:
            self._run_impl(jobs, opts)
        except Exception as e:
            # 顶层兜底：逐文件 try 之外的意外异常（如配置字段类型异常）
            # 不能让 worker 线程静默死亡，否则 UI 永远收不到 done/error，
            # 按钮永久卡在"运行中"状态，只能重启应用
            tb = traceback.format_exc()
            logger.error("worker 线程意外异常: %s\n%s", e, tb)
            try:
                opts["post"]({"type": "error", "message": f"处理出错: {e}", "trace": tb})
            except Exception:
                pass

    def _bump_counter(self, kind: str) -> None:
        with self._counters_lock:
            self._counters[kind] += 1

    def _post_counter(self, post: Callable, total: int, cache: int = 0) -> None:
        """广播真实完成计数（旧实现用文件序号当累计值，并行乱序完成时完全失真）"""
        with self._counters_lock:
            snap = dict(self._counters)
        post({"type": "counter",
              "generated": snap["transcribed"], "translated": snap["translated"],
              "total": total, "cache": cache})

    def _make_translated_bumper(self, post: Callable, total: int) -> Callable:
        """translate_only 在单个文件全部输出完成后调用：已翻译 +1 并广播计数"""
        def bump(cache: int = 0) -> None:
            self._bump_counter("translated")
            self._post_counter(post, total, cache)
        return bump

    def _run_impl(self, jobs: List[Path], opts: dict) -> None:
        post = opts["post"]
        total = len(jobs)

        # 同名 stem 冲突：同目录 a.mp4 / a.mkv 会共用 partial.srt、{stem}.srt、
        # {stem}.mkv 输出名，并行内嵌时甚至互相覆盖删除 → 直接报错让用户处理
        conflicts = self._find_stem_conflicts(jobs)
        if conflicts:
            names = "、".join(f"{a} 与 {b}" for a, b in conflicts)
            post({"type": "error",
                  "message": f"检测到同名不同格式的文件（{names}），输出的字幕/MKV 会互相覆盖。"
                             "请将其中一方移出该目录或重命名后重试。"})
            return

        # 计数器归零（worker 实例跨批次复用）
        with self._counters_lock:
            self._counters = {"transcribed": 0, "translated": 0}
        # 翻译完成回调：translate_only 在文件输出落盘后调用，更新真实计数
        opts["_bump_translated"] = self._make_translated_bumper(post, total)

        # ── 统一两阶段调度：阶段 1 全部转写 → 释放显存 → 阶段 2 翻译+嵌入 ──
        # 串行（concurrency=1）只是文件级并发为 1 的特例，不再有独立的逐文件路径：
        # 旧串行路径每个文件都要「杀 llama → 加载 Whisper → 释放 → 再拉起 llama」，
        # N 个文件重载 2N 次模型；两阶段调度下两个模型各只加载一次。
        self._run_staged(jobs, opts)

    @staticmethod
    def _find_stem_conflicts(jobs: List[Path]) -> List[Tuple[str, str]]:
        """同目录、同 safe_stem 的视频/音频文件 → 输出名（partial/srt/mkv）必然冲突。

        字幕文件是源文件（a.mp4 + a.srt 是正常用法），不参与冲突判定。
        stem 按小写比较：Windows 文件名大小写不敏感，a.mp4 与 A.mkv 的
        输出 {stem}.srt / {stem}.mkv 是同一个文件。
        """
        seen: dict = {}
        conflicts: List[Tuple[str, str]] = []
        for j in jobs:
            if j.suffix.lower() in SUB_EXTS:
                continue
            key = (j.parent, safe_stem(j.name).lower())
            if key in seen and seen[key].lower() != j.name.lower():
                conflicts.append((seen[key], j.name))
            else:
                seen[key] = j.name
        return conflicts

    def _run_staged(self, jobs: List[Path], opts: dict) -> None:
        """两阶段批量调度。

        阶段 1 全部转写（GPU 只驻留 Whisper）→ 释放显存 → 阶段 2 全部翻译 + 自动嵌入
        （GPU 只驻留 llama.cpp）。避免两者同时占用显存导致 OOM。

        翻译走本地 llama-server（--parallel 1），阶段 2 顺序执行：
        每个文件翻译+内嵌完再处理下一个，pause_before_embed 逐文件生效。
        """
        post = opts["post"]
        total = len(jobs)
        translate_errors: List[Tuple[str, Exception, str]] = []
        checkpoint = opts.get("_is_stopped")

        # 跳过和复用字幕都不占用 Whisper，每批仅在首次实际转写前释放翻译模型。
        @cache
        def prepare_whisper() -> None:
            self._prepare_transcribe_phase(opts, post)

        # 工作目录在一批内固定。下批重新查找，避免一直沿用旧 PATH 或缺失结果。
        locate_tool = cache(find_tool)
        post({"type": "log", "message": f"阶段 1/2：开始转写 {total} 个文件（GPU 用于语音识别）…", "level": "INFO"})
        results: List[dict] = []
        transcribe_failures: List[str] = []
        for idx, item in enumerate(jobs, 1):
            if self.stop_requested or (checkpoint and checkpoint()):
                break
            post({"type": "file_started", "path": str(item)})
            try:
                result = self._transcribe_stage(item, idx, total, opts, prepare_whisper, locate_tool)
            except Exception as e:
                if self.stop_requested:
                    break
                tb = traceback.format_exc()
                logger.error("转写出错 %s: %s\n%s", item.name, e, tb)
                transcribe_failures.append(item.name)
                post({"type": "file_failed", "path": str(item), "reason": f"转写失败：{e}"})
                post({"type": "log", "message": f"❌ 转写失败（已跳过，继续下一个）: {item.name} — {e}",
                      "level": "ERROR", "trace": tb})
                continue
            if result is not None:
                post({"type": "file_waiting", "path": str(item)})
                results.append(result)
        if self.stop_requested:
            try:
                self.transcriber.release_model()
            except Exception:
                pass
            post({"type": "done", "message": "用户已停止处理", "stopped": True})
            return
        if not results:
            try:
                self.transcriber.release_model()
            except Exception:
                pass
            if transcribe_failures:
                post({"type": "error",
                      "message": f"转写出错: 全部 {len(transcribe_failures)} 个文件转写失败（详见日志）"})
            else:
                post({"type": "done", "message": "所有任务处理完成！（没有需要翻译的字幕）"})
            return

        # ── 阶段切换：释放 Whisper 显存，为翻译模型腾位 ──
        try:
            self.transcriber.release_model()
        except Exception as e:
            logger.warning("释放语音识别显存失败: %s", e)
        post({"type": "log", "message": f"阶段 1/2 完成（{len(results)} 个字幕），开始处理字幕和输出。",
              "level": "INFO"})

        # ── 阶段 2：全部翻译 + 自动嵌入（顺序执行，逐文件预览暂停可用）──
        stage_opts = dict(opts, _stop_requested=lambda: self.stop_requested)
        for r in results:
            if self.stop_requested or (checkpoint and checkpoint()):
                break
            post({"type": "file_started", "path": str(r["item"])})
            try:
                self._translate_stage(r, stage_opts, post)
            except TranslationStopped:
                pass  # 用户停止：文件静默结束，不算失败
            except Exception as e:
                tb = traceback.format_exc()
                name = r["item"].name
                logger.error("翻译任务异常 %s: %s\n%s", name, e, tb)
                translate_errors.append((name, e, tb))
                post({"type": "file_failed", "path": str(r["item"]), "reason": f"翻译或输出失败：{e}"})
                post({"type": "log", "message": f"❌ 翻译失败（已跳过）: {name} — {e}",
                      "level": "ERROR", "trace": tb})

        if self.stop_requested:
            post({"type": "done", "message": "用户已停止处理", "stopped": True})
            return

        if translate_errors and len(translate_errors) == len(results):
            # 全部翻译失败：按错误处理，不报"完成"
            _, e, tb = translate_errors[0]
            post({"type": "error", "message": f"翻译出错: {e}", "trace": tb})
            return
        fail_parts: List[str] = []
        if transcribe_failures:
            fail_parts.append(f"{len(transcribe_failures)} 个文件转写失败")
        if translate_errors:
            fail_parts.append(f"{len(translate_errors)} 个文件翻译失败")
        if fail_parts:
            post({"type": "done", "failed": True,
                  "message": f"任务处理完成，{'、'.join(fail_parts)}（已跳过，详见日志）"})
        else:
            post({"type": "done", "message": "所有任务处理完成！"})

    def _prepare_transcribe_phase(self, opts: dict, post: Callable) -> None:
        """确需转写时关闭本地 Hy-MT3，包括经身份核实的外部服务，为 Whisper 腾显存。"""
        try:
            from .local_service import shutdown_service
            ok, detail = shutdown_service()
            if not ok:
                post({"type": "log", "message": "转写前关闭 Hy-MT3 失败：" + detail,
                      "level": "WARNING"})
        except Exception as e:
            logger.warning("转写前清理本地翻译服务失败: %s", e)
            post({"type": "log", "message": f"转写前关闭 Hy-MT3 失败：{e}", "level": "WARNING"})

    def _transcribe_stage(self, item: Path, idx: int, total: int, opts: dict,
                          prepare_whisper: Optional[Callable[[], None]] = None,
                          locate_tool: Optional[Callable] = None) -> Optional[dict]:
        """转写阶段：跳过检查 → 音频提取 → Whisper 转写
        返回结果字典供翻译阶段消费，或 None 表示该文件已跳过"""
        post = opts["post"]
        file_post = self._idx_post(post, idx, total)
        work_dir = Path(opts["work_dir"])
        locate_tool = locate_tool or find_tool
        ffmpeg = locate_tool("ffmpeg.exe", work_dir) or locate_tool("ffmpeg", work_dir)
        ffprobe = locate_tool("ffprobe.exe", work_dir) or locate_tool("ffprobe", work_dir)
        language = opts["language"]
        correcting = item in opts.get("_correction_paths", ())
        skip_completed = opts.get("skip_completed", False) and not correcting

        file_post({"type": "transcribe_status", "file": item.name, "idx": idx, "total": total})
        file_post({"type": "current", "message": f"[{idx}/{total}] 处理：{item.name}"})

        is_video = item.suffix.lower() in VIDEO_EXTS
        is_audio = item.suffix.lower() in AUDIO_EXTS
        is_subtitle = item.suffix.lower() in SUB_EXTS
        if not is_video and not is_audio and not is_subtitle:
            raise RuntimeError(f"不支持的文件格式: {item.suffix}")

        if is_video:
            output_dir = item.parent
            if not ffmpeg:
                raise RuntimeError("ffmpeg 未找到，请放在应用目录下")
            if not ffprobe:
                raise RuntimeError("ffprobe 未找到，请放在应用目录下")
        else:
            # 音频与字幕文件：输出都直接写到文件所在目录（字幕不因同名视频进子目录）
            output_dir = item.parent
        output_dir.mkdir(parents=True, exist_ok=True)

        stem = safe_stem(item.name)
        final_srt = output_dir / f"{stem}.srt"
        if not correcting:
            record = opts.get("_completed_outputs", {}).get(str(item.resolve()))
            if isinstance(record, dict) and "source_stamp" in record and item.is_file():
                if list(file_stamp(item)) != record["source_stamp"]:
                    if find_existing_subtitle(item) or _retry_state_stems(output_dir, stem):
                        raise RuntimeError("同路径的媒体已更换，请先移开旧字幕和翻译断点，或选择纠正语言从头转写")
                elif skip_completed and not completion_matches(item, record):
                    previous = record.get("path")
                    if isinstance(previous, str) and Path(previous) == final_srt and final_srt.is_file():
                        raise RuntimeError("上次生成的字幕已被改动，请核对后使用「开始处理」，或先移开该字幕")
                    file_post({"type": "log", "level": "WARNING",
                               "message": "上次成品已更改或移走，不按完成记录跳过"})

        if skip_completed:
            state_stems = _retry_state_stems(output_dir, stem)
            verified = None if state_stems else _verified_retry_output(item, final_srt, opts, ffmpeg, ffprobe)
            # 探测 MKV 可能耗时，期间收到停止或暂停时不能直接把该项移出队列。
            checkpoint = opts.get("_is_stopped")
            if self.stop_requested or (checkpoint and checkpoint()):
                return None
            if verified is not None:
                done_marker, checked = verified
                require_unchanged(checked)
                file_post({"type": "log", "message": f"跳过：{item.name} 已完成", "level": "INFO"})
                file_post({"type": "progress", "percent": 100, "stage": "跳过",
                           "detail": "已完成，跳过", "total": total, "cache": 0})
                # 跳过的文件转写/翻译均视为完成（counter 上报真实完成数）
                self._bump_counter("transcribed")
                self._bump_counter("translated")
                self._post_counter(file_post, total)
                file_post({"type": "current", "message": f"[{idx}/{total}] 跳过：{item.name}"})
                file_post({"type": "file_completed", "path": str(item), "skipped": True, "output": str(done_marker)})
                return None
            src_srt_for_retry: Optional[Path] = None
            if state_stems:
                file_post({"type": "log", "message": f"发现未完成的翻译状态，准备断点续翻：{item.name}", "level": "INFO"})
                if is_subtitle:
                    # 字幕文件的"原文字幕"就是输入文件本身
                    src_srt_for_retry = item
                elif stem.lower() in state_stems and final_srt.is_file():
                    # 同名外挂本身也可能是原稿，只有对应断点才能让它优先于带语言后缀的字幕。
                    src_srt_for_retry = final_srt
                else:
                    src_srt_for_retry = find_existing_subtitle(item, resume_stems=state_stems)
                if src_srt_for_retry:
                    file_post({"type": "file_mode", "needs_transcribe": False, "idx": idx})
                    file_post({"type": "log", "message": f"恢复翻译：使用已有字幕 {src_srt_for_retry.name}", "level": "INFO"})
                    self._bump_counter("transcribed")
                    self._post_counter(file_post, total)
                    return {
                        "source_srt": src_srt_for_retry,
                        "detected_lang": _subtitle_language(language, src_srt_for_retry, stem),
                        "item": item,
                        "output_dir": output_dir,
                        "idx": idx,
                        "total": total,
                        "_ffmpeg": ffmpeg,
                        "_input_stamp": file_stamp(item) if item.is_file() else None,
                    }
                else:
                    file_post({"type": "log", "message": "未找到对应的原文字幕文件，重新处理", "level": "INFO"})
                    if not item.exists():
                        raise RuntimeError(f"视频文件不存在且无法恢复: {item}")
            else:
                if not item.exists():
                    raise RuntimeError(f"文件不存在: {item}")
        else:
            if not item.exists():
                raise RuntimeError(f"文件不存在: {item}")

        input_stamp = file_stamp(item)
        source_srt: Optional[Path] = None
        detected_lang = language
        if is_video or is_audio:
            existing = None if correcting else find_existing_subtitle(item)
            if existing:
                file_post({"type": "file_mode", "needs_transcribe": False, "idx": idx})
                file_post({"type": "log", "message": f"发现已有字幕：{existing.name}", "level": "INFO"})
                source_srt = existing
                detected_lang = _subtitle_language(language, existing, stem)
                file_post({"type": "progress", "percent": 10, "stage": "读取字幕",
                           "detail": f"使用已有字幕: {existing.name}", "total": total, "cache": 0})
            else:
                if self.stop_requested:
                    return None
                if prepare_whisper:
                    prepare_whisper()
                if self.stop_requested:
                    return None
                if correcting:
                    _archive_correction_files(item, language, file_post)
                source_srt, detected_lang = self.transcriber.transcribe_video(
                    item, output_dir, {
                        **opts, "_ffmpeg": ffmpeg, "_ffprobe": ffprobe,
                        "_idx": idx, "_total": total, "_is_audio": is_audio,
                        "post": file_post})
        else:
            file_post({"type": "file_mode", "needs_transcribe": False, "idx": idx})
            source_srt = item
            file_post({"type": "progress", "percent": 0, "stage": "读取字幕",
                       "detail": f"读取字幕文件: {item.name}", "total": total, "cache": 0})
        if self.stop_requested:
            return None

        self._bump_counter("transcribed")
        self._post_counter(file_post, total)
        return {
            "source_srt": source_srt,
            "detected_lang": detected_lang,
            "item": item,
            "output_dir": output_dir,
            "idx": idx,
            "total": total,
            "_ffmpeg": ffmpeg,
            "_input_stamp": input_stamp,
        }

    def _translate_stage(self, result: dict, opts: dict, post: Callable) -> None:
        """翻译阶段：消费转写结果，执行翻译+整理输出"""
        translate_stage(result, opts, self._idx_post(post, result["idx"], result["total"]))
