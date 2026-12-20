"""转写与翻译共用的追加式断点日志，完整快照仍使用原来的 SRT 或 JSON。"""
import hashlib
import json
import logging
import os
import zlib
from pathlib import Path
from typing import Iterator

from .srt_utils import SubtitleBlock, atomic_write_text

logger = logging.getLogger(__name__)
_PREFIX = b"subtitle-checkpoint-v1 "


class CheckpointJournal:
    """每轮先原子发布完整快照，再为它建立一条新的增量记录链。"""

    def __init__(self, snapshot: Path):
        self.snapshot = snapshot
        self.path = snapshot.with_suffix(snapshot.suffix + ".delta")
        self._baseline = b""
        self._size = 0
        self._checksum = 0

    def _header(self) -> bytes:
        # 只在建立和恢复时读取一次基线。手工编辑或更换快照后不能套用旧日志。
        digest = hashlib.sha256(self.snapshot.read_bytes()).hexdigest()
        return _PREFIX + f"{self.snapshot.stat().st_mtime_ns} {digest}".encode("ascii")

    def _owned(self) -> bool:
        if self.path.is_symlink():
            return False
        with self.path.open("rb") as stream:
            return stream.read(len(_PREFIX)) == _PREFIX

    def start(self) -> None:
        if (self.path.is_symlink() or self.path.exists()) and not self._owned():
            raise FileExistsError(f"同名文件不是本工具的增量断点：{self.path.name}")
        header = self._header()
        atomic_write_text(self.path, header.decode("ascii") + "\n")
        self._baseline = header
        self._size = self.path.stat().st_size
        self._checksum = zlib.crc32(header)

    def append(self, payload: dict) -> None:
        """只有完整写入成功后才移动游标。失败后由调用方重建完整快照。"""
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
        checksum = zlib.crc32(data, self._checksum)
        record = f"{checksum:08x} ".encode("ascii") + data + b"\n"
        if not self.snapshot.is_file():
            raise FileNotFoundError(f"断点主文件已丢失：{self.snapshot.name}")
        if not self._size or self.path.is_symlink():
            raise OSError("增量断点未初始化或已被替换")
        with self.path.open("r+b") as stream:
            if (stream.readline(256).rstrip(b"\r\n") != self._baseline
                    or stream.seek(0, os.SEEK_END) != self._size):
                raise OSError("增量断点已变化")
            stream.write(record)
            stream.flush()
            os.fsync(stream.fileno())
        self._size += len(record)
        self._checksum = checksum

    def records(self) -> Iterator[dict]:
        """只回放连续有效的前缀，缺行、截断或损坏时保留最后一次完整进度。"""
        if self.path.is_symlink():
            return
        try:
            with self.path.open("rb") as stream:
                header = self._header()
                if stream.readline(256).rstrip(b"\r\n") != header:
                    logger.warning("增量断点与当前快照不匹配，已忽略：%s", self.path.name)
                    return
                checksum = zlib.crc32(header)
                for line in stream:
                    tag, _, data = line[:-1].partition(b" ")
                    checksum = zlib.crc32(data, checksum)
                    if not line.endswith(b"\n") or tag != f"{checksum:08x}".encode("ascii"):
                        raise ValueError("记录不完整")
                    payload = json.loads(data)
                    if not isinstance(payload, dict):
                        raise ValueError("记录格式无效")
                    yield payload
        except FileNotFoundError:
            return
        except (OSError, ValueError, RecursionError) as error:
            logger.warning("恢复到最后一条完整增量断点：%s (%s)", self.path.name, type(error).__name__)

    def clear(self) -> None:
        """快照已合并或输出已发布后，清理本工具的日志。"""
        try:
            if self._owned():
                self.path.unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            logger.warning("清理增量断点失败：%s", error)


def _apply_checkpoint_delta(blocks: list[SubtitleBlock], payload: dict) -> bool:
    """整批校验通过后才修改尾段并追加，时间统一为 SRT 毫秒。"""
    if not isinstance(payload, dict):
        return False
    count = payload.get("count")
    tail_ms = payload.get("tail_ms")
    rows = payload.get("segments")
    if (type(count) is not int or count != len(blocks) or not blocks
            or type(tail_ms) is not int or not 0 <= tail_ms < 2**53
            or tail_ms < round(blocks[-1].end * 1000)
            or not isinstance(rows, list) or not rows):
        return False
    pending = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            return False
        start, end, text = row
        if (type(start) is not int or type(end) is not int
                or not 0 <= start < end < 2**53
                or not isinstance(text, str) or not text.strip()):
            return False
        pending.append(SubtitleBlock(count + len(pending) + 1, start / 1000,
                                     end / 1000, text.strip()))
    blocks[-1].end = tail_ms / 1000
    blocks.extend(pending)
    return True


def replay_transcript(path: Path, blocks: list[SubtitleBlock]) -> bool:
    """让续转、打开字幕和手动嵌入使用同一份已落盘的转写内容。"""
    if not blocks or not path.name.lower().endswith(".partial.srt"):
        return False
    base_count = len(blocks)
    for payload in CheckpointJournal(path).records():
        if not _apply_checkpoint_delta(blocks, payload):
            logger.warning("转写断点增量无效，保留此前已恢复的字幕：%s", path.name)
            break
    return len(blocks) > base_count
