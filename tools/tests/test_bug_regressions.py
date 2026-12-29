#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P0/P1 regressions, with isolated files and mocked model/ffmpeg calls."""
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from subtitle_app import desktop_backend, power, translation
from subtitle_app.config import Config
from subtitle_app.srt_utils import SubtitleBlock, load_json, save_json, sanitize_blocks, sentence_cache_key
from subtitle_app.translator import translate_only


def setUpModule():
    directory = tempfile.TemporaryDirectory(prefix="subtitle_test_backup_")
    unittest.addModuleCleanup(directory.cleanup)
    backup_patch = patch("subtitle_app.translator._BACKUP_DIR", Path(directory.name))
    backup_patch.start()
    unittest.addModuleCleanup(backup_patch.stop)


class TestDesktopRegressions(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        root_patch = patch.object(desktop_backend, "ROOT", self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        self.events = []
        self.backend = desktop_backend.DesktopBackend(lambda message: self.events.append(message["event"]))

    def test_energy_excludes_pauses_and_missing_samples_and_splits_sources(self):
        with patch.object(power, "time") as clock:
            clock.monotonic.side_effect = [0, 1, 4, 5, 100, 102, 104, 106, 108, 110, 140]
            energy = power.EnergyUsage()
            energy.sample({"source": "CPU + GPU", "watts": 40})
            energy.sample({"source": "CPU + GPU", "watts": 80})
            energy.pause()
            energy.sample({"source": "GPU", "watts": 300})
            energy.resume()
            energy.sample({"source": "电池放电", "watts": 50})
            energy.sample({"source": "CPU", "watts": 10})
            energy.sample({"source": "", "watts": None})
            energy.sample({"source": "CPU", "watts": 20})
            energy.sample({"source": "CPU", "watts": 20})
            result = energy.finish()
        self.assertAlmostEqual(result["by_source"]["CPU + GPU"], (40 + 3 * 60 + 80) / 3600)
        self.assertAlmostEqual(result["by_source"]["电池放电"], 200 / 3600)
        self.assertAlmostEqual(result["by_source"]["CPU"], 60 / 3600)
        self.assertAlmostEqual(result["wh"], 560 / 3600)
        self.assertTrue(result["partial"])
        self.assertIsNone(power.EnergyUsage().finish()["wh"])

    def test_power_uses_one_meter_or_available_components_without_double_counting(self):
        monitor = power.HardwareMonitor.__new__(power.HardwareMonitor)
        monitor.query, monitor.meter, monitor.package = 1, 2, 3
        monitor.pdh = Mock()
        monitor.pdh.PdhCollectQueryData.return_value = 0
        with patch.object(power, "_battery_watts", side_effect=[90, None, None, None, None]), \
                patch.object(power, "_gpus", return_value=[{"watts": 45}, {"watts": 15}]) as gpus, \
                patch.object(monitor, "_watts", side_effect=[95, 20, 95, 20, None, 20, None, None, None, None]):
            for expected in [("电池放电", 90), ("系统电表", 95), ("CPU + GPU", 80), ("GPU", 60)]:
                reading = monitor.sample()
                self.assertEqual((reading["source"], reading["watts"]), expected)
            gpus.return_value = []
            self.assertIsNone(monitor.sample()["watts"])

    def test_energy_survives_results_save_and_resets_on_next_launch(self):
        backend = self.backend
        video = self.root / "clip.mkv"
        video.touch()

        def extract(*args):
            backend.energy.sample({"source": "CPU + GPU", "watts": 72})
            return None, "mock failure"

        with patch.object(power, "time") as clock, \
                patch("subtitle_app.muxer.extract_embedded_subtitle", side_effect=extract):
            clock.monotonic.side_effect = [0, 2, 5, 10, 11, 12]
            for seconds in (5, 2):
                backend.launch("extract", backend.process_media, "extract", [(video, None)], "mock", False)
                backend.task.join(3)
                self.assertFalse(backend.task.is_alive())
                result = load_json(backend.results_path)["energy"]
                self.assertAlmostEqual(result["wh"], 72 * seconds / 3600)
                self.assertFalse(result["partial"])
                event = [e for e in self.events if e["type"] == "results"][-1]
                self.assertEqual(result, event["summary"]["energy"])
                self.assertIsNone(backend.energy)

    def test_language_correction_restarts_only_confirmed_media_and_preserves_old_files(self):
        backend = self.backend
        backend.settings["language"] = "auto"
        video, audio, unchecked, ignored, added = [
            self.root / name for name in ("clip.mp4", "talk.wav", "other.mp4", "skip.mp4", "new.wav")]
        for item in (video, audio, unchecked, ignored, added):
            item.touch()
        backend.jobs = [video, audio, unchecked, ignored]
        backend.ignored.add(ignored)
        old = ["clip.ja.srt", "clip.partial.srt", "clip.partial.srt.delta",
               "clip.ja.translate_state.json", "clip.ja.translate_state.json.delta", "clip.ja.partial.srt"]
        untouched = ["clip.srt", "clip.ko.srt", "clip.ko.translate_state.json", "clip.part2.ja.srt",
                     "skip.partial.srt", "other.ja.srt", "new.partial.srt"]
        for name in old + untouched:
            (self.root / name).write_bytes(name.encode())

        def transcribe(item, folder, opts):
            self.assertEqual(opts["language"], "ja")
            self.assertFalse(opts["translate_enabled"])
            if item == video:
                self.assertFalse(any((folder / name).exists() for name in old))
                backend.add([str(added)])
            else:
                self.assertEqual(video.with_suffix(".ja.srt").read_bytes(), b"fresh")
            source = item.with_suffix(".ja.srt")
            source.write_bytes(b"fresh")
            return source, "ja"

        def finish(result, opts, post):
            post({"type": "file_completed", "path": str(result["item"])})

        with patch("subtitle_app.pipeline.find_tool", return_value="ffmpeg"), \
                patch.object(backend.worker, "_prepare_transcribe_phase"), \
                patch.object(backend.worker.transcriber, "transcribe_video", side_effect=transcribe) as run, \
                patch.object(backend.worker, "_translate_stage", side_effect=finish):
            backend.start_processing(translate=False, unchecked=[str(unchecked)], correction={
                "paths": list(map(str, backend.jobs)), "language": "ja"})
            backend.task.join(5)
        self.assertFalse(backend.task.is_alive())
        self.assertEqual([call.args[0] for call in run.call_args_list], [video, audio])
        self.assertEqual(backend.jobs, [unchecked, ignored, added])
        self.assertEqual(backend.settings["language"], "auto")
        self.assertEqual(video.with_suffix(".ja.srt").read_bytes(), b"fresh")
        backup, = self.root.glob("语言纠正备份-*")
        for name in old:
            self.assertEqual((backup / name).read_bytes(), name.encode())
        for name in untouched:
            self.assertEqual((self.root / name).read_bytes(), name.encode())

    def test_language_correction_requires_idle_explicit_language_and_successful_backup(self):
        backend = self.backend
        audio = self.root / "audio.wav"
        audio.touch()
        backend.jobs = [audio]
        source = audio.with_suffix(".ja.srt")
        source.write_bytes(b"edited")
        request = {"paths": [str(audio)], "language": "auto"}
        with self.assertRaises(ValueError):
            backend.start_processing(correction=request)
        request["language"] = "ja"
        with self.assertRaises(ValueError):
            backend.start_processing(retry=True, correction=request)
        backend.task_kind = "pipeline"
        with self.assertRaises(RuntimeError):
            backend.start_processing(correction=request)
        backend.task_kind = None
        partial = audio.with_suffix(".partial.srt")
        partial.write_bytes(b"progress")
        rename = Path.rename

        def locked(path, target):
            if path == partial:
                raise PermissionError("locked")
            return rename(path, target)

        with patch.object(Path, "rename", locked), patch("subtitle_app.pipeline.find_tool"), \
                patch.object(backend.worker, "_prepare_transcribe_phase"), \
                patch.object(backend.worker.transcriber, "transcribe_video") as run, \
                self.assertLogs(level="ERROR"):
            backend.start_processing(correction=request)
            backend.task.join(5)
        self.assertFalse(backend.task.is_alive())
        run.assert_not_called()
        self.assertEqual(backend.jobs, [audio])
        self.assertEqual(source.read_bytes(), b"edited")
        self.assertEqual(partial.read_bytes(), b"progress")
        self.assertIn("备份失败", load_json(backend.results_path)["rows"][0]["reason"])

    def test_paused_queue_removal_prevents_dispatch(self):
        backend = self.backend
        audio = self.root / "pending.wav"
        audio.touch()
        backend.add([str(audio)])
        paused = threading.Event()
        backend.send = lambda msg: paused.set() if msg["event"].get("state") == "paused" else None
        with patch.object(backend.worker, "start") as start:
            with backend.lock:
                backend.start_processing()
                backend.set_paused(True)
            try:
                self.assertTrue(paused.wait(5))
                with backend.lock:
                    backend.change_queue("remove", [str(audio)])
            finally:
                backend.set_paused(False)
                backend.task.join(5)
            self.assertFalse(backend.task.is_alive())
            start.assert_not_called()
            self.assertEqual(backend.jobs, [])

    def test_analyze_requests_only_needed_fields_and_supports_legacy_clients(self):
        text = "1\r\n00:00:01,000 --> 00:00:02,000\r\nHello\r\n你好"
        fallback = [["1", "Hello\n你好"]]
        full = self.backend.analyze(text, fallback, True, 1.5)
        self.assertEqual(set(full), {"text", "blocks", "issues"})
        self.assertIn("00:00:02,500", full["text"])
        self.assertIn("此字幕段含未译句（保留原文）", full["issues"][0][3])
        for fields in (["issues"], ["blocks", "issues"]):
            self.assertEqual(self.backend.analyze(text, fallback, True, 1.5, fields),
                             {key: full[key] for key in fields})
        with patch.object(desktop_backend.srt, "check_subtitle_quality") as check:
            self.assertEqual(self.backend.analyze(text, offset=1.5, fields=["blocks"]),
                             {"blocks": full["blocks"]})
            with patch.object(desktop_backend.srt, "split_srt_blocks") as split:
                self.assertEqual(self.backend.analyze(text, offset=1.5, fields=["text"]),
                                 {"text": full["text"]})
                split.assert_not_called()
            check.assert_not_called()

    def test_untranslated_preview_tracks_content_across_edits_and_timestamp_changes(self):
        text = "8\n00:00:01,000 --> 00:00:03,000\nHello\n你好\n\n13\n00:00:04,000 --> 00:00:06,000\nWorld"
        event = {"type": "preview", "message": text, "fallback_rows": [1], "paired_preview": True}
        self.backend.emit(event)
        self.assertEqual(event["fallback_rows"], [1])
        keys = self.events[-1]["fallback_rows"]
        self.assertEqual(keys, [("13", "World")])
        expected = ["此字幕段含未译句（保留原文）"]
        self.assertEqual(self.backend.analyze(text, [1, -1, 200], True)["issues"][0][3], expected)
        edited = "7\n00:00:00,000 --> 00:00:01,000\nHi\n\n" + text
        issues = self.backend.analyze(edited, keys, True, offset=0.5)["issues"]
        self.assertEqual(issues, [(2, "13", "00:00:04,500 --> 00:00:06,500", expected)])
        self.assertFalse(self.backend.analyze(edited + "\n世界", keys, True)["issues"])

    def test_media_preview_prefers_exact_srt_without_scanning_and_orders_alternatives(self):
        media = self.root / "episode.mp4"
        media.touch()
        for name in ("episode.zh.srt", "episode.en.srt", "episode.backup.srt", "episode.partial.srt"):
            (self.root / name).write_text(name, encoding="utf-8")
        self.assertEqual(self.backend.preview(str(media), True)["text"], "episode.en.srt")
        (self.root / "episode.srt").write_text("exact", encoding="utf-8")
        with patch.object(Path, "iterdir", side_effect=AssertionError("不应扫描同级目录")):
            self.assertEqual(self.backend.preview(str(media), True)["text"], "exact")
        media.with_suffix("").mkdir()
        (self.root / "episode" / "episode.ja.srt").write_text("nested", encoding="utf-8")
        self.assertEqual(self.backend.preview(str(media), True)["text"], "nested")

    def test_folder_scan_skips_non_media_and_keeps_valid_inputs_on_access_error(self):
        folder = self.root / "mixed"
        folder.mkdir()
        blocked = self.root / "blocked"
        blocked.mkdir()
        (folder / "nested.mov").mkdir()
        (folder / "nested.mov" / "inner.wav").touch()
        for name in ("b.MP4", "a.WAV", "text.srt", "frame.jpg", "c.mp4.bak"):
            (folder / name).touch()
        extra = self.root / "extra.wav"
        extra.touch()
        scandir = os.scandir

        def scan(path):
            if path == blocked:
                raise PermissionError("access denied")
            return scandir(path)

        with patch.object(os, "scandir", side_effect=scan):
            result = self.backend.add(list(map(str, (folder, blocked, extra, folder))))
        self.assertEqual(result, {"added": 3, "invalid": 1, "skipped": 2})
        expected = [folder / "a.WAV", folder / "b.MP4", extra]
        self.assertEqual(self.backend.jobs, expected)
        self.assertEqual(load_json(self.backend.queue_path), list(map(str, expected)))
        self.assertEqual([Path(job["path"]) for job in self.events[-1]["jobs"]], expected)
        self.assertTrue(any(e.get("level") == "WARNING" for e in self.events))

    def test_directory_scan_reuses_file_metadata_and_refreshes_on_readd(self):
        media = self.root / "file.mp4"
        media.write_bytes(b"x" * 2048)
        with patch.object(desktop_backend.srt, "fmt_file_size", wraps=desktop_backend.srt.fmt_file_size) as size:
            self.backend.add([str(self.root)], check_done=False)
            size.assert_called_once_with(media, 2048)
        first = self.events[-1]["jobs"]
        self.backend.change_queue("remove", [str(media)])
        media.write_bytes(b"")
        result = self.backend.add([str(self.root), str(media)], check_done=False)
        self.assertEqual(result, {"added": 1, "invalid": 0, "skipped": 1})
        self.assertEqual(self.events[-1]["jobs"][0]["size"], "[0 B]")
        self.assertEqual(first[0]["size"], "[2 KB]")

    def test_partial_preview_and_mux_replay_delta_before_manual_save(self):
        from subtitle_app.checkpoints import CheckpointJournal
        from subtitle_app.srt_utils import parse_srt, parse_srt_text
        path = self.root / "clip.partial.srt"
        path.write_text("1\n00:00:00,000 --> 00:00:01,000\nFirst\n", encoding="utf-8")
        journal = CheckpointJournal(path)
        journal.start()
        journal.append({"count": 1, "tail_ms": 1500, "segments": [[2000, 3000, "Second"]]})
        preview = self.backend.preview(str(path))
        blocks = parse_srt_text(preview["text"])
        self.assertEqual([b.text for b in blocks], ["First", "Second"])
        self.assertEqual(blocks[0].end, 1.5)
        merged = desktop_backend.muxer._sanitize_srt_for_mux(path)
        self.assertNotEqual(merged, path)
        self.assertEqual(parse_srt(merged), blocks)
        self.assertEqual(len(parse_srt(path)), 1)
        with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.backend.save_preview(str(path), preview["text"])
        self.assertTrue(journal.path.exists())
        self.backend.save_preview(str(path), preview["text"].replace("First", "Edited"))
        self.assertFalse(journal.path.exists())
        self.assertEqual([b.text for b in parse_srt(path)], ["Edited", "Second"])

    def test_preview_replace_failure_keeps_original(self):
        path = self.root / "edited.srt"
        path.write_bytes(b"original")
        with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.backend.save_preview(str(path), "new")
        self.assertEqual(path.read_bytes(), b"original")
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_preview_save_protects_external_edits_and_refreshes_revision(self):
        path = self.root / "lesson.srt"
        path.write_bytes(b"one")
        first = self.backend.preview(str(path))
        saved = self.backend.save_preview(str(path), "two", first["revision"])
        self.assertNotEqual(saved["revision"], first["revision"])
        self.assertEqual(self.backend.save_preview(str(path), "stale", first["revision"]), {"conflict": True})
        self.assertEqual(path.read_bytes(), b"two")
        self.backend.save_preview(str(path), "three", saved["revision"])
        self.assertEqual(path.read_bytes(), b"three")
        latest = self.backend.preview(str(path))
        path.write_bytes(b"newer external version")
        self.assertEqual(self.backend.save_preview(str(path), "draft", latest["revision"]), {"conflict": True})
        self.assertEqual(self.backend.save_preview(str(path), "draft", None, True), {"conflict": True})
        self.assertEqual(path.read_bytes(), b"newer external version")
        copy = self.root / "lesson.edited.srt"
        response = self.backend.save_preview(str(copy), "draft", None, True)
        self.assertEqual(response["revision"], self.backend.preview(str(copy))["revision"])
        self.assertEqual(copy.read_bytes(), b"draft")
        path.unlink()
        self.assertEqual(self.backend.save_preview(str(path), "draft", latest["revision"]), {"conflict": True})
        self.assertFalse(path.exists())

    def test_partial_preview_rechecks_delta_before_publishing(self):
        path = self.root / "clip.partial.srt"
        path.write_bytes(b"1\n00:00:00,000 --> 00:00:01,000\nFirst\n")
        journal = desktop_backend.CheckpointJournal(path)
        journal.start()
        before = self.backend.preview(str(path))
        revision = desktop_backend._preview_revision

        def change_during_save(file):
            if list(self.root.glob("*.tmp")):
                journal.append({"count": 1, "tail_ms": 1000, "segments": [[2000, 3000, "Second"]]})
            return revision(file)

        with patch.object(desktop_backend, "_preview_revision", side_effect=change_during_save):
            result = self.backend.save_preview(str(path), "edited", before["revision"])
        self.assertEqual(result, {"conflict": True})
        self.assertTrue(journal.path.exists())
        self.assertIn("Second", self.backend.preview(str(path))["text"])
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_interrupted_preview_without_disk_snapshot_protects_new_file(self):
        path = self.root / "clip.partial.srt"
        self.backend.emit({"type": "preview", "message": "draft", "source_path": str(path)})
        revision = self.events[-1]["revision"]
        path.write_bytes(b"other")
        self.assertEqual(self.backend.save_preview(str(path), "draft", revision), {"conflict": True})
        self.assertEqual(path.read_bytes(), b"other")

    def test_preview_keeps_journal_created_just_after_snapshot_replacement(self):
        path = self.root / "race.partial.srt"
        path.write_bytes(b"original")
        preview = self.backend.preview(str(path))
        journal = desktop_backend.CheckpointJournal(path)
        replace = Path.replace

        def replace_then_append(candidate, target):
            published = replace(candidate, target)
            if target == path:
                journal.start()
                journal.append({"count": 1, "tail_ms": 1000, "segments": [[2000, 3000, "new"]]})
            return published

        with patch.object(Path, "replace", replace_then_append):
            saved = self.backend.save_preview(str(path), "edited", preview["revision"])
        self.assertEqual(saved["revision"], "")
        self.assertEqual(list(journal.records())[0]["segments"][0][-1], "new")
        self.assertEqual(self.backend.save_preview(str(path), "stale", saved["revision"]), {"conflict": True})
        self.assertEqual(path.read_bytes(), b"edited")

    def test_large_queue_replays_removals_then_readd_and_reorder_reset_journal(self):
        backend = self.backend
        paths = [self.root / f"{i}.wav" for i in range(150)]
        backend.jobs = paths.copy()
        backend.publish_queue()
        backend.queue_deltas = True
        with patch.object(desktop_backend.srt, "save_json", wraps=save_json) as save:
            for path in paths[:20]:
                backend.jobs.remove(path)
                backend.publish_queue(completed=path)
            save.assert_not_called()
        self.assertEqual(self.events[-1]["removed"], str(paths[19]))
        journal = backend._queue_journal.path
        with journal.open("ab") as stream:
            stream.write(b"incomplete")
        restored = desktop_backend.DesktopBackend(lambda _: None)
        self.assertEqual(restored.jobs, paths[20:])
        paths[0].touch()
        restored.add([str(paths[0])])
        self.assertFalse(journal.exists())
        order = list(reversed(restored.jobs))
        restored.change_queue("reorder", list(map(str, order)))
        self.assertEqual(desktop_backend.DesktopBackend(lambda _: None).jobs, order)
        with patch.object(restored._queue_journal, "append", side_effect=OSError("full")):
            restored.publish_queue(completed=restored.jobs.pop(0))
        self.assertEqual(desktop_backend.DesktopBackend(lambda _: None).jobs, order[1:])

    def test_append_events_keep_prior_rows_and_invalidate_replaced_history(self):
        backend = self.backend
        backend.queue_appends = True
        first, second, third = [self.root / name for name in ("a.mp4", "b.wav", "c.mkv")]
        for path in (first, second, third):
            path.touch()
        save_json(backend.history_path, {"done": [str(second)]})
        with patch.object(backend, "history", wraps=backend.history) as read:
            self.assertEqual(backend.add([str(first), str(second)])["added"], 1)
            self.assertEqual(backend.add([str(first), str(second)])["skipped"], 2)
            self.assertEqual(read.call_count, 1)
            self.assertEqual(len(self.events), 1)
            self.assertEqual([row["path"] for row in self.events[0]["added"]], [str(first)])
            save_json(backend.history_path, {"done": [str(third)]})
            self.assertEqual(backend.add([str(second), str(third)])["added"], 1)
            self.assertEqual(read.call_count, 2)
        self.assertEqual([row["path"] for row in self.events[-1]["added"]], [str(second)])
        self.assertEqual(load_json(backend.queue_path), [str(first), str(second)])
        self.assertEqual([job["path"] for job in backend.queue()], [str(first), str(second)])

    def test_audio_never_embeds_and_translation_retry_checks_mode(self):
        audio = self.root / "lesson.mp3"
        video = audio.with_suffix(".mp4")
        audio.touch()
        video.write_bytes(b"original")
        source = audio.with_suffix(".srt")
        source.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
        backend = self.backend
        backend.settings.update(language="en", target_lang="zh", pause_before_embed=False)
        save_json(backend.history_path, {"done": None, "ignored": [None], "outputs": []})
        with patch("subtitle_app.pipeline.find_tool", return_value="ffmpeg"), \
                patch("subtitle_app.translator.embed_subtitles_to_video") as embed, \
                patch("subtitle_app.translator.ensure_running", return_value=(True, "", False)), \
                patch.object(translation.TranslationClient, "_translate_batch",
                             return_value=[{"id": 1, "zh": "你好"}]) as translate:
            for enabled in (False, True, True):
                backend.add([str(audio)], check_done=False)
                backend.start_processing(translate=enabled, retry=True)
                backend.task.join(5)
                self.assertFalse(backend.task.is_alive())
                self.assertEqual(backend.jobs, [])
                self.assertEqual(translate.call_count, int(enabled))
            embed.assert_not_called()
        self.assertEqual(video.read_bytes(), b"original")
        self.assertIn("你好", source.read_text(encoding="utf-8"))
        self.assertEqual([e for e in self.events if e["type"] == "results"][-1]
                         ["summary"]["rows"][0]["status"], "跳过")

    def test_preview_create_only_preserves_orphan_journal(self):
        path = self.root / "clip.partial.srt"
        path.touch()
        journal = desktop_backend.CheckpointJournal(path)
        journal.start()
        original = journal.path.read_bytes()
        path.unlink()
        self.assertEqual(self.backend.save_preview(str(path), "draft"), {"conflict": True})
        self.assertEqual(self.backend.save_preview(str(path), "draft", None, True), {"conflict": True})
        self.assertEqual(journal.path.read_bytes(), original)
        self.assertFalse(path.exists())

    def test_history_damage_requires_backup_for_all_writers(self):
        from subtitle_app.translator import _record_progress
        backend = self.backend
        audio = self.root / "sample.wav"
        audio.touch()
        backend.jobs = [audio]
        path = backend.history_path
        path.parent.mkdir(exist_ok=True)
        raw = b'{"ignored":["prior.wav"],"done":['
        path.write_bytes(raw)
        with patch("subtitle_app.translator._copy_unique_backup", side_effect=PermissionError):
            for update in (lambda: _record_progress(self.root, audio),
                           lambda: backend.change_queue("ignore", [str(audio)]),
                           lambda: backend.remove_history("done", [str(audio)])):
                with self.assertRaises(PermissionError):
                    update()
                self.assertEqual(path.read_bytes(), raw)
        _record_progress(self.root, audio)
        self.assertEqual((path.parent / "history.recovery.json").read_bytes(), raw)
        self.assertEqual(backend.history()["done"], [str(audio)])

    def test_retry_preserves_edited_sidecar_without_reprocessing(self):
        from subtitle_app.translator import _record_progress
        audio = self.root / "edit.wav"
        audio.touch()
        output = audio.with_suffix(".srt")
        output.write_bytes(b"original")
        _record_progress(self.root, audio, output, {"translate_enabled": False})
        edited = b"1\n00:00:00,000 --> 00:00:01,000\nUser edit\n"
        output.write_bytes(edited)
        self.assertEqual(self.backend.add([str(audio)])["added"], 1)
        self.backend.start_processing(translate=False, retry=True)
        self.backend.task.join(5)
        self.assertEqual(self.backend.jobs, [audio])
        self.assertIn("已被改动", load_json(self.backend.results_path)["rows"][0]["reason"])
        self.assertEqual(output.read_bytes(), edited)

    def test_same_path_replacement_does_not_skip_or_use_stale_sidecar(self):
        from subtitle_app.translator import _record_progress
        audio = self.root / "sample.wav"
        audio.write_bytes(b"original")
        output = audio.with_suffix(".srt")
        output.write_bytes(b"1\n00:00:00,000 --> 00:00:01,000\nOriginal\n")
        _record_progress(self.root, audio, output, {"translate_enabled": False})
        backend = self.backend
        self.assertEqual(backend.add([str(audio)])["skipped"], 1)
        audio.write_bytes(b"new media")
        self.assertEqual(backend.add([str(audio)])["added"], 1)
        with patch.object(backend.worker.transcriber, "transcribe_video") as model:
            backend.start_processing(translate=False, retry=True)
            backend.task.join(5)
            model.assert_not_called()
        self.assertEqual(backend.jobs, [audio])
        self.assertIn("已更换", load_json(backend.results_path)["rows"][0]["reason"])
        self.assertIn(b"Original", output.read_bytes())

    def test_verified_video_with_extra_tracks_keeps_sources_in_both_embed_paths(self):
        from subtitle_app import muxer
        for manual in (True, False):
            video = self.root / f"clip-{manual}.mp4"
            video.write_bytes(b"original")
            sub = video.with_suffix(".srt")
            sub.write_bytes(b"1\n00:00:00,000 --> 00:00:01,000\nHello\n")
            def run(cmd, *args):
                Path(cmd[-1]).write_bytes(b"x" * 2048)
                return Mock(returncode=0), "", ""
            source = muxer._MediaInfo(10, 1, 1, [{"codec_name": "hdmv_pgs_subtitle"}])
            target = muxer._MediaInfo(10, 1, 1, [{"codec_name": "subrip"}])
            with patch.object(muxer, "_resolve_probe", return_value="mock"), \
                    patch.object(muxer, "_probe_media", side_effect=[source, target]), \
                    patch.object(muxer, "_run_ffmpeg", side_effect=run):
                if manual:
                    self.backend.process_media("embed", [(video, sub)], "mock", False)
                else:
                    opts = dict(work_dir=self.root, translate_enabled=False, language="en", _ffmpeg="mock")
                    translate_only(sub, self.root, video, 1, 1, opts, self.events.append)
            self.assertEqual(video.read_bytes(), b"original")
            self.assertTrue(sub.exists())
            self.assertTrue(video.with_suffix(".mkv").exists())
            self.assertTrue(any("已保留原片" in e.get("message", "") for e in self.events))

    def test_backup_failure_preserves_sources_and_completion(self):
        video = self.root / "lesson.mp4"
        video.touch()
        source = video.with_suffix(".srt")
        source.write_bytes(b"1\n00:00:00,000 --> 00:00:01,000\nHello\n")
        original = source.read_bytes()
        output = video.with_suffix(".mkv")
        output.touch()
        opts = dict(work_dir=self.root, translate_enabled=False, language="en", _ffmpeg="mock")
        with patch("subtitle_app.translator._BACKUP_DIR", self.root / "backup"), \
                patch("subtitle_app.translator._copy_unique_backup", side_effect=OSError("full")), \
                patch("subtitle_app.translator.embed_subtitles_to_video", return_value=(output, True)), \
                patch("subtitle_app.translator._record_progress", side_effect=OSError("full")):
            translate_only(source, self.root, video, 1, 1, opts, self.events.append)
        self.assertTrue(video.exists())
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(self.events[-1]["type"], "file_completed")
        self.assertTrue(any("保存完成记录失败" in e.get("message", "") for e in self.events))

    def test_backup_failure_saves_separate_subtitle(self):
        audio = self.root / "lesson.wav"
        audio.touch()
        source = audio.with_suffix(".srt")
        source.write_bytes(b"1\n00:00:00,000 --> 00:00:01,000\nHello\n")
        original = source.read_bytes()
        opts = dict(work_dir=self.root, translate_enabled=False, language="en")
        with patch("subtitle_app.translator._copy_unique_backup", side_effect=PermissionError):
            translate_only(source, self.root, audio, 1, 1, opts, self.events.append)
        output = Path(next(e["path"] for e in self.events if e["type"] == "output_path"))
        self.assertNotEqual(output, source)
        self.assertEqual(source.read_bytes(), original)
        self.assertIn("Hello", output.read_text(encoding="utf-8"))

    def test_late_stop_does_not_change_saved_outcome(self):
        backend = self.backend
        video = self.root / "done.mp4"
        video.touch()
        backend.add([str(video)])

        def on_event(message):
            event = message["event"]
            self.events.append(event)
            if event["type"] == "results":
                backend.stop()

        backend.send = on_event
        with patch.object(backend.worker, "start") as start, patch.object(backend.worker, "thread", Mock()):
            start.side_effect = lambda jobs, opts: opts["post"]({"type": "done"})
            backend.start_processing()
            backend.task.join(5)
        self.assertFalse(backend.task.is_alive())
        self.assertFalse(backend.worker.stop_requested)
        self.assertFalse(next(e["stopped"] for e in self.events if e["type"] == "done"))

    def test_queue_restores_order_and_ignores_without_starting(self):
        paths = [self.root / f"{i}.mp4" for i in range(3)]
        for path in paths:
            path.touch()
        self.backend.add(list(map(str, paths)))
        self.backend.change_queue("reorder", list(map(str, reversed(paths))))
        self.backend.change_queue("ignore", [str(paths[0])])
        self.backend.change_queue("remove", [str(paths[1])])
        restored = desktop_backend.DesktopBackend(Mock())
        self.assertEqual(restored.jobs, [paths[2], paths[0]])
        self.assertEqual(restored.ignored, {paths[0]})
        self.assertIsNone(restored.task)
        restored.change_queue("remove", list(map(str, paths)))
        self.assertEqual(desktop_backend.DesktopBackend(Mock()).jobs, [])

    def test_damaged_queue_keeps_complete_paths_and_backs_up_only_before_saving(self):
        queue = self.backend.queue_path
        queue.parent.mkdir(exist_ok=True)
        paths = [str(self.root / f"视频{i}.mp4") for i in range(3)]
        content = json.dumps(paths, ensure_ascii=False).encode("utf-8-sig")
        queue.write_bytes(content)
        initial = desktop_backend.DesktopBackend(Mock())
        self.assertEqual(list(map(str, initial.jobs)), paths)
        self.assertFalse(initial._queue_warning)
        original = content[:content.rfind("视频".encode()) + 1]
        queue.write_bytes(original)
        restored = desktop_backend.DesktopBackend(Mock())
        self.assertEqual(list(map(str, restored.jobs)), paths[:2])
        self.assertTrue(any("恢复 2 项" in w for w in restored.initial_state()["warnings"]))
        backup = queue.with_name("desktop_queue.recovery.json")
        self.assertFalse(backup.exists())
        with patch.object(desktop_backend, "_copy_unique_backup", side_effect=OSError("disk full")):
            restored.change_queue("remove", paths[:1])
        self.assertEqual(queue.read_bytes(), original)
        self.assertFalse(backup.exists())
        restored.publish_queue()
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(load_json(queue), paths[1:2])
        self.assertEqual(desktop_backend.DesktopBackend(Mock()).jobs, [Path(paths[1])])

    def test_corrupt_cache_cannot_break_desktop_protocol_or_replace_external_edits(self):
        queue = self.backend.queue_path
        queue.parent.mkdir(exist_ok=True)
        valid = str(self.root / "valid.wav")
        invalid = str(self.root / "bad\ud800.mp4")
        queue.write_text(json.dumps([invalid, None, valid]), encoding="utf-8")
        self.backend.history_path.write_text(json.dumps({"ignored": [invalid, valid]}), encoding="utf-8")
        self.backend.results_path.write_text('{"seconds":NaN}', encoding="utf-8")
        restored = desktop_backend.DesktopBackend(Mock())
        state = restored.initial_state()
        self.assertEqual([row["path"] for row in state["jobs"]], [valid])
        self.assertTrue(state["jobs"][0]["ignored"])
        self.assertEqual(state["results"], {})
        json.dumps(state, ensure_ascii=False, allow_nan=False).encode("utf-8")
        queue.write_bytes(b'["external"]')
        restored.change_queue("remove", [valid])
        self.assertEqual(queue.read_bytes(), b'["external"]')

    def test_resume_continues_next_translation_batch_without_replay(self):
        backend = self.backend
        audio = self.root / "talk.wav"
        audio.touch()
        audio.with_suffix(".en.srt").write_text(
            "1\n00:00:00,000 --> 00:00:02,000\nFirst sentence.\n\n"
            "2\n00:00:03,000 --> 00:00:05,000\nSecond sentence.\n", encoding="utf-8")
        backend.settings.update(language="en", target_lang="zh", translation_batch_size=1, send_all=False)
        backend.add([str(audio)])
        paused = threading.Event()
        backend.send = lambda message: paused.set() if message["event"].get("state") == "paused" else None
        calls = []

        def translate(texts, *args):
            calls.extend(texts)
            if len(calls) == 1:
                backend.set_paused(True)
            return [{"id": 1, "zh": "第一句" if len(calls) == 1 else "第二句"}]

        with patch("subtitle_app.pipeline.find_tool", return_value=None), \
                patch("subtitle_app.translator.ensure_running", return_value=(True, "ok", False)), \
                patch.object(translation.TranslationClient, "_translate_batch", side_effect=translate):
            backend.start_processing()
            try:
                self.assertTrue(paused.wait(5))
                self.assertEqual(len(calls), 1)
                self.assertEqual(backend.jobs, [audio])
            finally:
                backend.set_paused(False)
                backend.task.join(5)
            self.assertFalse(backend.task.is_alive())
        self.assertEqual(len(set(calls)), 2)
        self.assertEqual(len(calls), 2)
        self.assertEqual(backend.jobs, [])
        self.assertIn("第二句", audio.with_suffix(".srt").read_text(encoding="utf-8"))

    def test_pause_between_extraction_and_conversion_then_resume_or_stop(self):
        for stop in (False, True):
            backend = self.backend
            paused = threading.Event()
            backend.send = lambda message: paused.set() if message["event"].get("state") == "paused" else None
            video = self.root / "clip.mkv"
            video.touch()
            subtitle = video.with_suffix(".srt")
            subtitle.touch()

            def extract(*args):
                backend.set_paused(True)
                return subtitle, "ok"

            with self.subTest(stop=stop), patch("subtitle_app.muxer.extract_embedded_subtitle", side_effect=extract), \
                    patch("subtitle_app.muxer.convert_to_mp4", return_value=(None, False)) as convert:
                backend.launch("extract", backend.process_media, "extract", [(video, None)], "mock", True)
                try:
                    self.assertTrue(paused.wait(3))
                    self.assertTrue(backend.task.is_alive())
                    convert.assert_not_called()
                finally:
                    if stop:
                        backend.stop()
                    else:
                        backend.set_paused(False)
                    backend.task.join(3)
                self.assertFalse(backend.task.is_alive())
                self.assertEqual(convert.call_count, 0 if stop else 1)
                row = load_json(backend.results_path)["rows"][0]
                self.assertEqual(row["status"], "已停止" if stop else "失败")
                self.assertEqual(row["outputs"], [str(subtitle)])
                self.assertTrue(video.exists())

    def test_legacy_light_header_uses_default_color(self):
        config = self.root / "config.json"
        save_json(config, {"theme": {
            "light": {"header": " #1A1A2E ", "accent": "#315cc9"},
            "dark": {"header": "#1a1a2e"},
        }})
        with patch.object(desktop_backend, "cfg", Config(config)), \
                patch.object(desktop_backend, "find_tool", return_value=None):
            themes = self.backend.initial_state()["themeOverrides"]
        self.assertEqual(themes, {
            "light": {"accent": "#315cc9"}, "dark": {"header": "#1a1a2e"},
        })

    def test_loads_nonempty_ignore_and_migrates_legacy_progress(self):
        path = self.root / "movie.mp4"
        path.touch()
        save_json(self.root / ".subtitle_progress.json", {"ignored": [str(path)]})
        backend = desktop_backend.DesktopBackend(Mock())
        backend.add([str(path)])
        self.assertTrue(backend.history_path.exists())
        self.assertTrue(backend.queue()[0]["ignored"])

    def test_media_queue_continues_with_frozen_settings_and_reports_failure(self):
        backend = self.backend
        first, second, third = (self.root / f"{i}.mp4" for i in (1, 2, 3))
        subtitle = self.root / "1.srt"
        for path in (first, second, third, subtitle):
            path.touch()
        backend.add([str(first)])
        backend.settings["target_lang"] = "zh"
        backend.settings["name_glossaries"] = {"zh": {"ぬね": "甲名"}}
        batches = []

        def run_batch(jobs, opts):
            batches.append((list(jobs), opts["target_lang"], opts["name_glossaries"]))
            if jobs == [first]:
                backend.save_settings({"target_lang": "ja", "glossary_texts": {"zh": "ぬね=丙名"}}, False)
                backend.add([str(subtitle), str(second), str(third)], check_done=False)
                backend.change_queue("remove", list(map(str, (first, second, third))))
                self.assertEqual(backend.jobs, [first])
                backend.add([str(second)])
                opts["post"]({"type": "error", "message": "第一批失败"})
            elif jobs == [second]:
                backend.add([str(third)])
                opts["post"]({"type": "done"})
            else:
                opts["post"]({"type": "done"})

        with patch.object(backend, "launch", side_effect=lambda _kind, run, *args: run(*args)), \
                patch.object(backend.worker, "start", side_effect=run_batch), \
                patch.object(backend.worker, "thread", Mock()):
            backend.start_processing()
        self.assertEqual(batches, [([path], "zh", {"zh": {"ぬね": "甲名"}}) for path in (first, second, third)])
        self.assertTrue(any(event.get("message") == "第一批失败" for event in self.events))
        self.assertTrue(self.events[-1]["failed"])

    def test_stop_prevents_next_batch_and_preserves_waiting_files(self):
        backend = self.backend
        completed, active, waiting = (self.root / f"{name}.mp4" for name in ("completed", "active", "waiting"))
        for path in (completed, active, waiting):
            path.touch()
        backend.add(list(map(str, (completed, active))))

        def run_batch(jobs, opts):
            opts["post"]({"type": "file_completed", "path": str(completed)})
            backend.add([str(waiting)])
            backend.stop()
            opts["post"]({"type": "done", "stopped": True})

        with patch.object(backend, "launch", side_effect=lambda _kind, run, *args: run(*args)), \
                patch.object(backend.worker, "start", side_effect=run_batch) as start, \
                patch.object(backend.worker, "thread", Mock()):
            backend.start_processing()
        start.assert_called_once()
        self.assertEqual(backend.jobs, [active, waiting])
        self.assertTrue(self.events[-1]["stopped"])

    def test_late_batch_events_cannot_complete_or_fail_the_next_batch(self):
        backend = self.backend
        one, two = self.root / "one.mp4", self.root / "two.mp4"
        one.touch()
        two.touch()
        backend.add([str(one)])
        posts = []

        def run_batch(jobs, opts):
            post = opts["post"]
            posts.append(post)
            path = str(jobs[0])
            post({"type": "file_started", "path": path})
            if jobs == [one]:
                backend.add([str(two)])
            else:
                posts[0]({"type": "file_completed", "path": path})
                posts[0]({"type": "error", "message": "stale"})
                self.assertEqual(backend.jobs, [two])
            post({"type": "file_completed", "path": path})
            post({"type": "file_completed", "path": path})
            post({"type": "done"})

        with patch.object(backend, "launch", side_effect=lambda _kind, run, *args: run(*args)), \
                patch.object(backend.worker, "start", side_effect=run_batch), \
                patch.object(backend.worker, "thread", Mock()):
            backend.start_processing()
        self.assertEqual(len(posts), 2)
        self.assertFalse(self.events[-1]["failed"])
        self.assertEqual(backend.jobs, [])
        self.assertEqual(sum(e.get("jobs") == [] for e in self.events), 1)
        posts[-1]({"type": "file_started", "path": str(two)})
        posts[-1]({"type": "log", "message": "stale"})
        self.assertEqual(self.events[-1]["type"], "done")

    def test_completed_deltas_preserve_new_jobs_and_restore_full_queue(self):
        backend = self.backend
        backend.queue_deltas = True
        first, skipped, failed, waiting = [self.root / f"{i}.wav" for i in range(4)]
        for path in (first, skipped, failed, waiting):
            path.touch()
        backend.add(list(map(str, (first, skipped, failed))))

        def run_batch(jobs, opts):
            post = opts["post"]
            post({"type": "file_completed", "path": str(first)})
            self.assertEqual(load_json(backend.queue_path), list(map(str, (skipped, failed))))
            backend.add([str(first), str(waiting)], check_done=False)
            backend.change_queue("unchecked", [str(waiting)])
            post({"type": "file_completed", "path": str(first)})
            post({"type": "file_completed", "path": str(skipped), "skipped": True,
                  "output": str(skipped.with_suffix(".srt"))})
            post({"type": "done", "failed": True})

        with patch.object(backend.worker, "start", side_effect=run_batch), \
                patch.object(backend.worker, "thread", Mock()):
            backend.start_processing()
            backend.task.join(timeout=5)
        self.assertFalse(backend.task.is_alive())
        updates = [event for event in self.events if event["type"] == "queue"]
        self.assertEqual([event for event in updates if "removed" in event], [
            {"type": "queue", "removed": str(first)},
            {"type": "queue", "removed": str(skipped)},
        ])
        expected = [failed, first, waiting]
        self.assertEqual(backend.jobs, expected)
        self.assertEqual([Path(row["path"]) for row in updates[-1]["jobs"]], expected)
        self.assertTrue(all(not row["active"] for row in updates[-1]["jobs"]))
        self.assertEqual(desktop_backend.DesktopBackend(Mock()).jobs, expected)

    def test_missing_worker_result_is_not_a_success(self):
        backend = self.backend
        path = self.root / "unfinished.wav"
        path.touch()
        backend.add([str(path)])
        with patch.object(backend.worker, "start"), patch.object(backend.worker, "thread", Mock()):
            backend.start_processing()
            backend.task.join(timeout=5)
        self.assertFalse(backend.task.is_alive())
        done = next(event for event in self.events if event["type"] == "done")
        self.assertTrue(done["failed"])
        self.assertEqual(backend.jobs, [path])
        self.assertIn("未收到批次结果", load_json(backend.results_path)["rows"][0]["reason"])

    def test_batch_done_without_file_completion_keeps_unfinished_jobs_and_reports_failure(self):
        first, second = self.root / "one.wav", self.root / "two.wav"
        first.touch()
        second.touch()
        self.backend.add([str(first), str(second)])

        def run_batch(jobs, opts):
            post = opts["post"]
            post({"type": "file_started", "path": str(first)})
            post({"type": "file_waiting", "path": str(first)})
            post({"type": "file_started", "path": str(first)})
            post({"type": "file_completed", "path": str(first)})
            post({"type": "file_started", "path": str(second)})
            post({"type": "done"})

        with patch.object(self.backend.worker, "start", side_effect=run_batch), \
                patch.object(self.backend.worker, "thread", Mock()), self.assertLogs(level="ERROR"):
            self.backend.start_processing()
            self.backend.task.join(5)
        self.assertFalse(self.backend.task.is_alive())
        self.assertEqual(self.backend.jobs, [second])
        self.assertTrue(next(e for e in self.events if e["type"] == "done")["failed"])
        self.assertEqual([e["path"] for e in self.events if e["type"] == "file_started"],
                         [str(first), str(first), str(second)])
        rows = load_json(self.backend.results_path)["rows"]
        self.assertEqual([row["status"] for row in rows], ["成功", "失败"])
        self.assertIn("1 个文件未完成", rows[1]["reason"])

    def test_queue_sizes_refresh_on_dispatch_and_readd_only(self):
        backend = self.backend
        paths = [self.root / f"{i}.mp4" for i in range(8)]
        for path in paths:
            path.touch()
        backend.add(list(map(str, paths)))
        paths[0].write_bytes(b"x" * 1024)

        def run_batch(jobs, opts):
            for path in jobs:
                opts["post"]({"type": "file_completed", "path": str(path)})
            opts["post"]({"type": "done"})

        with patch.object(desktop_backend.srt, "fmt_file_size", wraps=desktop_backend.srt.fmt_file_size) as size, \
                patch.object(backend, "launch", side_effect=lambda _kind, run, *args: run(*args)), \
                patch.object(backend.worker, "start", side_effect=run_batch), \
                patch.object(backend.worker, "thread", Mock()):
            backend.change_queue("reorder", list(map(str, reversed(paths))))
            self.assertEqual(size.call_count, 0)
            backend.start_processing()
            active = next(job for e in self.events if e["type"] == "queue"
                          for job in e["jobs"] if job["active"] and job["path"] == str(paths[0]))
            self.assertEqual(active["size"], "[1 KB]")
            self.assertEqual(backend.jobs, [])
            self.assertEqual(size.call_count, len(paths))
            paths[0].write_bytes(b"x" * 2048)
            backend.add([str(paths[0])], check_done=False)
            self.assertEqual(backend.queue()[0]["size"], "[2 KB]")
            self.assertEqual(size.call_count, len(paths) + 1)

    def test_pipeline_removes_each_completed_media_from_queue(self):
        backend = self.backend
        completed = self.root / "movie.mp4"
        failed = self.root / "other" / completed.name
        failed.parent.mkdir()
        audio = self.root / "audio.wav"
        embedded = self.root / "embedded.mp4"
        skipped = self.root / "skipped.mp4"
        ignored = self.root / "ignored.mp4"
        paths = [completed, failed, audio, embedded, skipped, ignored]
        srt = "1\n00:00:00,000 --> 00:00:01,000\nHello\n"
        for path in paths:
            path.touch()
            path.with_suffix(".en.srt").write_text(srt if path != failed else "", encoding="utf-8")
        skipped.with_suffix(".mkv").write_bytes(b"x" * 2048)
        backend.settings["pause_before_embed"] = False
        backend.add(list(map(str, paths)))
        backend.change_queue("ignore", [str(ignored)])
        save_json(backend.history_path, {"done": [str(skipped)], "ignored": [str(ignored)]})

        def embed(video, *args, **kwargs):
            if video == embedded:
                output = video.with_suffix(".mkv")
                output.touch()
                return output, True
            return None, False

        with patch("subtitle_app.pipeline.find_tool", return_value="mock-ffmpeg"), \
                patch("subtitle_app.muxer._probe_first_sub_stream", return_value={"codec_name": "subrip"}), \
                patch("subtitle_app.muxer._verify_duration", return_value=(True, "")), \
                patch("subtitle_app.translator.embed_subtitles_to_video", side_effect=embed):
            backend.start_processing(translate=False, retry=True)
            backend.task.join(timeout=5)
            self.assertFalse(backend.task.is_alive())

        done_index = next(i for i, event in enumerate(self.events) if event["type"] == "done")
        self.assertTrue(self.events[done_index]["failed"])
        queue_updates = [[Path(job["path"]) for job in event["jobs"]]
                         for event in self.events[:done_index] if event["type"] == "queue"]
        self.assertEqual(queue_updates[-4:], [
            [completed, failed, audio, embedded, ignored],
            [failed, audio, embedded, ignored],
            [failed, embedded, ignored],
            [failed, ignored],
        ])
        self.assertEqual(backend.jobs, [failed, ignored])
        restored = desktop_backend.DesktopBackend(Mock())
        self.assertEqual(restored.jobs, [failed, ignored])
        with patch("subtitle_app.desktop_backend.find_tool", return_value="mock"):
            rows = restored.initial_state()["results"]["rows"]
        self.assertEqual([row["status"] for row in rows], ["成功", "失败", "成功", "成功", "跳过"])
        self.assertEqual(rows[0]["outputs"], [str(completed.with_suffix(".srt"))])
        self.assertIn("字幕没有有效区块", rows[1]["reason"])
        self.assertTrue(completed.exists())
        self.assertTrue(completed.with_suffix(".srt").is_file())
        self.assertTrue(audio.with_suffix(".srt").is_file())
        self.assertTrue(embedded.with_suffix(".mkv").is_file())
        self.assertCountEqual(backend.history()["done"], map(str, (completed, audio, embedded, skipped)))

    def test_completed_history_matches_full_path_only(self):
        first, second = self.root / "目录 A", self.root / "目录 B"
        first.mkdir()
        second.mkdir()
        completed = first / "movie.part1.mp4"
        remaining = [second / completed.name, first / "movie.mp4", first / "movie.part1.wav"]
        for path in [completed, *remaining]:
            path.touch()
        recorded = str(completed)
        if os.name == "nt":
            recorded = recorded.upper().replace("\\", "/")
        save_json(self.backend.history_path, {"done": [recorded]})
        self.backend.add([str(first), str(second)])
        self.assertCountEqual(self.backend.jobs, remaining)
        self.backend.add([str(completed)], check_done=False)
        self.assertCountEqual(self.backend.jobs, [*remaining, completed])

    def test_history_does_not_probe_archived_absolute_paths(self):
        current = self.root / "today.mp4"
        current.touch()
        archive = [str(self.root / "offline" / f"{i}.mp4") for i in range(50)]
        save_json(self.backend.history_path, {
            "done": archive, "ignored": [archive[0]],
            "outputs": {p: {"path": p + ".srt"} for p in archive},
        })
        resolve = Path.resolve

        def resolve_current(path, *args, **kwargs):
            self.assertNotEqual(path.parent.name, "offline")
            return resolve(path, *args, **kwargs)

        with patch.object(Path, "resolve", resolve_current), patch.object(self.backend, "launch") as launch:
            self.assertEqual(self.backend.add([str(current)])["added"], 1)
            self.backend.start_processing(retry=True)
            self.assertEqual(launch.call_args.args[2]["_completed_paths"], set(map(Path, archive)))
            result = self.backend.remove_history("done", archive[::2])
            self.assertEqual(result, {"done": archive[1::2], "ignored": [archive[0]]})
        self.assertEqual(list(load_json(self.backend.history_path)["outputs"]), archive[1::2])

    def test_restoring_ignored_file_updates_queue_and_history(self):
        path = self.root / "movie.mp4"
        path.touch()
        self.backend.add([str(path)])
        self.backend.change_queue("ignore", [str(path)])
        self.assertTrue(self.backend.queue()[0]["ignored"])
        self.backend.remove_history("ignored", [str(path)])
        self.assertEqual(self.backend.history()["ignored"], [])
        self.assertFalse(self.backend.queue()[0]["ignored"])

    def test_cache_deletes_one_before_first_translation(self):
        path = self.root / desktop_backend.CACHE
        save_json(path, {"a": "one", "b": "two", "c": "three"})
        with patch.object(translation, "_shared_cache", {}), patch.object(translation, "_shared_cache_path", None):
            self.assertEqual(dict(self.backend.cache(["a"])), {"b": "two", "c": "three"})
        self.assertEqual(load_json(path), {"b": "two", "c": "three"})

    def test_incomplete_extraction_never_converts_or_deletes_source(self):
        video = self.root / "movie.mkv"
        video.touch()
        for code in (None, 1, 0):
            def run(cmd, *args, **kwargs):
                Path(cmd[-1]).write_text("partial" if code == 0 else "1\n00:00:00,000 --> 00:00:01,000\nHi\n")
                return None if code is None else (Mock(returncode=code), "", "")

            with self.subTest(code=code), patch("subtitle_app.muxer._probe_first_sub_stream", return_value=None), \
                    patch("subtitle_app.muxer._run_ffmpeg", side_effect=run), \
                    patch("subtitle_app.muxer.convert_to_mp4") as convert:
                self.backend.process_media("extract", [(video, None)], "mock", True)
                convert.assert_not_called()
                self.assertTrue(video.exists())
                self.assertFalse(video.with_suffix(".srt").exists())
                self.assertTrue(self.events[-1]["failed"])

    def test_conversion_failure_is_reported_separately(self):
        video = self.root / "movie.mkv"
        subtitle = video.with_suffix(".srt")
        video.touch()
        subtitle.touch()
        with patch("subtitle_app.muxer.extract_embedded_subtitle", return_value=(subtitle, "ok")), \
                patch("subtitle_app.muxer.convert_to_mp4", return_value=(None, False)):
            self.backend.process_media("extract", [(video, None)], "mock", True)
        self.assertTrue(self.events[-1]["failed"])
        self.assertIn("转换成功 0/1", self.events[-1]["message"])
        self.assertTrue(video.exists())

    def test_manual_embed_preserves_untrusted_sources(self):
        video, subtitle, mkv = (self.root / f"test.{ext}" for ext in ("mp4", "srt", "mkv"))
        for path in (video, subtitle, mkv):
            path.touch()
        with patch.object(desktop_backend.muxer, "embed_subtitles_to_video", return_value=(mkv, False)):
            self.backend.process_media("embed", [(video, subtitle)], "ffmpeg", False)
        self.assertTrue(video.exists())
        self.assertTrue(subtitle.exists())
        self.assertTrue(self.events[-1]["failed"])

    def test_paused_manual_media_rejects_a_replaced_output_before_source_cleanup(self):
        for kind in ("embed", "extract"):
            with self.subTest(kind=kind):
                video = self.root / ("source.mp4" if kind == "embed" else "other.mkv")
                sub = video.with_suffix(".srt")
                output = video.with_suffix(".mkv" if kind == "embed" else ".mp4")
                video.write_bytes(b"original")
                sub.write_bytes(b"captions")

                def produce(*args, **kwargs):
                    output.write_bytes(b"verified output")
                    return output, True

                def resume():
                    if output.exists():
                        output.write_bytes(b"bad")
                    return False

                with patch.object(self.backend, "checkpoint", side_effect=resume), \
                        patch.object(desktop_backend.muxer, "embed_subtitles_to_video", side_effect=produce), \
                        patch.object(desktop_backend.muxer, "extract_embedded_subtitle", return_value=(sub, "ok")), \
                        patch.object(desktop_backend.muxer, "convert_to_mp4", side_effect=produce):
                    self.backend.process_media(kind, [(video, sub if kind == "embed" else None)], "mock", True)
                self.assertTrue(self.events[-1]["failed"])
                self.assertEqual(video.read_bytes(), b"original")
                self.assertEqual(sub.read_bytes(), b"captions")
                self.assertEqual(output.read_bytes(), b"bad")
                self.assertNotIn(str(output), load_json(self.backend.results_path)["rows"][0]["outputs"])

    def test_manual_embed_waits_for_all_users_of_a_shared_subtitle(self):
        for failed in (None, 0, 1):
            with self.subTest(failed=failed):
                shared = self.root / "shared.srt"
                shared.write_bytes(b"captions")
                videos = [self.root / f"part{i}.mp4" for i in range(2)]
                for video in videos:
                    video.write_bytes(b"original")

                def embed(video, sub, *args, **kwargs):
                    self.assertEqual(sub.read_bytes(), b"captions")
                    if videos.index(video) == failed:
                        return None, False
                    result = video.with_suffix(".mkv")
                    result.write_bytes(b"ok")
                    return result, True

                with patch.object(desktop_backend.muxer, "embed_subtitles_to_video", side_effect=embed) as mux:
                    self.backend.process_media("embed", [(v, shared) for v in videos], "mock", False)
                self.assertEqual(mux.call_count, 2)
                self.assertEqual(shared.exists(), failed is not None)
                self.assertEqual(self.events[-1]["failed"], failed is not None)
                self.assertEqual([v.exists() for v in videos], [failed == i for i in range(2)])

    def test_manual_embed_keeps_new_or_updated_transcript_journal(self):
        for existing in (True, False):
            with self.subTest(existing=existing):
                video = self.root / f"v-{existing}.mp4"
                video.write_bytes(b"video")
                sub = video.with_suffix(".partial.srt")
                sub.write_bytes(b"snapshot")
                journal = desktop_backend.CheckpointJournal(sub)
                if existing:
                    journal.start()

                def embed(*args, **kwargs):
                    if not existing:
                        journal.start()
                    journal.append({"count": 1, "tail_ms": 1500, "segments": [[2000, 3000, "new"]]})
                    result = video.with_suffix(".mkv")
                    result.write_bytes(b"ok")
                    return result, True

                with patch.object(desktop_backend.muxer, "embed_subtitles_to_video", side_effect=embed):
                    self.backend.process_media("embed", [(video, sub)], "mock", False)
                self.assertTrue(self.events[-1]["failed"])
                self.assertEqual(video.read_bytes(), b"video")
                self.assertEqual(sub.read_bytes(), b"snapshot")
                self.assertEqual(list(journal.records())[0]["segments"][0][-1], "new")

    def test_pause_preserves_skip_edits_and_leaves_invalid_edits_open(self):
        from subtitle_app.translator import PauseResponse
        response = PauseResponse()
        backend = self.backend
        backend.request_pause({"type": "pause_before_embed", "response": response})
        token = backend.pause[0]
        with self.assertRaisesRegex(ValueError, "字幕"):
            backend.finish_pause(token, "embed", "not an srt")
        self.assertFalse(response.event.is_set())
        edited = "1\n00:00:00,000 --> 00:00:01,000\nedited\n"
        backend.finish_pause(token, "skip", edited)
        self.assertTrue(response.event.is_set())
        self.assertEqual((response.action, response.modified_text), ("skip", edited))

    def test_manual_embed_checks_sources_and_continues_after_one_file_changes(self):
        records = []
        for index in (1, 2):
            video, sub = (self.root / f"clip{index}.{ext}" for ext in ("mp4", "srt"))
            for path in (video, sub):
                path.write_bytes(b"source")
            records.append((video, sub))

        def embed(video, sub, *args, **kwargs):
            if video == records[0][0]:
                sub.write_bytes(b"user changes")
            result = video.with_suffix(".mkv")
            result.write_bytes(b"output")
            return result, True

        with patch.object(desktop_backend.muxer, "embed_subtitles_to_video", side_effect=embed):
            self.backend.process_media("embed", records, "mock", False)
        self.assertEqual(records[0][0].read_bytes(), b"source")
        self.assertEqual(records[0][1].read_bytes(), b"user changes")
        self.assertFalse(any(path.exists() for path in records[1]))
        self.assertTrue(self.events[-1]["failed"])
        self.assertIn("1/2", self.events[-1]["message"])


class TestTranslationRegressions(unittest.TestCase):
    def test_short_cues_do_not_accumulate_drift(self):
        blocks = [SubtitleBlock(i + 1, i / 10, (i + 1) / 10, "short") for i in range(100)]
        sanitize_blocks(blocks)
        self.assertLessEqual(blocks[-1].end, 10.5)
        self.assertEqual([b.start for b in blocks], [i / 10 for i in range(100)])
        self.assertTrue(all(b.end > b.start for b in blocks))

    def test_file_failure_does_not_emit_global_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            srt = root / "movie.srt"
            srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello", encoding="utf-8")
            events = []
            with patch("subtitle_app.translator.ensure_running", return_value=(True, "ok", False)), patch("subtitle_app.translator.TranslationClient") as cls:
                cls.return_value.translate_blocks.side_effect = RuntimeError("bad batch")
                with self.assertRaises(RuntimeError):
                    translate_only(srt, root, srt, 1, 1, {"work_dir": directory, "language": "en", "translate_enabled": True, "_detected_lang": "en"}, events.append)
            self.assertNotIn("error", [event["type"] for event in events])

    def test_stop_during_missing_translation_saves_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            client = translation.TranslationClient(root / "cache.json", lambda e: None)
            state = root / "state.json"
            stopped = False
            def batch(texts, *args):
                nonlocal stopped
                if len(texts) == 1:
                    stopped = True
                    return [{"id": 1, "zh": "translated"}]
                return [{"id": 1, "zh": "translated first"}]
            blocks = [SubtitleBlock(i, i, i + 1, f"sentence {i}") for i in range(3)]
            with patch.object(client, "_translate_batch", side_effect=batch):
                with self.assertRaises(translation.TranslationStopped):
                    client.translate_blocks(blocks, "en", True, state, stop_check=lambda: stopped)
            saved = load_json(state, {})
            self.assertEqual(saved["target_lang"], "zh")
            self.assertTrue(saved["done"])

    def test_target_language_separates_cache_and_state(self):
        self.assertNotEqual(sentence_cache_key("Hello", "m", True, "zh"), sentence_cache_key("Hello", "m", True, "en"))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            client = translation.TranslationClient(root / "cache.json", lambda e: None, target_lang="en")
            state = root / "state.json"
            save_json(state, {"model": client.model, "target_lang": "zh", "originals": {"0": "Hello"}, "done": {"0": "旧译文"}})
            blocks = [SubtitleBlock(1, 0, 1, "Hello")]
            with patch.object(client, "_translate_batch", return_value=[{"id": 1, "zh": "new translation"}]) as call:
                result = client.translate_blocks(blocks, "fr", True, state)
            call.assert_called_once()
            self.assertEqual(result, ["new translation"])
            self.assertIn(sentence_cache_key("Hello", client.model, True, "en"), client.cache)
            self.assertEqual(load_json(state, {})["target_lang"], "en")
