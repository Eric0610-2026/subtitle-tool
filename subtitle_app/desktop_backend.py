"""JSON-lines adapter for the desktop application."""

import json
import logging
import os
import re
import stat
import sys
import threading
import time
import traceback
from collections import Counter
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import local_service, muxer, srt_utils as srt, translation
from .checkpoints import CheckpointJournal, replay_transcript
from .config import cfg
from .handoff import HANDOFF_PORT, decode_handoff_request
from .pipeline import SubtitleWorker, completion_matches
from .power import EnergyUsage, HardwareMonitor
from .translator import _copy_unique_backup, _progress_file_lock, load_history

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "subtitle_app" / "config.json"
CACHE = "cache/.subtitle_translation_cache.json"
MEDIA_EXTS = sorted((srt.VIDEO_EXTS - set(cfg.app.scan_skip_exts)) | srt.AUDIO_EXTS)
_MEDIA_SUFFIXES = tuple(MEDIA_EXTS)
SETTING_FIELDS = {
    "app": {"default_video_dir": "default_video_dir"},
    "whisper": {key: key for key in (
        "model_dir", "language", "extract_audio", "vad_filter", "reuse_auto_lang",
    )},
    "translation": {
        "translation_batch_size": "batch_size",
        **{key: key for key in (
            "target_lang", "name_glossaries", "translation_only", "send_all",
            "pause_before_embed", "backup_max_files",
        )},
    },
}
logger = logging.getLogger(__name__)


def find_tool(name):
    return srt.find_tool(f"{name}.exe", ROOT) or srt.find_tool(name, ROOT)


def _queue_entries(raw: bytes) -> tuple[list, bool]:
    """完整文件照常解析，截断时仅保留数组开头能连续读出的完整值。"""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        text = error.object[:error.start].decode("utf-8-sig")
    else:
        try:
            values = json.loads(text)
            return (values, False) if isinstance(values, list) else ([], True)
        except (ValueError, RecursionError):
            pass
    header = re.match(r"\s*\[\s*", text)
    if not header:
        return [], True
    decoder = json.JSONDecoder()
    delimiter = re.compile(r"\s*,\s*")
    values = []
    pos = header.end()
    while pos < len(text):
        try:
            value, pos = decoder.raw_decode(text, pos)
        except (ValueError, RecursionError):
            break
        values.append(value)
        separator = delimiter.match(text, pos)
        if not separator:
            break
        pos = separator.end()
    return values, True


def _history_paths(values: list[str]) -> set[Path]:
    """历史写入时已保存完整路径，只有旧版相对路径需要再次解析。"""
    return {path if path.is_absolute() and ".." not in path.parts else path.resolve()
            for path in map(Path, values)}


class _PreviewChanged(Exception):
    """预览打开后字幕或其增量断点发生了变化。"""


def _optional_stamp(path: Path) -> srt.FileStamp | None:
    try:
        return srt.file_stamp(path)
    except FileNotFoundError:
        return None


def _preview_revision(file: Path) -> str:
    """版本只在后端比较，避免桌面端 JSON 转换丢失大整数精度。"""
    stamps = [_optional_stamp(file)]
    if file.name.lower().endswith(".partial.srt"):
        stamps.append(_optional_stamp(CheckpointJournal(file).path))
        stamps.append(_optional_stamp(file.with_suffix(".srt.meta.json")))
    return json.dumps(stamps, separators=(",", ":"))


def _fallback_keys(blocks: list[str], rows) -> set[tuple[str, str]]:
    """把翻译阶段的零基行号固定为编号和正文，偏移时间或增删其他段落后仍可定位。"""
    keys = set()
    for row in rows:
        if type(row) is int:
            if 0 <= row < len(blocks) and (key := srt.subtitle_fallback_key(blocks[row])):
                keys.add(key)
        elif isinstance(row, (list, tuple)) and len(row) == 2 and all(isinstance(v, str) for v in row):
            keys.add(tuple(row))
    return keys


class RunResults:
    """一轮任务跨批次累计每个文件的实际处理时间，不计排队和暂停时间。"""

    def __init__(self, kind):
        self.kind = kind
        self.started = time.strftime("%Y-%m-%d %H:%M:%S")
        self.rows = {}
        self.current = None
        self.since = 0

    def add(self, paths):
        for path in paths:
            self.rows.setdefault(str(path), {"path": str(path), "outputs": [], "seconds": 0.0,
                                             "status": "", "reason": ""})

    def begin(self, path):
        self.current = self.rows[str(path)]
        self.since = time.monotonic()

    def output(self, path):
        if self.current is not None:
            self.current["outputs"].append(str(path))

    def end(self, status="", reason=""):
        if self.current is not None:
            self.current["seconds"] += time.monotonic() - self.since
            self.current.update(status=status, reason=reason)
            self.current = None

    def summary(self, stopped, error=""):
        self.end()
        for row in self.rows.values():
            if not row["status"]:
                row.update(status="已停止" if stopped else "失败",
                           reason="用户停止" if stopped else error or "任务未完成")
            row["elapsed"] = srt.fmt_duration(row["seconds"])
        return {"kind": self.kind, "started": self.started, "rows": list(self.rows.values())}


class DesktopBackend:
    def __init__(self, send):
        self.send = send
        self.worker = SubtitleWorker()
        self.lock = threading.RLock()
        self.queue_path = ROOT / "cache" / "desktop_queue.json"
        self.results_path = ROOT / "cache" / "last_results.json"
        self._queue_warning = ""
        self._queue_read_failed = False
        self._damaged_queue = None
        self._queue_journal = CheckpointJournal(self.queue_path)
        self._removed_count = 0
        self.jobs = self._restore_queue()
        self.saved_jobs = tuple(self.jobs)
        self.queue_deltas = False
        self.queue_appends = False
        self.unchecked: set[Path] = set()
        self._queue_rows: dict[Path, dict] = {}
        self.resume = threading.Condition(self.lock)
        self.hold = False
        self.paused_at = None
        self.paused_seconds = 0.0
        self.results = None
        self.energy = None
        self.monitor_visible = True
        self.monitor_wake = threading.Event()
        self.batch_paths = set()
        self.task = None
        self.settled = False
        self.task_kind = None
        self.closing = False
        self.stop_thread = None
        self.pause = None
        self.history_path = ROOT / srt.IGNORE_FILE
        self._done_index: tuple[srt.FileStamp, dict[Path, dict | None]] | None = None
        old_history = ROOT / ".subtitle_progress.json"
        if old_history.is_file() and not self.history_path.exists():
            srt.save_json(self.history_path, srt.load_json(old_history))
        self.ignored = _history_paths(self.history()["ignored"])
        self.settings = {
            key: getattr(getattr(cfg, group), field)
            for group, fields in SETTING_FIELDS.items() for key, field in fields.items()
        }
        self.settings["model_dir"] = self.resolve_model_dir(self.settings["model_dir"])
        self.settings["name_glossaries"] = translation.normalize_name_glossaries(
            self.settings["name_glossaries"])

    def emit(self, event):
        if event.get("type") == "preview" and event.get("source_path"):
            try:
                revision = _preview_revision(Path(event["source_path"]))
            except OSError:
                # 中断预览仍可另存，不能在未知原件状态下直接覆盖。
                revision = ""
            event = {**event, "revision": revision}
        if event.get("type") == "preview" and event.get("fallback_rows"):
            # 在编辑器有机会修改正文前记录原始标记，普通预览不需要拆分全文。
            blocks = srt.split_srt_blocks(event["message"])
            event = {**event, "fallback_rows": sorted(_fallback_keys(blocks, event["fallback_rows"]))}
        self.send({"event": event})

    def log(self, message, level="INFO", trace=None):
        logger.log(getattr(logging, level, logging.INFO), "%s", message)
        self.emit({"type": "log", "message": message, "level": level, "trace": trace})

    @staticmethod
    def resolve_model_dir(value):
        return str((ROOT / Path(value).expanduser()).resolve()) if value else ""

    def initial_state(self):
        warnings = [f"未找到 {tool}，请检查项目 tools 目录或系统 PATH"
                    for tool in ("ffmpeg", "ffprobe") if not find_tool(tool)]
        if self._queue_warning:
            warnings.append(self._queue_warning)
        results = srt.load_json(self.results_path)
        try:
            if not isinstance(results, dict):
                raise ValueError("处理结果不是对象")
            json.dumps(results, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (ValueError, RecursionError):
            results = {}
            warnings.append("上次处理结果含无效数据，本次未显示该记录。")
        if not self.settings["model_dir"] or not (Path(self.settings["model_dir"]) / "model.bin").is_file():
            warnings.append(f"未找到 Whisper 的 model.bin：{self.settings['model_dir']}")
        defaults = srt.load_json(CONFIG.with_name("config.example.json")).get("theme", {})
        themes = {}
        for mode in ("light", "dark"):
            colors = getattr(cfg.theme, mode, None)
            themes[mode] = {
                key: color for key, color in getattr(colors, "__dict__", {}).items()
                if isinstance(color, str) and color != defaults.get(mode, {}).get(key)
            }
        # Older configs used a dark default header even in the light theme.
        if themes["light"].get("header", "").strip().lower() == "#1a1a2e":
            themes["light"].pop("header")
        return {
            "settings": self.settings, "jobs": self.queue(), "busy": self.task_kind,
            "results": results,
            "warnings": warnings, "handoffPort": HANDOFF_PORT,
            "media": [ext[1:] for ext in MEDIA_EXTS],
            "videos": [ext[1:] for ext in sorted(srt.VIDEO_EXTS)],
            "languages": vars(cfg.translation_lang_names),
            "themeOverrides": themes,
            "analyzeFields": True,
            "window": {key: getattr(cfg.app, "window_" + key)
                       for key in ("width", "height", "min_width", "min_height")},
            "maxLogs": cfg.app.max_log_lines,
        }

    def save_settings(self, values, permanent):
        updated = {**self.settings, **{key: values[key] for key in self.settings
                                      if key != "name_glossaries" and key in values}}
        updated["model_dir"] = self.resolve_model_dir(updated["model_dir"].strip())
        updated["default_video_dir"] = updated["default_video_dir"].strip()
        updated["name_glossaries"] = {
            lang: names for lang, text in values["glossary_texts"].items()
            if (names := translation.parse_name_glossary(text))
        }
        for key, lower, upper in (("translation_batch_size", 10, 5000), ("backup_max_files", 0, 10000)):
            value = updated[key]
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError(f"数值须介于 {lower} 和 {upper} 之间")
        if permanent:
            raw = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
            saved = dict(updated)
            model_dir = saved["model_dir"]
            if model_dir and Path(model_dir).is_relative_to(ROOT):
                saved["model_dir"] = Path(model_dir).relative_to(ROOT).as_posix()
            for group, fields in SETTING_FIELDS.items():
                raw.setdefault(group, {}).update({field: saved[key] for key, field in fields.items()})
            srt.save_json(CONFIG, raw)
        self.settings = updated
        self.log("设置已永久保存" if permanent else "设置已应用（本次运行有效）")
        return updated

    def _restore_queue(self) -> list[Path]:
        try:
            original = self.queue_path.read_bytes()
        except FileNotFoundError:
            return []
        except OSError:
            self._queue_read_failed = True
            self._queue_warning = "待处理队列无法读取，已禁止覆盖原文件。本次队列更改无法保存。"
            return []
        entries, damaged = _queue_entries(original)
        paths = (Path(value) for value in entries if srt.valid_saved_path(value))
        jobs = list(dict.fromkeys(path for path in paths
                                  if path.is_absolute() and path.suffix.lower() in MEDIA_EXTS))
        if damaged or len(jobs) != len(entries):
            self._damaged_queue = original
            self._queue_warning = f"待处理队列含异常数据，已恢复 {len(jobs)} 项。首次改写前会备份原文件。"
        elif self._queue_journal.path.exists():
            removed = set()
            for entry in self._queue_journal.records():
                if not srt.valid_saved_path(entry.get("removed")):
                    break
                removed.add(Path(entry["removed"]))
            jobs = [path for path in jobs if path not in removed]
            # 旧日志只回放一次，恢复后的第一次修改重新建立快照。
            self._removed_count = len(removed)
        return jobs

    def _queue_row(self, path: Path, size: int | None = None) -> dict:
        return {"path": str(path), "name": path.name, "size": srt.fmt_file_size(path, size),
                "audio": path.suffix.lower() in srt.AUDIO_EXTS,
                "ignored": path in self.ignored, "active": path in self.batch_paths}

    def queue(self):
        # 只缓存当前队列。状态变化时替换整行，避免修改已发布的快照。
        rows = {}
        for path in self.jobs:
            row = self._queue_rows.get(path)
            ignored, active = path in self.ignored, path in self.batch_paths
            if row is None:
                row = self._queue_row(path)
            elif row["ignored"] != ignored or row["active"] != active:
                row = {**row, "ignored": ignored, "active": active}
            rows[path] = row
        self._queue_rows = rows
        return list(rows.values())

    def _save_queue(self, snapshot: tuple[Path, ...], completed: Path | None) -> None:
        # 大批次逐项出队时只追加删除记录。追加、重排、批次收尾都先原子写完整快照。
        if (completed is not None and snapshot and len(snapshot) + 1 == len(self.saved_jobs)
                and (self._removed_count or len(self.saved_jobs) >= 128)
                and self._removed_count < 512):
            try:
                if not self._removed_count:
                    self._queue_journal.start()
                self._queue_journal.append({"removed": str(completed)})
                self._removed_count += 1
                return
            except OSError:
                # 重启、断点截断或增量写失败时，用当前内存队列修复磁盘快照。
                pass
        srt.save_json(self.queue_path, list(map(str, snapshot)), indent=None)
        if self._removed_count or self._queue_journal.path.exists():
            self._queue_journal.clear()
        self._removed_count = 0

    def publish_queue(self, *, completed: Path | None = None, added: int | None = None):
        snapshot = tuple(self.jobs)
        if snapshot != self.saved_jobs or (self._removed_count and completed is None and added is None):
            try:
                if self._queue_read_failed:
                    raise OSError(self._queue_warning)
                if self._damaged_queue is not None:
                    if self.queue_path.read_bytes() != self._damaged_queue:
                        raise OSError("待处理队列已被外部修改，已保留磁盘上的文件")
                    backup = _copy_unique_backup(self.queue_path, self.queue_path.parent,
                                                 "desktop_queue.recovery.json")
                    self._damaged_queue = None
                    self._queue_warning = f"原待处理队列已备份至 {backup.name}"
                    self.log(self._queue_warning, "WARNING")
                self._save_queue(snapshot, completed)
                self.saved_jobs = snapshot
            except OSError as error:
                self.log(f"保存待处理队列失败：{error}", "WARNING")
        # 两种增量能力分别协商。重复导入仍返回计数，无需重发未变的队列。
        if self.queue_appends and added is not None:
            if added:
                rows = [self._queue_rows[path] for path in self.jobs[-added:]]
                self.emit({"type": "queue", "added": rows})
            return
        if self.queue_deltas and completed is not None:
            row = self._queue_rows.pop(completed, None)
            if row is not None:
                self.emit({"type": "queue", "removed": row["path"]})
                return
        self.emit({"type": "queue", "jobs": self.queue()})

    def _completed_paths(self) -> dict[Path, dict | None]:
        """连续导入时复用已完成路径。历史原子替换后，下次导入重新建立索引。"""
        try:
            stamp = srt.file_stamp(self.history_path)
        except OSError:
            self._done_index = None
            stamp = None
        if self._done_index and self._done_index[0] == stamp:
            return self._done_index[1]
        history = self.history(include_outputs=True)
        done = {path: history["outputs"].get(str(path)) for path in _history_paths(history["done"])}
        # 只复用非空的成功读取。若读取期间文件发生变化，旧标记不会匹配下一次查询。
        self._done_index = (stamp, done) if done and stamp else None
        return done

    def add(self, paths, check_done=True, files_only=False):
        known = set(self.jobs)
        done = self._completed_paths() if check_done else {}
        counts = {"added": 0, "skipped": 0, "invalid": 0}
        legacy_skips = 0
        for value in paths:
            path = Path(value)
            if not path.is_absolute() and files_only:
                counts["invalid"] += 1
                continue
            try:
                if not files_only and path.is_dir():
                    # Windows 已在目录枚举时返回普通文件的属性和大小。父目录只需解析一次。
                    directory = path.resolve()
                    with os.scandir(directory) as entries:
                        candidates = [(directory / entry.name, entry) for entry in entries
                                      if entry.name.lower().endswith(_MEDIA_SUFFIXES)]
                    candidates.sort(key=lambda candidate: candidate[0])
                else:
                    candidates = [(path, None)]
            except (OSError, RuntimeError, ValueError) as error:
                self.log(f"无法读取目录 {path}：{error}", "WARNING")
                counts["invalid"] += 1
                continue
            valid = False
            for candidate, entry in candidates:
                size = None
                try:
                    if candidate.suffix.lower() not in MEDIA_EXTS:
                        continue
                    if entry is not None:
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISREG(info.st_mode) and not (
                                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                            size = info.st_size
                    # 保留单文件、符号链接及其他重解析点的目标检查和规范路径去重。
                    if size is None:
                        if not candidate.is_file():
                            continue
                        candidate = candidate.resolve()
                        if candidate.suffix.lower() not in MEDIA_EXTS:
                            continue
                except (OSError, RuntimeError, ValueError) as error:
                    self.log(f"无法读取文件 {candidate}：{error}", "WARNING")
                    continue
                valid = True
                if candidate in known:
                    counts["skipped"] += 1
                elif candidate in done and completion_matches(candidate, done[candidate]):
                    if not isinstance(done[candidate], dict) or "source_stamp" not in done[candidate]:
                        legacy_skips += 1
                    counts["skipped"] += 1
                else:
                    known.add(candidate)
                    self.jobs.append(candidate)
                    self._queue_rows[candidate] = self._queue_row(candidate, size)
                    counts["added"] += 1
            if not valid:
                counts["invalid"] += 1
        self.publish_queue(added=counts["added"])
        if legacy_skips:
            logger.info("按旧版完成记录跳过 %d 项，缺少文件标记，请核对同名替换的媒体", legacy_skips)
        return counts

    def handoff(self, request):
        paths, error = decode_handoff_request(request.encode("utf-8"))
        if error:
            return {"ok": False, "error": error}
        counts = self.add(paths, files_only=True)
        if counts["invalid"] == len(paths):
            return {"ok": False, "error": "没有可导入的视频或音频文件"}
        self.log(f"下载器导入：新增 {counts['added']} 个，跳过 {counts['skipped']} 个，无效 {counts['invalid']} 个")
        return {"ok": True, **counts}

    def change_queue(self, action, paths):
        if action == "reorder":
            order = list(map(Path, paths))
            if len(order) == len(self.jobs) and set(order) == set(self.jobs):
                self.jobs = order
            self.publish_queue()
            return
        selected = set(map(Path, paths))
        if action == "unchecked":
            self.unchecked = selected.intersection(self.jobs)
            return
        if action == "remove":
            self.unchecked.difference_update(selected)
            self.jobs = [p for p in self.jobs if p not in selected or p in self.batch_paths]
        elif action == "ignore":
            selected.intersection_update(self.jobs)
            selected.difference_update(self.batch_paths)
            ignored = self.ignored ^ selected
            with _progress_file_lock:
                history = load_history(self.history_path, for_update=True)
                srt.save_json(self.history_path, {**history, "ignored": sorted(map(str, ignored))})
            self.ignored = ignored
        self.publish_queue()

    def history(self, *, include_outputs=False):
        data = load_history(self.history_path)
        if include_outputs:
            return data
        return {key: data[key] for key in ("done", "ignored")}

    def remove_history(self, group, paths):
        self.require_idle()
        if group not in {"done", "ignored"}:
            raise ValueError("记录类型无效")
        data = load_history(self.history_path, for_update=True)
        removed = set(paths)
        if group == "done":
            for path in removed:
                data["outputs"].pop(path, None)
        data[group] = [item for item in data[group] if item not in removed]
        srt.save_json(self.history_path, data)
        if group == "ignored":
            self.ignored = _history_paths(data["ignored"])
            self.publish_queue()
        return {key: data[key] for key in ("done", "ignored")}

    def cache(self, paths=None, clear=False):
        cache = ROOT / CACHE
        if clear or paths is not None:
            self.require_idle()
            removed = translation.shared_cache_snapshot(cache) if clear else paths
            translation.remove_shared_cache_entries(removed, cache)
        return list(translation.shared_cache_snapshot(cache).items())

    @staticmethod
    def preview(path, media=False):
        file = Path(path)
        if media:
            stem = srt.safe_stem(file.name)
            for directory in (file.parent / stem, file.parent):
                if not directory.is_dir():
                    continue
                found = srt.find_existing_subtitle(file, directory=directory)
                if found:
                    return DesktopBackend.preview(str(found))
            return {"text": "", "path": None}
        if file.suffix.lower() != ".srt":
            raise ValueError("请选择 SRT 字幕")
        file = file.resolve()
        revision = _preview_revision(file)
        text = srt._read_text_auto(file)
        if file.name.lower().endswith(".partial.srt"):
            blocks = srt.parse_srt_text(text)
            if replay_transcript(file, blocks):
                text = "\n\n".join(f"{b.index}\n{b.timing}\n{b.text}" for b in blocks)
        if revision != _preview_revision(file):
            raise RuntimeError("读取期间字幕或断点已更改，请重新打开")
        return {"text": text, "path": str(file), "revision": revision}

    @staticmethod
    def analyze(text, fallback_rows=(), paired=False, offset=None, fields=("text", "blocks", "issues")):
        """旧客户端默认获取完整结果；分页和偏移无需额外执行全文质检。"""
        if offset is not None:
            text = srt.shift_srt_timestamps(text, offset)
        result = {"text": text} if "text" in fields else {}
        if "blocks" in fields or "issues" in fields:
            blocks = srt.split_srt_blocks(text)
            if "blocks" in fields:
                result["blocks"] = blocks
            if "issues" in fields:
                result["issues"] = srt.check_subtitle_quality(
                    blocks, _fallback_keys(blocks, fallback_rows), paired)
        return result

    def save_preview(self, path, text, revision=None, create_only=False):
        self.require_idle()
        file = Path(path)
        if file.suffix.lower() != ".srt":
            raise ValueError("请选择 SRT 字幕")
        journal = CheckpointJournal(file) if file.name.lower().endswith(".partial.srt") else None
        delta_stamp = _optional_stamp(journal.path) if journal else None

        def check_revision():
            if revision is not None and (not revision or revision != _preview_revision(file)):
                raise _PreviewChanged
            if journal and (create_only or not file.exists()):
                if journal.path.exists() or file.with_suffix(".srt.meta.json").exists():
                    raise _PreviewChanged

        try:
            check_revision()
            srt.save_subtitle(file, text, replace=not create_only, before_publish=check_revision)
        except _PreviewChanged:
            return {"conflict": True}
        except FileExistsError:
            if create_only:
                return {"conflict": True}
            raise
        if journal and _optional_stamp(journal.path) != delta_stamp:
            # 在最终替换与清理之间也可能有新进度，不能将其当成本次已合并的增量。
            self.log(f"字幕已保存，保留了保存期间变化的增量断点：{journal.path.name}", "WARNING")
            return {"revision": ""}
        if journal and delta_stamp is not None and not create_only:
            journal.clear()
        self.log(f"已保存字幕：{file.name}")
        return {"revision": _preview_revision(file)}

    def require_idle(self):
        if self.closing or self.task_kind is not None:
            raise RuntimeError("请等待当前任务结束")

    def set_monitor_visible(self, visible):
        self.monitor_visible = visible
        self.monitor_wake.set()

    def monitor_hardware(self):
        monitor = HardwareMonitor()
        try:
            while not self.closing:
                self.monitor_wake.clear()
                with self.lock:
                    energy = self.energy
                    visible = self.monitor_visible
                if not visible and energy is None:
                    self.monitor_wake.wait()
                    continue
                try:
                    reading = monitor.sample()
                except Exception:
                    logger.debug("硬件采样失败", exc_info=True)
                    reading = {"type": "hardware", "devices": [], "source": "", "watts": None}
                with self.lock:
                    if energy is not None and energy is self.energy:
                        energy.sample(reading)
                if self.monitor_visible and not self.closing:
                    self.emit(reading)
                idle_interval = 3 if reading["devices"] or reading["watts"] else 30
                self.monitor_wake.wait(2 if energy else idle_interval)
        finally:
            monitor.close()

    def launch(self, kind, handler, *args):
        self.require_idle()
        self.worker.stop_requested = False
        self.settled = False
        self.task_kind = kind
        self.paused_seconds = 0.0
        self.results = None
        if kind in {"pipeline", "embed", "extract"}:
            self.energy = EnergyUsage()
            self.monitor_wake.set()
        self.task = threading.Thread(target=self.run_task, args=(handler, args), daemon=True)
        self.emit({"type": "busy", "kind": kind})
        self.task.start()

    def run_task(self, handler, args):
        try:
            handler(*args)
        except Exception as error:
            logger.exception("后台任务失败")
            self.save_results(str(error))
            self.emit({"type": "error", "message": str(error), "trace": traceback.format_exc()})
        finally:
            with self.lock:
                stopping = self.stop_thread
                if not stopping:
                    self.finish_task()
            if stopping:
                stopping.join()
                with self.lock:
                    self.finish_task()

    def finish_task(self):
        self.stop_thread = None
        self.set_paused(False)
        self.clear_pause()
        self.batch_paths.clear()
        self.task_kind = None
        self.publish_queue()
        self.emit({"type": "busy", "kind": None})

    def save_results(self, error=""):
        with self.lock:
            self.settled = True
            stopped = self.worker.stop_requested
            energy = self.energy.finish() if self.energy else None
            self.energy = None
        if self.results is None:
            return stopped
        summary = self.results.summary(stopped, error)
        if energy is not None:
            summary["energy"] = energy
        self.results = None
        try:
            srt.save_json(self.results_path, summary)
        except OSError as exc:
            self.log(f"保存处理结果失败：{exc}", "WARNING")
        self.emit({"type": "results", "summary": summary})
        return stopped

    def set_paused(self, value):
        with self.resume:
            if value and (self.settled or self.task_kind not in {"pipeline", "embed", "extract"}
                          or self.worker.stop_requested or self.pause):
                return
            if self.hold == value:
                return
            self.hold = value
            if not value:
                if self.paused_at is not None:
                    duration = time.monotonic() - self.paused_at
                    self.paused_seconds += duration
                    if self.results and self.results.current is not None:
                        self.results.since += duration
                    self.paused_at = None
                    if self.energy and not self.worker.stop_requested:
                        self.energy.resume()
                        self.monitor_wake.set()
                self.resume.notify_all()
            self.emit({"type": "hold", "state": "pending" if value else "running"})

    def checkpoint(self):
        with self.resume:
            if self.hold and self.paused_at is None:
                self.paused_at = time.monotonic()
                if self.energy:
                    self.energy.pause()
                self.emit({"type": "hold", "state": "paused"})
            while self.hold and not self.worker.stop_requested:
                self.resume.wait()
            return self.worker.stop_requested

    def start_processing(self, translate=True, retry=False, unchecked=(), correction=None):
        excluded = set(map(Path, unchecked)).intersection(self.jobs)
        jobs = [p for p in self.jobs if p not in self.ignored and p not in excluded]
        if correction is not None:
            language = correction["language"]
            if (retry or language == "auto" or language not in vars(cfg.translation_lang_names)
                    or not re.fullmatch(r"[a-z]{2,3}", language)):
                raise ValueError("请指定有效的识别语言后从头转写")
            selected = set(map(Path, correction["paths"]))
            jobs = [p for p in jobs if p in selected]
        if not jobs:
            raise ValueError("请先添加待处理的视频或音频")
        opts = {
            **self.settings, "work_dir": str(ROOT), "skip_completed": retry,
            "translate_enabled": translate, "device": cfg.whisper.device,
            "compute_type": cfg.whisper.compute_type, "_is_stopped": self.checkpoint,
            "_register_proc": self.register_proc, "_unregister_proc": self.worker._unregister_proc,
        }
        self.require_idle()
        if correction is not None:
            opts.update(language=language, _correction_paths=set(jobs))
            self.log(f"纠正语言：仅本批使用 {language}，从头转写 {len(jobs)} 个文件")
        else:
            self.log(f"{'准备断点重试' if retry else '准备处理'} {len(jobs)} 个文件")
        history = load_history(self.history_path)
        opts["_completed_outputs"] = history["outputs"]
        if retry:
            opts["_completed_paths"] = _history_paths(history["done"])
        self.unchecked = excluded
        self.launch("pipeline", self.process, opts)

    def process(self, opts):
        self.results = RunResults("pipeline")
        seen = set()
        failures = []
        start = time.time()
        correction_paths = opts.get("_correction_paths")

        def pending(path):
            return (path not in self.ignored and path not in self.unchecked and path not in seen
                    and (correction_paths is None or path in correction_paths))

        while True:
            # 捕获本轮标记，不能让上一批迟到的回调使用下一批的计数器和路径集合。
            current_batch = object()

            def post(event, batch=current_batch):
                if batch is not current_batch:
                    return
                kind = event["type"]
                pending_pause = self.pause
                if pending_pause and time.monotonic() >= pending_pause[0] + 3600:
                    with self.lock:
                        self.clear_pause()
                if kind == "file_started":
                    self.results.begin(event["path"])
                    self.emit(event)
                elif kind == "file_waiting":
                    self.results.end()
                    self.emit(event)
                elif kind == "file_failed":
                    self.results.end("失败", event["reason"])
                    self.emit(event)
                elif kind in {"done", "error"}:
                    terminal.update(event)
                elif kind == "file_mode":
                    if not event["needs_transcribe"]:
                        overall.set_file_translation_only(event["idx"])
                elif kind == "file_completed":
                    path = Path(event["path"])
                    with self.lock:
                        if batch is not current_batch or path not in self.batch_paths:
                            return
                        if event.get("skipped"):
                            self.results.output(event["output"])
                        self.results.end("跳过" if event.get("skipped") else "成功")
                        self.jobs.remove(path)
                        self.unchecked.discard(path)
                        self.batch_paths.remove(path)
                        self.publish_queue(completed=path)
                elif kind == "pause_before_embed":
                    self.request_pause(event)
                else:
                    if kind == "output_path":
                        self.results.output(event["path"])
                    if kind == "progress" and event.get("idx"):
                        overall.start_ts = batch_start + self.paused_seconds - prior_pauses
                        percent = overall.tick(event["idx"], event.get("percent", 0), event.get("stage", ""))
                        remaining, eta = overall.eta()
                        event = {**event, "overall": percent, "remaining": remaining, "eta": eta}
                    self.emit(event)

            terminal = {}
            with self.lock:
                if not any(map(pending, self.jobs)) or self.checkpoint():
                    break
                # 暂停等待会释放锁，恢复后再选取任务并立即标记本批。
                jobs = [p for p in self.jobs if pending(p)]
                if not jobs:
                    break
                overall = srt.OverallProgress(len(jobs), cfg.progress.transcribe_weight)
                overall.start()
                batch_start = overall.start_ts
                prior_pauses = self.paused_seconds
                self.results.add(jobs)
                self.batch_paths = set(jobs)
                seen.update(self.batch_paths)
                for path in jobs:
                    self._queue_rows.pop(path, None)
                self.publish_queue()
                self.emit({"type": "batch", "total": len(jobs), "first": len(seen) == len(jobs)})
                self.worker.start(jobs, {**opts, "post": post})
            self.worker.thread.join()
            with self.lock:
                current_batch = None
                self.clear_pause()
                if self.worker.stop_requested:
                    break
                if not terminal:
                    terminal = {"type": "error", "message": "处理线程退出，未收到批次结果"}
                elif terminal["type"] == "done" and not terminal.get("failed") and self.batch_paths:
                    # 批次结束不能替代单文件的成功凭据。未完成项仍留在队列中。
                    terminal = {"type": "error",
                                "message": f"批次结束时仍有 {len(self.batch_paths)} 个文件未完成，已保留在队列"}
                if terminal.get("type") == "error" or terminal.get("failed"):
                    failures.append(terminal.get("message", "处理失败"))
                    self.results.end()
                    for path in jobs:
                        row = self.results.rows[str(path)]
                        if not row["status"]:
                            row.update(status="失败", reason=failures[-1])
                    self.log(failures[-1], "ERROR", terminal.get("trace"))
        stopped = self.save_results()
        message = "用户已停止处理" if stopped else "所有批次处理完成"
        if failures:
            message += "，部分任务失败，详见日志"
        self.emit({"type": "done", "message": message, "stopped": stopped,
                   "failed": bool(failures), "elapsed": srt.fmt_duration(time.time() - start - self.paused_seconds),
                   "files": len(seen)})

    def register_proc(self, process):
        self.worker._register_proc(process)
        if self.worker.stop_requested and process.poll() is None:
            process.terminate()

    def request_pause(self, event):
        with self.lock:
            if self.checkpoint():
                event["response"].cancel()
                return
            token = time.monotonic()
            self.pause = (token, event["response"])
            if self.energy:
                self.energy.pause()
            self.emit({key: value for key, value in event.items() if key != "response"} | {"token": token})

    def clear_pause(self):
        if self.pause:
            self.pause = None
            if self.energy and not self.worker.stop_requested:
                self.energy.resume()
                self.monitor_wake.set()
            self.emit({"type": "pause_closed"})

    def finish_pause(self, token, action, text=None):
        if not self.pause or self.pause[0] != token or self.worker.stop_requested:
            return
        if time.monotonic() < token + 3600:
            _, response = self.pause
            if text is not None and not any(block.text.strip() for block in srt.parse_srt_text(text)):
                raise ValueError("未找到带时间轴和正文的字幕，请检查编辑内容后重试")
            response.action = "skip" if action == "skip" else "embed"
            response.modified_text = text
            response.event.set()
        self.clear_pause()

    def stop(self):
        with self.lock:
            if self.settled:
                return
            self.worker.stop_requested = True
        self.set_paused(False)
        if self.pause:
            self.pause[1].cancel()
            self.clear_pause()
        if self.task and self.task.is_alive() and self.stop_thread is None:
            self.stop_thread = threading.Thread(target=self.worker._terminate_all_procs, daemon=True)
            self.stop_thread.start()

    def model_states(self):
        name = self.worker.transcriber.loaded_model_name()
        loaded = local_service.is_service_running()
        owned = local_service.is_owned_service_running()
        return {"whisper": {"loaded": name is not None, "name": name},
                "hy-mt3": {"loaded": loaded, "owned": owned, "running":
                           loaded or owned or local_service.is_service_listening()}}

    def operate_model(self, model, action):
        if model not in {"whisper", "hy-mt3"} or action not in {"load", "unload"}:
            raise ValueError("模型操作无效")
        self.launch("model", self.change_model, model, action, self.settings)

    def change_model(self, model, action, settings):
        if model == "whisper":
            wh = self.worker.transcriber
            if action == "load":
                path = Path(settings["model_dir"])
                if not settings["model_dir"] or not (path / "model.bin").is_file():
                    raise RuntimeError(f"未找到 Whisper 的 model.bin：{path}")
                wh.load_whisper_model(path, cfg.whisper.device, cfg.whisper.compute_type, self.emit)
            else:
                wh.release_model()
            self.log("Whisper 已加载" if action == "load" else "Whisper 已卸下")
        else:
            if action == "load":
                ok, detail, _ = local_service.ensure_running(
                    stop_check=lambda: self.worker.stop_requested,
                    on_progress=lambda sec: self.emit({
                        "type": "model_progress", "message": f"等待 Hy-MT3 加载，已用 {sec} 秒",
                    }))
            else:
                ok, detail = local_service.shutdown_service()
            self.log(detail or "Hy-MT3 已就绪", "INFO" if ok else "ERROR")
        self.emit({"type": "models", "states": self.model_states()})

    @staticmethod
    def match(path):
        file = Path(path)
        if file.suffix.lower() == ".srt":
            match = srt.match_video_for_subtitle(file, file.parent)
        else:
            match = srt.find_existing_subtitle(file)
        return str(match) if match and match.is_file() else None

    def start_media(self, kind, entries, convert=False):
        ffmpeg = find_tool("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("未找到 ffmpeg")
        if kind not in {"embed", "extract"} or not entries:
            raise ValueError("请先添加文件")
        if kind == "embed":
            records = [(Path(video).resolve(), Path(sub).resolve()) for video, sub in entries]
        else:
            records = [(Path(video).resolve(), None) for video in entries]
        for video, subtitle in records:
            if not video.is_file() or video.suffix.lower() not in srt.VIDEO_EXTS:
                raise ValueError(f"视频文件无效：{video}")
            if subtitle is not None and (not subtitle.is_file() or subtitle.suffix.lower() != ".srt"):
                raise ValueError(f"SRT 文件无效：{subtitle}")
        self.launch(kind, self.process_media, kind, records, ffmpeg, convert)

    def process_media(self, kind, records, ffmpeg, convert):
        self.results = RunResults(kind)
        self.results.add(video for video, _ in records)
        # 一份字幕可以配给不同视频。失败或停止的配对仍需要原字幕才能重试。
        remaining = Counter(sub for _, sub in records if sub is not None)
        subtitle_inputs = {}
        success = 0
        converted = 0
        self.emit({"type": "batch", "total": len(records), "first": True})
        for index, (video, subtitle) in enumerate(records, 1):
            if self.checkpoint():
                break
            self.results.begin(video)
            reason = ""
            self.log(f"[{index}/{len(records)}] {video.name}")
            args = (ffmpeg, self.emit, self.register_proc, self.worker._unregister_proc)
            retention = muxer.SourceRetention()
            try:
                required = {video: srt.file_stamp(video)}
                if kind == "embed":
                    if subtitle not in subtitle_inputs:
                        sources = {subtitle: srt.file_stamp(subtitle)}
                        if subtitle.name.lower().endswith(".partial.srt"):
                            delta = CheckpointJournal(subtitle).path
                            sources[delta] = _optional_stamp(delta)
                        subtitle_inputs[subtitle] = sources
                    else:
                        srt.require_unchanged(subtitle_inputs[subtitle])
                    required.update(subtitle_inputs[subtitle])
                    result, trusted = muxer.embed_subtitles_to_video(
                        video, subtitle, *args, stop_check=self.checkpoint, retention=retention)
                    # 暂停可能持续很久，先固定已验证的成品，恢复后不能信任同名替换件。
                    if result and trusted:
                        required[result] = srt.file_stamp(result)
                    if self.checkpoint():
                        break
                    if result and trusted:
                        self.media_output(result, required)
                        remaining[subtitle] -= 1
                        cleanup = (video, subtitle) if not remaining[subtitle] else (video,)
                        if retention.reason:
                            self.log(retention.reason, "WARNING")
                        else:
                            self.delete_media_sources(result, required, *cleanup)
                        success += 1
                    else:
                        reason = "嵌入失败或输出未通过验证，已保留源文件"
                else:
                    result, detail = muxer.extract_embedded_subtitle(video, *args, self.checkpoint)
                    if result and result.is_file():
                        required[result] = srt.file_stamp(result)
                        self.media_output(result, required)
                        success += 1
                        self.log(detail)
                        if convert and not self.checkpoint():
                            srt.require_unchanged(required)
                            mp4, trusted = muxer.convert_to_mp4(
                                video, *args, stop_check=self.checkpoint, required=required, retention=retention)
                            if mp4:
                                required[mp4] = srt.file_stamp(mp4)
                            if self.checkpoint():
                                break
                            if mp4:
                                self.media_output(mp4, required)
                            if trusted and mp4:
                                if retention.reason:
                                    self.log(retention.reason, "WARNING")
                                elif mp4 != video:
                                    self.delete_media_sources(mp4, required, video)
                                converted += 1
                            else:
                                reason = "字幕已提取，转换失败或输出未通过验证，已保留源文件"
                    else:
                        reason = f"提取失败：{detail}"
            except (OSError, ValueError, RuntimeError) as error:
                reason = str(error)
            if self.checkpoint():
                break
            if reason:
                self.log(f"{reason}：{video.name}", "WARNING")
            self.results.end("失败" if reason else "成功", reason)
            self.emit({"type": "media_progress", "index": index, "total": len(records)})
        total = len(records)
        message = f"{'嵌入' if kind == 'embed' else '提取'}完成 {success}/{total} 个"
        failed = success != total
        if kind == "extract" and convert:
            message += f"，转换成功 {converted}/{total} 个"
            failed = failed or converted != total
        stopped = self.save_results()
        self.emit({"type": "done", "stopped": stopped,
                   "failed": failed, "message": message})

    def media_output(self, result, required):
        srt.require_unchanged(required)
        self.results.output(result)
        self.emit({"type": "output_path", "path": str(result)})

    def delete_media_sources(self, result, required, *sources):
        for source in sources:
            if self.checkpoint():
                return
            if source.resolve() == result.resolve():
                continue
            srt.require_unchanged(required)
            if self.worker.stop_requested:
                return
            try:
                source.unlink()
                required.pop(source)
                if source.name.lower().endswith(".partial.srt"):
                    journal = CheckpointJournal(source)
                    if required.get(journal.path) is not None:
                        srt.require_unchanged({journal.path: required[journal.path]})
                        journal.clear()
                self.log(f"已删除源文件：{source.name}")
            except OSError as error:
                self.log(f"删除源文件失败：{error}", "WARNING")


    def close(self):
        with self.lock:
            self.closing = True
            self.monitor_wake.set()
            self.stop()
        if self.task:
            self.task.join()
        if self.worker.transcriber.is_loaded():
            self.worker.transcriber.release_model()
        ok, detail = local_service.shutdown_service()
        if not ok:
            self.log(f"退出时关闭 Hy-MT3 失败：{detail}", "WARNING")


def main():
    # Keep the RPC pipes separate from native libraries and media subprocesses.
    requests = os.fdopen(os.dup(sys.stdin.fileno()), "r", encoding="utf-8")
    wire = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", newline="\n")
    with open(os.devnull, "r") as null_input:
        os.dup2(null_input.fileno(), sys.stdin.fileno())
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    write_lock = threading.Lock()

    def send(message):
        with write_lock:
            wire.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
            wire.flush()

    log_path = ROOT / "logs" / "subtitle_tool.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        handlers=[RotatingFileHandler(log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")],
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    backend = DesktopBackend(send)
    threading.Thread(target=backend.monitor_hardware, name="power-monitor", daemon=True).start()
    commands = {name: getattr(backend, name) for name in (
        "initial_state", "save_settings", "add", "change_queue", "handoff", "history", "remove_history",
        "cache", "preview", "analyze", "save_preview", "start_processing", "finish_pause", "set_paused", "stop",
        "model_states", "operate_model", "match", "start_media", "set_monitor_visible",
    )}
    try:
        for line in requests:
            request = {}
            try:
                request = json.loads(line)
                command = request["command"]
                if command == "shutdown":
                    break
                with backend.lock:
                    if command == "initial_state":
                        backend.queue_deltas = request.get("queueDeltas") is True
                        backend.queue_appends = request.get("queueAppends") is True
                    result = commands[command](*request.get("args", []))
                send({"id": request["id"], "result": result})
            except BrokenPipeError:
                break
            except Exception as error:
                logger.exception("桌面端请求失败")
                send({"id": request.get("id"), "error": str(error)})
    finally:
        try:
            backend.close()
        finally:
            requests.close()
            wire.close()


if __name__ == "__main__":
    main()
