#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本机应用间媒体导入协议。"""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import List, Optional, Tuple


# 仅监听 127.0.0.1；下载器以同一端口发送一行 JSON 请求。
HANDOFF_PORT = 49732
MAX_HANDOFF_MESSAGE_BYTES = 64 * 1024
MAX_HANDOFF_PATHS = 200


def queue_video_history(work_dir: Path, source: Path, video: Path) -> None:
    """向同级下载器投递已完成的视频，不要求下载器正在运行。"""
    downloader = work_dir.resolve().parent / "missav-downloader"
    if not (downloader / "missav_app" / "download_history.py").is_file():
        return
    directory = Path(os.environ.get("MISSAV_TEST_HOME") or downloader / "logs")
    directory.mkdir(parents=True, exist_ok=True)
    row = (str(source.absolute()), str(video.absolute()), time.time())
    with closing(sqlite3.connect(directory / "download-history.sqlite3")) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS subtitle_imports (
                source_path TEXT PRIMARY KEY COLLATE NOCASE, output_path TEXT NOT NULL, completed_at REAL NOT NULL
            )
        """)
        db.execute("""
            INSERT INTO subtitle_imports (source_path, output_path, completed_at) VALUES (?, ?, ?)
            ON CONFLICT(source_path) DO UPDATE SET
                output_path = excluded.output_path, completed_at = excluded.completed_at
            WHERE excluded.completed_at >= subtitle_imports.completed_at
        """, row)


def decode_handoff_request(raw: bytes) -> Tuple[Optional[List[str]], Optional[str]]:
    """解析下载器发来的单行 JSON，返回 ``(paths, error)``。"""
    if not raw or len(raw) > MAX_HANDOFF_MESSAGE_BYTES:
        return None, "请求为空或过大"
    try:
        request = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, "请求格式无效"
    if not isinstance(request, dict) or request.get("action") != "add_media":
        return None, "不支持的请求"
    paths = request.get("paths")
    if not isinstance(paths, list) or not paths or len(paths) > MAX_HANDOFF_PATHS:
        return None, "文件列表无效"

    cleaned = []
    for path in paths:
        if not isinstance(path, str) or not path.strip() or len(path) > 4096:
            return None, "文件路径无效"
        cleaned.append(path.strip())
    return cleaned, None
