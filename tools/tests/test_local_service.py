#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""测试 local_service：服务探测、自动拉起（含就绪/失败/超时回滚）"""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from subtitle_app import local_service


class _FakeProc:
    """模拟 llama-server 子进程（保持运行，需显式 terminate 才会退出）"""
    def __init__(self):
        self.pid = 12345
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = 0

    def wait(self, timeout=None):
        self.returncode = 0


class _CrashedProc:
    """模拟启动后立即异常退出的 llama-server（如端口 bind 失败，退出码 1）"""
    def __init__(self, returncode=1):
        self.pid = 999
        self.returncode = returncode

    def poll(self):
        return self.returncode

    def terminate(self):
        pass

    def wait(self, timeout=None):
        pass


def _reset_state():
    local_service._owned_proc = None
    local_service._started_by_us = False
    local_service._ready_announced = False


class ShutdownOwnedTest(unittest.TestCase):
    """shutdown_owned 仅清理本会话拉起的 llama-server。"""

    def setUp(self):
        _reset_state()

    def test_shutdown_owned_terminates_and_force_kill(self):
        """shutdown_owned：terminate 生效则退出；无效则 taskkill 兜底强杀"""
        # terminate 生效路径
        got = []
        p = _FakeProc()
        p.terminate = lambda: got.append(1) or setattr(p, "returncode", 0)
        local_service._owned_proc = p
        local_service._started_by_us = True
        # 所有服务关闭调用均模拟，不能结束用户已有进程。
        with patch("subtitle_app.local_service.subprocess.run"):
            local_service.shutdown_owned()
        self.assertTrue(got)
        self.assertIsNone(local_service._owned_proc)
        # terminate 无效 → taskkill 兜底强杀
        class _StubbornProc(_FakeProc):
            def terminate(self):
                pass  # 假装 terminate 无效，poll 永远返回 None

            def wait(self, timeout=None):
                if self.returncode is None:
                    raise TimeoutError("still running")

        fake = _StubbornProc()
        local_service._owned_proc = fake
        with patch("subtitle_app.local_service.subprocess.run",
                   side_effect=lambda *a, **k: setattr(fake, "returncode", 0)) as mrun:
            self.assertTrue(local_service.shutdown_owned())
        taskkill_calls = [c for c in mrun.call_args_list
                          if c.args and c.args[0] and c.args[0][0] == "taskkill"]
        self.assertEqual(len(taskkill_calls), 1)
        self.assertIn(str(fake.pid), taskkill_calls[0].args[0])
        self.assertIsNone(local_service._owned_proc)

    def test_shutdown_failure_keeps_owned_handle_for_retry(self):
        from unittest.mock import Mock
        fake = Mock(pid=12345)
        fake.poll.return_value = None
        fake.wait.side_effect = TimeoutError("still running")
        local_service._owned_proc = fake
        local_service._started_by_us = True
        with patch("subtitle_app.local_service.subprocess.run"):
            self.assertFalse(local_service.shutdown_owned())
        self.assertIs(local_service._owned_proc, fake)
        self.assertTrue(local_service.is_owned_service_running())
        fake.poll.return_value = 0
        self.assertTrue(local_service.shutdown_owned())
        self.assertIsNone(local_service._owned_proc)

    def test_shutdown_never_terminates_external_service(self):
        with patch("subtitle_app.local_service.subprocess.run") as run:
            self.assertTrue(local_service.shutdown_owned())
            run.assert_not_called()


class LocalServiceTest(unittest.TestCase):
    def setUp(self):
        _reset_state()

    def tearDown(self):
        _reset_state()

    def test_empty_listener_table_skips_wait_but_query_failure_falls_back(self):
        from subtitle_app import windows_service
        with patch.object(windows_service, "os") as system, \
                patch.object(windows_service, "_listening_pids") as listeners, \
                patch.object(local_service.urllib.request, "urlopen") as urlopen, \
                patch("socket.socket") as socket_factory:
            system.name = "nt"
            listeners.return_value = set()
            self.assertFalse(local_service._probe())
            self.assertFalse(local_service._port_listening())
            urlopen.assert_not_called()
            socket_factory.assert_not_called()
            listeners.side_effect = OSError("unavailable")
            self.assertTrue(local_service._port_listening())
            socket_factory.return_value.connect.assert_called_once_with(
                (local_service._HOST, local_service._PORT))

    @patch.object(local_service, "listener_absent", return_value=False)
    def test_probe_and_listening_detection(self, _absent):
        # 模拟响应和连接，不依赖本机端口占用或代理设置。
        with patch.object(local_service.urllib.request, "urlopen") as urlopen, \
                patch.object(local_service, "trusted_service", return_value=True) as trusted:
            response = urlopen.return_value.__enter__.return_value
            response.geturl.return_value = local_service.service_url_prefix() + "/health"
            for status in (200, 503):
                with self.subTest(status=status):
                    response.status = status
                    self.assertEqual(local_service._probe(0.3), status == 200)
            response.status = 200
            trusted.return_value = False
            self.assertFalse(local_service._probe(0.3))
            urlopen.side_effect = TimeoutError("timed out")
            self.assertFalse(local_service._probe(0.3))

        for error in (None, ConnectionRefusedError("refused"), TimeoutError("timed out")):
            with self.subTest(error=error), patch("socket.socket") as socket_factory:
                sock = MagicMock()
                sock.connect.side_effect = error
                socket_factory.return_value = sock
                self.assertEqual(local_service._port_listening(0.2), error is None)
                sock.close.assert_called_once()

    def test_find_model_empty_and_first_gguf(self):
        # 空目录 → None
        with tempfile.TemporaryDirectory() as d, \
                patch.object(local_service, "_MODELS_DIR", Path(d)):
            self.assertIsNone(local_service._find_model())
        # 有 gguf → 返回第一个（文件名排序后）
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "Hy-MT3-1.8B-Q8_0.gguf").write_bytes(b"x")
            (p / "other.gguf").write_bytes(b"y")
            with patch.object(local_service, "_MODELS_DIR", p):
                self.assertEqual(local_service._find_model().name, "Hy-MT3-1.8B-Q8_0.gguf")

    def test_ensure_when_no_server_bin(self):
        with patch.object(local_service, "_SERVER", Path("Z:/__nonexistent__/llama-server.exe")), \
                patch.object(local_service, "_probe", lambda *a, **k: False), \
                patch.object(local_service, "_port_listening", lambda *a, **k: False):
            ok, detail, _ = local_service.ensure_running(0.5)
            self.assertFalse(ok)
            self.assertIn("找不到服务程序", detail)

    def test_ensure_launches_and_waits_ready(self):
        with tempfile.TemporaryDirectory() as d:
            mdir = Path(d)
            (mdir / "m.gguf").write_bytes(b"x")
            calls = []

            def fake_probe(*a, **k):
                calls.append(1)
                return len(calls) >= 3  # 前两次失败，模拟「启动需要时间」

            server = Path(d) / "llama-server.exe"
            server.write_bytes(b"")
            launches = []
            fake_proc = _FakeProc()

            with patch.object(local_service, "_SERVER", server), \
                    patch.object(local_service, "_MODELS_DIR", mdir), \
                    patch.object(local_service, "_probe", fake_probe), \
                    patch.object(local_service, "_port_listening", lambda *a, **k: False), \
                    patch.object(local_service, "_launch_owned",
                                 lambda m: launches.append(m) or fake_proc):
                ok, _, first = local_service.ensure_running(timeout=2)
                self.assertTrue(ok)
                self.assertTrue(first)
                self.assertEqual(len(launches), 1)
                # 服务已就绪：第二次调用不再拉起
                ok2, _, first2 = local_service.ensure_running(timeout=0.3)
                self.assertTrue(ok2)
                self.assertFalse(first2)
                self.assertEqual(len(launches), 1)

    def test_ensure_aborts_on_timeout(self):
        with tempfile.TemporaryDirectory() as d:
            server = Path(d) / "llama-server.exe"
            server.write_bytes(b"")
            mdir = Path(d)
            (mdir / "m.gguf").write_bytes(b"x")
            got_terminated = []

            class _T(_FakeProc):
                def terminate(self):
                    got_terminated.append(1)
                    super().terminate()

            with patch.object(local_service, "_SERVER", server), \
                    patch.object(local_service, "_MODELS_DIR", mdir), \
                    patch.object(local_service, "_probe", lambda *a, **k: False), \
                    patch.object(local_service, "_port_listening", lambda *a, **k: False), \
                    patch.object(local_service, "_launch_owned", lambda m: _T()):
                ok, detail, _ = local_service.ensure_running(timeout=0.2)
                self.assertFalse(ok)
                self.assertTrue(got_terminated)   # 超时后终止了进程
                self.assertIsNone(local_service._owned_proc)

    def test_ensure_self_heals_after_ready_crash(self):
        """回归：服务就绪后进程崩溃（拉起者早已返回），下次调用应重置状态并重新拉起

        旧逻辑只在"拉起者"分支重置状态；就绪后崩溃时 _started_by_us 仍为 True，
        ensure_running 永远判"已启动过"而不重拉，同轮剩余文件全部失败且重试无效。
        """
        with tempfile.TemporaryDirectory() as d:
            server = Path(d) / "llama-server.exe"
            server.write_bytes(b"")
            mdir = Path(d)
            (mdir / "m.gguf").write_bytes(b"x")
            launches = []
            probe_calls = []

            # 场景：服务已就绪过（_ready_announced=True），随后进程崩死
            crashed = _CrashedProc(returncode=1)
            local_service._owned_proc = crashed
            local_service._started_by_us = True
            local_service._ready_announced = True

            def fake_probe(*a, **k):
                probe_calls.append(1)
                # 第一次调用（检测崩溃后）仍失败；拉起后第二次探测成功
                return len(probe_calls) >= 2

            with patch.object(local_service, "_SERVER", server), \
                    patch.object(local_service, "_MODELS_DIR", mdir), \
                    patch.object(local_service, "_probe", fake_probe), \
                    patch.object(local_service, "_port_listening", lambda *a, **k: False), \
                    patch.object(local_service, "_launch_owned",
                                 lambda m: launches.append(m) or _FakeProc()):
                ok, _, _ = local_service.ensure_running(timeout=2)

            self.assertTrue(ok, "就绪后崩溃应能自愈重新拉起")
            self.assertEqual(len(launches), 1, "应重新拉起一次")
            self.assertIsNot(local_service._owned_proc, crashed, "旧进程应已被替换")

    def test_ensure_waiter_timeout_does_not_kill_shared_proc(self):
        """并发：非启动者超时不得杀掉共享 llama-server（防止并行翻译"杀-起"抖动）"""
        with tempfile.TemporaryDirectory() as d:
            server = Path(d) / "llama-server.exe"
            server.write_bytes(b"")
            mdir = Path(d)
            (mdir / "m.gguf").write_bytes(b"x")
            got_terminated = []

            class _T(_FakeProc):
                def terminate(self):
                    got_terminated.append(1)
                    super().terminate()

            fake_proc = _T()
            # 模拟"启动者已拉起但服务未就绪"：直接置共享状态
            local_service._owned_proc = fake_proc
            local_service._started_by_us = True
            results = []

            def waiter():
                ok, _, _ = local_service.ensure_running(timeout=0.15)
                results.append(ok)

            with patch.object(local_service, "_SERVER", server), \
                    patch.object(local_service, "_MODELS_DIR", mdir), \
                    patch.object(local_service, "_probe", lambda *a, **k: False), \
                    patch.object(local_service, "_port_listening", lambda *a, **k: False), \
                    patch.object(local_service, "_launch_owned", lambda m: fake_proc):
                t = threading.Thread(target=waiter)
                t.start()
                t.join(timeout=5)

            self.assertEqual(results, [False])                  # 等待者超时失败
            self.assertFalse(got_terminated)                    # 但没有杀共享进程
            self.assertIsNotNone(local_service._owned_proc)     # 进程仍在等待就绪
            self.assertTrue(local_service._started_by_us)       # 共享状态未被等待者重置

    def test_ensure_concurrent_waiters_all_succeed(self):
        """并发：多个调用者同时等待，有且仅有一个启动者，最终全部就绪"""
        with tempfile.TemporaryDirectory() as d:
            server = Path(d) / "llama-server.exe"
            server.write_bytes(b"")
            mdir = Path(d)
            (mdir / "m.gguf").write_bytes(b"x")
            probe_calls = []
            launches = []
            fake_proc = _FakeProc()

            def fake_probe(*a, **k):
                probe_calls.append(1)
                return len(probe_calls) >= 4  # 前 3 次失败，模拟模型加载时间

            with patch.object(local_service, "_SERVER", server), \
                    patch.object(local_service, "_MODELS_DIR", mdir), \
                    patch.object(local_service, "_probe", fake_probe), \
                    patch.object(local_service, "_port_listening", lambda *a, **k: False), \
                    patch.object(local_service, "_launch_owned",
                                 lambda m: launches.append(m) or fake_proc):
                results = []

                def call():
                    ok, _, _ = local_service.ensure_running(timeout=3)
                    results.append(ok)

                ts = [threading.Thread(target=call) for _ in range(3)]
                for t in ts:
                    t.start()
                for t in ts:
                    t.join(timeout=10)

            self.assertEqual(len(launches), 1, "并发下应只有一个调用者拉起进程")
            self.assertEqual(results, [True, True, True])

    def test_owned_loading_service_is_not_foreign_port(self):
        """本会话进程已监听、模型尚未就绪时，后续调用者应继续等待。"""
        proc = _FakeProc()
        local_service._owned_proc = proc
        local_service._started_by_us = True
        with patch.object(local_service, "_probe", side_effect=[False, True]), \
                patch.object(local_service, "_port_listening", return_value=True), \
                patch.object(local_service, "_launch_owned") as launch:
            ok, detail, _ = local_service.ensure_running(timeout=1)
        self.assertTrue(ok, detail)
        launch.assert_not_called()
        self.assertIs(local_service._owned_proc, proc)

    def test_foreign_port_is_rejected_without_launch(self):
        with patch.object(local_service, "_probe", return_value=False), \
                patch.object(local_service, "_port_listening", return_value=True), \
                patch.object(local_service, "_launch_owned") as launch:
            ok, detail, _ = local_service.ensure_running(timeout=1)
        self.assertFalse(ok)
        self.assertIn("其他进程", detail)
        launch.assert_not_called()

    def test_startup_diagnosis_tail_and_netsh(self):
        """诊断：无日志返回空串；普通错误附日志尾部不带 netsh；bind 失败附 netsh 提示"""
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "srv.log"
            with patch.object(local_service, "_SERVER_LOG", log):
                self.assertEqual(local_service._startup_diagnosis(), "")
                log.write_text("\n  \nline one\nline two\n", encoding="utf-8")
                diag = local_service._startup_diagnosis()
                self.assertIn("line two", diag)
                self.assertIn("line one", diag)
                self.assertNotIn("netsh", diag)  # 非 bind 失败 → 不给端口提示
                log.write_text("旧日志\n" * 10000 + "一\n\n 二 \n三\n四\n五\n", encoding="utf-8")
                diag = local_service._startup_diagnosis()
                self.assertNotIn("旧日志", diag)
                self.assertIn("一\n二\n三\n四\n五", diag)
        # bind 失败（如被 Windows 端口预留占走）→ 附管理员 netsh 修复命令
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "srv.log"
            log.write_text(
                "0.30 E srv  start: couldn't bind HTTP server socket, "
                "hostname: 127.0.0.1, port: 8080\n", encoding="utf-8")
            with patch.object(local_service, "_SERVER_LOG", log):
                diag = local_service._startup_diagnosis()
            self.assertIn("couldn't bind", diag)
            self.assertIn("netsh", diag)
            self.assertIn("excludedportrange", diag)

    def test_ensure_crash_reports_diagnosis_and_resets(self):
        """进程启动即崩：报错带日志级真实原因（不再堆笼统猜测），且状态复位可重试"""
        with tempfile.TemporaryDirectory() as d:
            server = Path(d) / "llama-server.exe"
            server.write_bytes(b"")
            mdir = Path(d)
            (mdir / "m.gguf").write_bytes(b"x")
            log = Path(d) / "llama-server.log"
            log.write_text(
                "0.00 I srv  llama_server: starting\n"
                "0.30 E srv  start: couldn't bind HTTP server socket, "
                "hostname: 127.0.0.1, port: 8080\n"
                "0.31 E srv  llama_server: exiting due to HTTP server error\n",
                encoding="utf-8")
            with patch.object(local_service, "_SERVER", server), \
                    patch.object(local_service, "_MODELS_DIR", mdir), \
                    patch.object(local_service, "_SERVER_LOG", log), \
                    patch.object(local_service, "_probe", lambda *a, **k: False), \
                    patch.object(local_service, "_port_listening", lambda *a, **k: False), \
                    patch.object(local_service, "_launch_owned", lambda m: _CrashedProc()):
                ok, detail, _ = local_service.ensure_running(timeout=1)
        self.assertFalse(ok)
        self.assertIn("couldn't bind", detail)           # 日志里的真实原因
        self.assertIn("netsh", detail)                   # 针对性修复命令
        self.assertNotIn("可能原因", detail)              # 有诊断后不再叠加笼统猜测
        self.assertFalse(local_service._started_by_us)   # 状态已复位，允许重试
        self.assertIsNone(local_service._owned_proc)


if __name__ == "__main__":
    unittest.main()
