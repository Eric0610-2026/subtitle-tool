#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MKV 字幕软内嵌模块
"""
import json
import logging
import math
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Tuple

from .checkpoints import replay_transcript
from .config import cfg
from .srt_utils import (
    FileStamp, file_stamp, find_tool, parse_srt, parse_srt_text, publish_new_file,
    read_subtitle_text, require_unchanged, write_srt, sanitize_blocks,
)

logger = logging.getLogger(__name__)


def _temporary_output(directory: Path, suffix: str) -> Path:
    with tempfile.NamedTemporaryFile(dir=directory, suffix=suffix, delete=False) as file:
        return Path(file.name)


def _sanitize_srt_for_mux(srt_path: Path) -> Path:
    """内嵌前净化 SRT 时间戳，作为转写端净化的兜底（应对手动/历史字幕文件）。

    返回净化后的临时 SRT 路径（与源同目录，调用方负责清理）。"""
    if not srt_path.is_file():
        return srt_path
    text, encoding = read_subtitle_text(srt_path)
    blocks = parse_srt_text(text)
    if not blocks:
        return srt_path
    restored = replay_transcript(srt_path, blocks)
    before = [(b.start, b.end) for b in blocks]
    sanitize_blocks(blocks)
    # 先比较块数：sanitize_blocks 会就地过滤空文本块，块数可能减少；
    # 若只用 zip 比较公共前缀，末尾空块被过滤时会被误判为"未变化"而跳过净化。
    changed = restored or len(before) != len(blocks) or any(
        times != (b.start, b.end) for times, b in zip(before, blocks))
    if not changed and encoding == "utf-8-sig":
        return srt_path
    out = _temporary_output(srt_path.parent, ".mux.sanitized.srt")
    try:
        if changed:
            write_srt(out, blocks, [b.text for b in blocks])
        else:
            # FFmpeg 默认按 UTF-8 解码。仅转换编码时保留手工排版及编号。
            out.write_text(text, encoding="utf-8")
    except Exception:
        _cleanup_file(out)
        raise
    return out


_MKV_MIN_SIZE = 1024  # 有效 MKV 最小字节数


def _candidate_stamp(path: Path, min_size: int) -> Optional[FileStamp]:
    """在探测和暂停前记录候选，避免把验证结果用于已被换掉的文件。"""
    if not path.is_file():
        return None
    stamp = file_stamp(path)
    _, _, size, _ = stamp
    return stamp if size > min_size else None


def _find_sibling_probe(ffmpeg_bin: str) -> Optional[str]:
    """在 ffmpeg 同目录查找 ffprobe"""
    parent = Path(ffmpeg_bin).parent
    for name in ("ffprobe.exe", "ffprobe"):
        p = parent / name
        if p.is_file():
            return str(p)
    return None


def _resolve_probe(ffmpeg_bin: str) -> Optional[str]:
    """优先使用配套的 ffprobe，也允许两个工具位于不同目录。"""
    root = Path(__file__).resolve().parent.parent
    return (_find_sibling_probe(ffmpeg_bin) or find_tool("ffprobe.exe", root)
            or find_tool("ffprobe", root))


@dataclass
class _MediaInfo:
    duration: Optional[float]
    videos: int
    audios: int
    subtitles: list[dict]
    other_streams: int = 0


@dataclass
class SourceRetention:
    """成品是否有效与能否删除源文件是两个独立条件。"""
    reason: str = ""

    def inspect(self, source: _MediaInfo, *, extracted: bool) -> None:
        missing = max(0, len(source.subtitles) - int(extracted))
        reasons = []
        if missing:
            reasons.append(f"{missing} 条未导出的字幕轨")
        if source.other_streams:
            reasons.append(f"{source.other_streams} 条附件或其他流")
        self.reason = f"原片含{'、'.join(reasons)}，已保留原片" if reasons else ""


def _probe_media(path: Path, ffprobe_bin: Optional[str]) -> Optional[_MediaInfo]:
    """一次读取时长和轨道，探测失败与确认无字幕分别返回 None 和空列表。"""
    if not ffprobe_bin:
        return None
    try:
        r = subprocess.run(
            [ffprobe_bin, "-v", "error", "-show_entries",
             "format=duration:stream=index,codec_type,codec_name:stream_tags=language",
             "-of", "json", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=cfg.translation.ffprobe_timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            return None
        data = json.loads(r.stdout)
        streams = data.get("streams") if isinstance(data, dict) else None
        if not isinstance(streams, list) or not all(isinstance(s, dict) and s.get("codec_type") for s in streams):
            return None
        duration = None
        fmt = data.get("format")
        if isinstance(fmt, dict):
            try:
                seconds = float(fmt.get("duration"))
                if math.isfinite(seconds) and seconds > 0:
                    duration = seconds
            except (TypeError, ValueError, OverflowError):
                pass
        return _MediaInfo(duration, sum(s["codec_type"] == "video" for s in streams),
                          sum(s["codec_type"] == "audio" for s in streams),
                          [s for s in streams if s["codec_type"] == "subtitle"],
                          sum(s["codec_type"] not in ("video", "audio", "subtitle") for s in streams))
    except (subprocess.TimeoutExpired, OSError, ValueError) as error:
        logger.debug("探测媒体失败 %s: %s", path, error)
        return None


def _verify_duration(video_path: Path, output: Path, ffmpeg_bin: str,
                     ffprobe: Optional[str] = None, *, source: Optional[_MediaInfo] = None,
                     retention: Optional[SourceRetention] = None) -> Tuple[bool, str]:
    """校验时长、音视频轨数量及目标字幕格式，任一项无法确认时必须保留原件。"""
    ffprobe = ffprobe or _resolve_probe(ffmpeg_bin)
    if not ffprobe:
        return False, "无法找到 ffprobe，跳过时长验证"
    source = source or _probe_media(video_path, ffprobe)
    target = _probe_media(output, ffprobe)
    if not source or not target or not source.duration or not target.duration:
        return False, "时长验证失败：无法获取有效的源文件或输出时长"
    if not source.videos or source.videos != target.videos or source.audios != target.audios:
        return False, (f"音视频轨验证失败：视频 {source.videos} → {target.videos}，"
                       f"音频 {source.audios} → {target.audios}，保留原文件")
    if output.suffix.lower() == ".mkv":
        if [s.get("codec_name") for s in target.subtitles] != ["subrip"]:
            return False, "输出缺少预期的 SRT 字幕轨，保留原文件"
    elif target.subtitles:
        return False, "转换后的 MP4 仍有字幕轨，保留原文件"
    src_dur, out_dur = source.duration, target.duration
    ratio = out_dur / src_dur
    # 最低 250ms 用于容器舍入；长视频最多容忍 1s，避免比例阈值放行数分钟截断。
    tolerance = max(0.25, min(1.0, src_dur * 0.001))
    if abs(out_dur - src_dur) > tolerance:
        return False, (
            f"输出时长 {out_dur:.1f}s，源 {src_dur:.1f}s "
            f"({ratio*100:.0f}%)，偏差超过 {tolerance:.2f}s，保留原文件"
        )
    if retention is not None:
        retention.inspect(source, extracted=output.suffix.lower() == ".mp4")
    return True, f"时长验证通过：{out_dur:.1f}s/{src_dur:.1f}s ({ratio*100:.0f}%)"


def _build_embed_cmd(ffmpeg_bin: str, video_path: Path, srt_path: Path,
                     mkv_path: Path) -> list[str]:
    """构建内嵌 ffmpeg 命令（主命令，最兼容）

    使用 -map 0:v? -map 0:a? -map 1 选择性映射视频/音频（optional）+ SRT。
    不映射源字幕流（-map 0:s?），因为 .ts 的 DVB/teletext 字幕流经常损坏。
    不映射 data/attachment 流，避免 "received no packets" 错误。

    防 .ts 时长截断措施：
    - 不加 -copyts：.ts 的原始时间戳经常全 0 或不连续，-copyts 会保留这些
      烂时间戳导致 MKV muxer 只写出几百帧就失败。让 ffmpeg 用默认行为重算时间戳。
    - -avoid_negative_ts make_zero：确保输出时间戳从 0 开始
    - 明确不加 -shortest 和 -fflags +discardcorrupt
    """
    return [ffmpeg_bin, "-y", "-abort_on", "empty_output_stream",
            "-i", str(video_path), "-f", "srt", "-i", str(srt_path),
            "-map", "0:v?", "-map", "0:a?", "-map", "1",
            "-c:v", "copy", "-c:a", "copy",
            "-c:s", "srt",
            "-avoid_negative_ts", "make_zero",
            "-metadata:s:s:0", f"language={cfg.translation.embed_subtitle_lang}",
            "-disposition:s:0", "default",
            str(mkv_path)]


def _remux_ts_to_mkv(ffmpeg_bin: str, ts_path: Path, post: Callable,
                     register_proc=None, unregister_proc=None) -> Optional[Path]:
    """对 .ts 文件做修复性重封装为临时 .mkv

    .ts 文件的 PCR/PTS 经常全 0 或不连续，直接内嵌会导致输出严重截断。
    先用 -fflags +genpts -err_detect ignore_err 重封装为 .mkv：
    - +genpts：补全缺失 PTS
    - ignore_err：遇错误包不中断，尽量多读数据
    重封装后 ffprobe 报告的时长可能不准（时间戳仍可能异常），
    但实际视频/音频包已全部复制，内嵌步骤会重算时间戳恢复真实时长。
    返回临时 .mkv 路径，调用方负责清理。
    """
    mkv_temp = _temporary_output(ts_path.parent, ".remux.tmp.mkv")

    cmd = [ffmpeg_bin, "-y",
           "-fflags", "+genpts",
           "-err_detect", "ignore_err",
           "-i", str(ts_path),
           "-map", "0:v?", "-map", "0:a?",
           "-c:v", "copy", "-c:a", "copy",
           "-avoid_negative_ts", "make_zero",
           str(mkv_temp)]

    try:
        post({"type": "log", "message": "修复性重封装 .ts → .mkv（解决时间戳问题）...", "level": "INFO"})
        result = _run_ffmpeg(cmd, post, cfg.translation.embed_timeout, register_proc, unregister_proc)
        if result is not None:
            proc, _, stderr = result
            if proc.returncode == 0 and mkv_temp.stat().st_size > _MKV_MIN_SIZE:
                # 中间时长不决定成败，最终 MKV 直接与原始 TS 对照，避免重复探测。
                post({"type": "log", "message": "重封装完成，准备内嵌字幕", "level": "INFO"})
                return mkv_temp
            _log_ffmpeg_error(post, " ".join(cmd), proc, stderr)
    except Exception:
        _cleanup_file(mkv_temp)
        raise
    _cleanup_file(mkv_temp)
    return None


def _run_ffmpeg(cmd: list[str], post: Callable, timeout: int,
                register_proc=None, unregister_proc=None,
                timeout_msg: str = None):
    """执行 ffmpeg，返回 (proc, stdout, stderr) 或 None（超时/异常）

    timeout_msg: 自定义超时提示文案（默认「内嵌字幕超时...」，供转换等
    非内嵌场景传更贴切的描述）。
    """
    if timeout_msg is None:
        timeout_msg = "内嵌字幕超时（ffmpeg 超过 {}s，不影响字幕文件）".format(timeout)
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace",
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, ValueError) as e:
        post({"type": "log", "message": f"启动 ffmpeg 失败: {e}", "level": "ERROR"})
        return None
    if register_proc:
        register_proc(proc)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return proc, stdout, stderr
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        post({"type": "log", "message": timeout_msg, "level": "WARNING"})
        return None
    finally:
        if unregister_proc:
            unregister_proc(proc)


def _publish_mkv(candidate: Path, target: Path) -> Path:
    """Windows rename 不会覆盖同名文件。目标在处理期间出现时，按原命名规则避让。"""
    preferred = target
    number = 0
    while True:
        try:
            publish_new_file(candidate, target)
            return target
        except FileExistsError:
            suffix = f"_{number}" if number else ""
            target = preferred.with_name(f"{preferred.stem}_subbed{suffix}.mkv")
            number += 1


def embed_subtitles_to_video(video_path: Path, srt_path: Path, ffmpeg_bin: str, post: Callable,
                             register_proc=None, unregister_proc=None, stop_check=None, *,
                             keep_unverified: bool = True,
                             retention: Optional[SourceRetention] = None) -> Tuple[Optional[Path], bool]:
    """只把验证通过的成品发布为正式 MKV。手动任务可另留未通过的候选供排查。"""
    if not video_path.is_file() or not srt_path.is_file() or (stop_check and stop_check()):
        return None, False

    sanitized = remux_temp = None
    try:
        srt_for_mux = _sanitize_srt_for_mux(srt_path)
        if srt_for_mux != srt_path:
            sanitized = srt_for_mux
        if stop_check and stop_check():
            return None, False
        if video_path.suffix.lower() == ".ts":
            remux_temp = _remux_ts_to_mkv(ffmpeg_bin, video_path, post, register_proc, unregister_proc)
            if not remux_temp:
                post({"type": "log", "message": "重封装失败，尝试直接内嵌原始 .ts", "level": "WARNING"})

        target = video_path.with_suffix(".mkv")
        with tempfile.TemporaryDirectory(prefix=".subtitle_embed_", dir=target.parent) as directory:
            candidate = Path(directory) / "output.mkv"
            for retry in (False, True):
                if stop_check and stop_check():
                    return None, False
                cmd = _build_embed_cmd(ffmpeg_bin, remux_temp or video_path, srt_for_mux, candidate)
                if retry:
                    cmd[1:1] = ["-fflags", "+genpts"]
                    post({"type": "log", "message": "尝试降级命令重试（+genpts）...", "level": "INFO"})
                else:
                    post({"type": "log", "message": f"内嵌字幕到 {target.name}...", "level": "INFO"})
                result = _run_ffmpeg(cmd, post, cfg.translation.embed_timeout, register_proc, unregister_proc)
                stamp = _candidate_stamp(candidate, _MKV_MIN_SIZE)
                if stop_check and stop_check():
                    return None, False
                process_ok = result is not None and result[0].returncode == 0
                if result is not None and not process_ok:
                    _log_ffmpeg_error(post, " ".join(cmd), result[0], result[2])
                if stamp is None:
                    if result is not None and not process_ok and not retry:
                        _cleanup_file(candidate)
                        continue
                    return None, False

                if process_ok:
                    trusted, detail = _verify_duration(video_path, candidate, ffmpeg_bin, retention=retention)
                else:
                    trusted, detail = False, "ffmpeg 未正常完成，保留原文件"
                post({"type": "log", "message": detail, "level": "INFO" if trusted else "WARNING"})
                if not trusted:
                    if not keep_unverified:
                        return None, False
                    target = target.with_name(f"{target.stem}_unverified.mkv")
                if stop_check and stop_check():
                    return None, False
                require_unchanged({candidate: stamp})
                output = _publish_mkv(candidate, target)
                label = "内嵌字幕完成" if trusted else "未验证的 MKV 仅供检查"
                post({"type": "log", "message": f"{label}：{output.name}", "level": "INFO" if trusted else "WARNING"})
                return output, trusted
    except Exception as error:
        logger.error("内嵌字幕出错: %s", error)
        post({"type": "log", "message": f"内嵌字幕出错（不影响字幕文件）: {error}", "level": "WARNING"})
    finally:
        _cleanup_file(sanitized)
        _cleanup_file(remux_temp)
    return None, False


def _cleanup_file(path) -> None:
    """清理临时文件（自动跳过 None 和不存在的情况）"""
    if path is not None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _log_ffmpeg_error(post: Callable, cmd_str: str, proc, stderr: str) -> None:
    """记录 ffmpeg 错误诊断信息"""
    stderr_clean = stderr.strip() if stderr else ""
    err_head = stderr_clean[:300] if stderr_clean else "无错误输出"
    err_tail = stderr_clean[-200:] if len(stderr_clean) > 300 else ""
    msg = f"ffmpeg 返回 {proc.returncode} | 命令: {cmd_str[:500]}"
    post({"type": "log", "message": msg, "level": "WARNING"})
    post({"type": "log", "message": f"stderr 开头: {err_head}", "level": "WARNING"})
    if err_tail:
        post({"type": "log", "message": f"stderr 末尾: {err_tail}", "level": "WARNING"})


# ── 从 MKV 提取内嵌字幕 ──

# 可无损转换为 SRT 的文本字幕编码（ffmpeg `-c:s srt` 可转换）；
# 图像字幕（PGS/DVD/VobSub 等）无法转为文本 SRT。
_TEXT_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text", "eia_608", "eia_708"}


def _probe_first_sub_stream(ffprobe_bin: Optional[str], video_path: Path) -> Optional[dict]:
    info = _probe_media(video_path, ffprobe_bin)
    if not info or not info.subtitles:
        return None
    first = info.subtitles[0]
    tags = first.get("tags")
    return {"index": first.get("index", 0), "codec_name": first.get("codec_name", ""),
            "language": tags.get("language", "") if isinstance(tags, dict) else ""}


def valid_retry_video(source: Path, output: Path, ffmpeg: str, ffprobe: str) -> bool:
    return (output.stat().st_size > _MKV_MIN_SIZE
            and _verify_duration(source, output, ffmpeg, ffprobe)[0])


def extract_embedded_subtitle(video_path: Path, ffmpeg_bin: str, post: Callable,
                              register_proc=None, unregister_proc=None, stop_check=None) -> Tuple[Optional[Path], str]:
    """从视频文件（通常是 MKV）提取第一个字幕流为独立 SRT 文件。

    返回 (srt_path, 状态描述)：
    - srt_path: 提取成功的 SRT 路径；None 表示失败（无字幕流/图像字幕/ffmpeg 失败）
    - 状态描述: 供日志展示的人类可读信息

    仅提取第一个（默认）字幕流；图像字幕（PGS/VobSub 等）无法转为文本 SRT，
    会以失败返回并说明原因。
    """
    if not video_path.is_file():
        return None, "视频文件不存在"
    if stop_check and stop_check():
        return None, "已停止提取"

    ffprobe = _resolve_probe(ffmpeg_bin)
    stream_info = _probe_first_sub_stream(ffprobe, video_path)
    if stop_check and stop_check():
        return None, "已停止提取"
    if stream_info is None:
        # 探测失败或没有 ffprobe：仍尝试直接提取，让 ffmpeg 给出最终判断
        post({"type": "log",
              "message": "未探测到字幕流信息（或缺少 ffprobe），尝试直接提取...",
              "level": "INFO"})
    else:
        codec = stream_info.get("codec_name", "")
        if codec and codec not in _TEXT_SUB_CODECS:
            return None, (
                f"第一个字幕流为图像字幕（{codec}），无法提取为文本 SRT"
            )

    # 输出文件名：优先同名 .srt，已存在则依次加 _extracted/_extracted2... 避免覆盖
    out_srt = video_path.with_suffix(".srt")
    if out_srt.exists():
        stem = video_path.stem
        n = 1
        while (video_path.parent / f"{stem}_extracted{n}.srt").exists():
            n += 1
        out_srt = video_path.parent / f"{stem}_extracted{n}.srt"

    lang = (stream_info or {}).get("language", "")
    lang_desc = f"（语言: {lang}）" if lang else ""
    post({"type": "log", "message": f"提取字幕流到 {out_srt.name} {lang_desc}...", "level": "INFO"})

    # 隔离未完成的提取，避免被后续任务当作同名外挂字幕。
    with tempfile.TemporaryDirectory(prefix=".subtitle_extract_", dir=out_srt.parent) as directory:
        candidate = Path(directory) / out_srt.name
        cmd = [ffmpeg_bin, "-y", "-i", str(video_path),
               "-map", "0:s:0", "-c:s", "srt", str(candidate)]
        result = _run_ffmpeg(cmd, post, cfg.translation.embed_timeout,
                             register_proc, unregister_proc,
                             timeout_msg=f"提取字幕超时（ffmpeg 超过 {cfg.translation.embed_timeout}s）")
        if result is None:
            return None, "提取超时，已保留原视频"
        proc, _, stderr = result
        if proc.returncode != 0:
            _log_ffmpeg_error(post, " ".join(cmd), proc, stderr)
            return None, "提取失败，请查看日志"
        try:
            stamp = file_stamp(candidate)
            if not any(block.text.strip() for block in parse_srt(candidate)):
                return None, "提取失败，未生成有效字幕"
            if stop_check and stop_check():
                return None, "已停止提取"
            require_unchanged({candidate: stamp})
            publish_new_file(candidate, out_srt)
        except (OSError, ValueError, RuntimeError) as error:
            return None, f"提取失败：{error}"
    return out_srt, f"提取完成: {out_srt.name}"


# ── MKV → MP4 转换（不带字幕）──

_MP4_MIN_SIZE = 1024  # 有效 MP4 最小字节数


def _build_mp4_cmd(ffmpeg_bin: str, video_path: Path, mp4_path: Path,
                   video_codec: str = "copy", audio_codec: str = "copy") -> list[str]:
    """构建 MKV → MP4 转换命令：只带视频/音频流，不带字幕。

    MP4 容器对部分编码不兼容（如 DTS 音频、部分 PCM），故 audio_codec
    可降级为 aac；video_codec 可降级为 libx264（最兼容）。
    -map 0:v? -map 0:a?：仅映射视频/音频（可选），排除字幕/附件流
    -sn：显式排除字幕流
    -movflags +faststart：MP4 元数据前置，便于边下边播
    """
    return [ffmpeg_bin, "-y",
            "-i", str(video_path),
            "-map", "0:v?", "-map", "0:a?",
            "-c:v", video_codec, "-c:a", audio_codec,
            "-sn",
            "-movflags", "+faststart",
            str(mp4_path)]


def _next_mp4_path(video_path: Path) -> Path:
    """生成不冲突的 MP4 输出路径：优先同名 .mp4，已存在则 _convertedN.mp4"""
    out = video_path.with_suffix(".mp4")
    if not out.exists():
        return out
    stem = video_path.stem
    n = 1
    while (video_path.parent / f"{stem}_converted{n}.mp4").exists():
        n += 1
    return video_path.parent / f"{stem}_converted{n}.mp4"


def _strip_mp4_subs(video_path: Path, ffmpeg_bin: str, post: Callable,
                    register_proc=None, unregister_proc=None, stop_check=None, *,
                    required: dict[Path, FileStamp], retention: SourceRetention) -> Tuple[Optional[Path], bool]:
    """源已是 MP4：若带内嵌字幕（mov_text 等），重封装为无字幕 MP4 并原子替换原文件。

    返回 (video_path, True)：替换成功且时长验证通过（原文件已为无字幕版本）；
    返回 (None, False)：失败/验证不通过/替换失败（原文件保留不动）。
    无内嵌字幕时直接返回 (video_path, True) 跳过，不产生任何写入。
    """
    ffprobe = _resolve_probe(ffmpeg_bin)
    source = _probe_media(video_path, ffprobe)
    if stop_check and stop_check():
        return None, False
    if not source or not source.videos:
        post({"type": "log", "message": "无法确认 MP4 的音视频及字幕轨，已保留原文件", "level": "WARNING"})
        return None, False
    if not source.subtitles:
        post({"type": "log", "message": "源文件已是 MP4 且无内嵌字幕，跳过转换", "level": "INFO"})
        return video_path, True

    # MP4 源无需 libx264 全重编码：视频/音频必然兼容 MP4 容器，流复制即可
    attempts = [
        ("copy", "copy", "流复制", cfg.translation.embed_timeout),
        ("copy", "aac", "音频重编码 (aac)", cfg.translation.embed_timeout),
    ]
    for vcodec, acodec, desc, timeout in attempts:
        if stop_check and stop_check():
            return None, False
        temp = _temporary_output(video_path.parent, ".nostsub.tmp.mp4")
        try:
            cmd = _build_mp4_cmd(ffmpeg_bin, video_path, temp, vcodec, acodec)
            post({"type": "log", "message": f"去除内嵌字幕（{desc}）...", "level": "INFO"})
            result = _run_ffmpeg(cmd, post, timeout, register_proc, unregister_proc,
                                 timeout_msg=f"去字幕转换超时（ffmpeg 超过 {timeout}s）")
            if result is None:
                continue

            proc, _, stderr = result
            stamp = _candidate_stamp(temp, _MP4_MIN_SIZE)
            if stop_check and stop_check():
                return None, False
            if proc.returncode != 0 or stamp is None:
                _log_ffmpeg_error(post, " ".join(cmd), proc, stderr)
                continue

            ok, detail = _verify_duration(video_path, temp, ffmpeg_bin, ffprobe, source=source)
            post({"type": "log", "message": f"{desc}输出 {temp.name} | {detail}",
                  "level": "WARNING" if not ok else "INFO"})
            if not ok:
                post({"type": "log", "message": "时长验证未通过，尝试更高兼容性转换...", "level": "WARNING"})
                continue
            if stop_check and stop_check():
                return None, False
            require_unchanged({**required, temp: stamp})
            retention.inspect(source, extracted=True)
            if retention.reason:
                output = _next_mp4_path(video_path)
                publish_new_file(temp, output)
                return output, True
            os.replace(temp, video_path)
        except (OSError, RuntimeError) as error:
            post({"type": "log", "message": f"去字幕转换失败: {error}（保留原文件）", "level": "WARNING"})
            return None, False
        finally:
            _cleanup_file(temp)
        post({"type": "log",
              "message": f"✅ 已移除内嵌字幕并替换原文件: {video_path.name}", "level": "INFO"})
        return video_path, True
    return None, False


def convert_to_mp4(video_path: Path, ffmpeg_bin: str, post: Callable,
                   register_proc=None, unregister_proc=None, stop_check=None, *,
                   required: Optional[dict[Path, FileStamp]] = None,
                   retention: Optional[SourceRetention] = None) -> Tuple[Optional[Path], bool]:
    """将视频（通常是 MKV）转换为 MP4，仅保留视频/音频流（不带字幕）。

    返回 (mp4_path, is_trustworthy)：
    - mp4_path: MP4 路径；None 表示完全失败
    - is_trustworthy: True 表示成品验证通过，清理原片还须检查 retention.reason；
                      False 表示异常（时长不符或无法验证），严禁删除原文件

    源文件本身就是 .mp4 时走 _strip_mp4_subs：无内嵌字幕则跳过，直接返回
    (video_path, True)；带未导出轨道时另存，否则去字幕重封装并替换原文件，返回
    (video_path, True)。调用方在删除前必须确认 mp4 与源不是同一文件
    （防止误删用户原文件）。

    流程：
    1. 主命令：流复制（-c:v copy -c:a copy）+ faststart
    2. 若失败：降级音频重编码（-c:a aac，兼容 MP4 容器不支持的音频编码）
    3. 若仍失败：视频/音频全重编码（libx264 + aac，最兼容但慢）
    每级成功后都做时长验证；验证失败则继续下一级尝试（重编码可能修复
    容器兼容问题），全部尝试完仍无有效输出才算失败。
    """
    if not video_path.is_file() or (stop_check and stop_check()):
        return None, False
    if video_path.suffix.lower() == ".mp4":
        # 提取后原地去字幕前，确认提取的外挂和原视频仍然是同一份文件。
        required = {video_path: file_stamp(video_path), **(required or {})}
        return _strip_mp4_subs(video_path, ffmpeg_bin, post,
                               register_proc, unregister_proc, stop_check, required=required,
                               retention=retention or SourceRetention())

    mp4_path = _next_mp4_path(video_path)

    attempts = [
        ("copy", "copy", "流复制", cfg.translation.embed_timeout),
        ("copy", "aac", "音频重编码 (aac)", cfg.translation.embed_timeout),
        ("libx264", "aac", "全重编码 (libx264+aac)", cfg.translation.embed_timeout * 3),
    ]

    try:
        with tempfile.TemporaryDirectory(prefix=".subtitle_mp4_", dir=mp4_path.parent) as work_dir:
            best_path = best_stamp = None
            trustworthy = False
            for attempt, (vcodec, acodec, desc, timeout) in enumerate(attempts, 1):
                if stop_check and stop_check():
                    return None, False
                candidate = Path(work_dir) / f"attempt_{attempt}.mp4"
                cmd = _build_mp4_cmd(ffmpeg_bin, video_path, candidate, vcodec, acodec)
                post({"type": "log", "message": f"转换 {video_path.name} → {mp4_path.name}（{desc}）...",
                      "level": "INFO"})

                result = _run_ffmpeg(cmd, post, timeout,
                                     register_proc, unregister_proc,
                                     timeout_msg=f"转换超时（ffmpeg 超过 {timeout}s）")
                if result is None:
                    _cleanup_file(candidate)
                    continue

                proc, _, stderr = result
                stamp = _candidate_stamp(candidate, _MP4_MIN_SIZE)
                if stop_check and stop_check():
                    return None, False
                if proc.returncode != 0 or stamp is None:
                    _log_ffmpeg_error(post, " ".join(cmd), proc, stderr)
                    _cleanup_file(candidate)
                    continue

                trustworthy, detail = _verify_duration(video_path, candidate, ffmpeg_bin, retention=retention)
                post({"type": "log", "message": f"第 {attempt} 次尝试输出 {mp4_path.name} | {detail}",
                      "level": "INFO" if trustworthy else "WARNING"})
                _cleanup_file(best_path)
                best_path, best_stamp = candidate, stamp
                if trustworthy:
                    break
                if attempt < len(attempts):
                    post({"type": "log", "message": "时长验证未通过，继续尝试更高兼容性转换...",
                          "level": "WARNING"})

            if best_path is None or (stop_check and stop_check()):
                return None, False
            require_unchanged({best_path: best_stamp})
            publish_new_file(best_path, mp4_path)
    except (OSError, RuntimeError) as exc:
        post({"type": "log", "message": f"保存转换结果失败: {exc}（保留原文件）", "level": "WARNING"})
        return None, False

    if not trustworthy:
        post({"type": "log",
              "message": "所有级别均未通过时长验证，保留原文件（禁止删除）", "level": "WARNING"})
    return mp4_path, trustworthy
