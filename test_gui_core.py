#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gui_core.py 헤드리스 단위 테스트 (tkinter 없이 실행)

    python test_gui_core.py
"""

from __future__ import annotations

import base64
import json
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import gui_core  # noqa: E402


FAKE_RUNNER_SOURCE = r'''
import os, sys, time

print("fake runner start", flush=False)
print("args=" + " ".join(sys.argv[1:]), flush=False)
print("env_unbuffered=" + str(os.environ.get("PYTHONUNBUFFERED")), flush=False)
print("write_through=" + str(getattr(sys.stdout, "write_through", None)), flush=False)
print("PYTHONUTF8=" + str(os.environ.get("PYTHONUTF8")), flush=False)
print("한글 로그 줄", flush=False)

here = os.path.dirname(os.path.abspath(__file__))
code_file = os.path.join(here, "exit_code.txt")
if os.path.exists(code_file):
    try:
        code = int(open(code_file, encoding="utf-8").read().strip() or "0")
    except Exception:
        code = 0
    os.remove(code_file)
    print("exiting with %d" % code, flush=False)
    sys.exit(code)

print("fake runner sleeping", flush=False)
time.sleep(60)
'''


class CDPHandler(BaseHTTPRequestHandler):
    mode = "good"

    def do_GET(self):  # noqa: N802
        if self.path != "/json/version":
            self.send_response(404)
            self.end_headers()
            return
        if self.server.mode == "error":
            self.send_response(500)
            self.end_headers()
            return
        if self.server.mode == "html":
            body = b"<html>not chrome</html>"
        elif self.server.mode == "emptyjson":
            body = b'{"foo": "bar"}'
        else:
            body = json.dumps({"Browser": "Chrome/120.0", "webSocketDebuggerUrl": "ws://x"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # 조용히
        pass


def start_cdp_server(mode="good"):
    server = ThreadingHTTPServer(("127.0.0.1", 0), CDPHandler)
    server.mode = mode
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def make_job(path: Path, data: dict, mtime: float | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def wait_until(predicate, timeout=6.0, interval=0.03):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class ConfigPathTests(unittest.TestCase):
    def test_account_ports_defaults(self):
        self.assertEqual(gui_core.account_ports({}, ["moonikotin", "gkwlgh20"]), {"moonikotin": 9222, "gkwlgh20": 9224})
        cfg = {"account_ports": {"moonikotin": 9333}, "chrome_debug_url": "http://127.0.0.1:9555"}
        ports = gui_core.account_ports(cfg, ["moonikotin", "gkwlgh20", "pksrh"])
        self.assertEqual(ports, {"moonikotin": 9333, "gkwlgh20": 9224, "pksrh": 9223})

    def test_load_config_repo(self):
        cfg = gui_core.load_config(ROOT)
        self.assertEqual(gui_core.account_ports(cfg, ["moonikotin", "gkwlgh20"]), {"moonikotin": 9222, "gkwlgh20": 9224})
        self.assertEqual(cfg.get("default_blog_id"), "moonikotin")

    def test_load_config_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = gui_core.load_config(Path(tmp))
            self.assertEqual(cfg["chrome_debug_url"], "http://127.0.0.1:9222")

    def test_resolve_profile_dir(self):
        env = {"LOCALAPPDATA": r"C:\Users\gkwlg\AppData\Local"}
        cfg = {"account_profiles": {
            "moonikotin": r"%LOCALAPPDATA%\NaverBlogRunner\chrome-profile",
            "gkwlgh20": r"%LOCALAPPDATA%\NaverBlogRunner\chrome-profile-gkwlgh20",
        }}
        self.assertEqual(
            gui_core.resolve_profile_dir("moonikotin", cfg, env),
            r"C:\Users\gkwlg\AppData\Local\NaverBlogRunner\chrome-profile",
        )
        self.assertEqual(
            gui_core.resolve_profile_dir("gkwlgh20", cfg, env),
            r"C:\Users\gkwlg\AppData\Local\NaverBlogRunner\chrome-profile-gkwlgh20",
        )
        # 계정 프로필 설정이 없으면 moonikotin/gkwlgh20 기본 경로를 만든다
        self.assertIn("chrome-profile-pksrh", gui_core.resolve_profile_dir("pksrh", {}, env))

    def test_find_chrome_exe(self):
        env = {"ProgramFiles": r"C:\Program Files"}
        target = r"C:\Program Files" + r"\Google\Chrome\Application\chrome.exe"
        self.assertEqual(gui_core.find_chrome_exe(env, exists=lambda p: p == target), target)
        self.assertIsNone(gui_core.find_chrome_exe({"ProgramFiles": r"X:\none"}, exists=lambda p: False))

    def test_build_chrome_command(self):
        cmd = gui_core.build_chrome_command(r"C:\chrome.exe", 9222, r"C:\profile")
        self.assertEqual(cmd[0], r"C:\chrome.exe")
        self.assertIn("--remote-debugging-port=9222", cmd)
        self.assertIn(r"--user-data-dir=C:\profile", cmd)
        self.assertEqual(cmd[-1], "https://blog.naver.com")

    def test_open_chrome_launch_and_already_running(self):
        launched = {}

        def fake_popen(cmd, **kw):
            launched["cmd"] = cmd
            launched["kw"] = kw
            return SimpleNamespace(pid=4321)

        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "profile"
            cfg = {"account_ports": {"moonikotin": 9333}, "account_profiles": {"moonikotin": str(profile)}}
            env = {"ProgramFiles": str(Path(tmp) / "pf")}

            ok, msg = gui_core.open_chrome(
                "moonikotin", cfg, env=env, popen=fake_popen, platform_name="nt",
                exists=lambda p: p.endswith("chrome.exe"), cdp_checker=lambda port: False,
            )
            self.assertTrue(ok, msg)
            self.assertTrue(profile.exists())
            self.assertIn("--remote-debugging-port=9333", launched["cmd"])
            self.assertIn(f"--user-data-dir={profile}", launched["cmd"])
            self.assertIn("creationflags", launched["kw"])

            # 이미 열려 있으면 새로 띄우지 않는다
            ok2, msg2 = gui_core.open_chrome(
                "moonikotin", cfg, env=env, popen=lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not launch")),
                exists=lambda p: False, cdp_checker=lambda port: True,
            )
            self.assertTrue(ok2)
            self.assertIn("이미 실행 중", msg2)

            # 크롬 실행 파일이 없으면 실패 메시지
            ok3, msg3 = gui_core.open_chrome(
                "moonikotin", cfg, env={}, popen=fake_popen, exists=lambda p: False, cdp_checker=lambda port: False,
            )
            self.assertFalse(ok3)
            self.assertIn("Chrome", msg3)


class CDPTests(unittest.TestCase):
    def test_check_cdp_good(self):
        server, port = start_cdp_server("good")
        try:
            self.assertTrue(gui_core.check_cdp(port, timeout=1.0))
        finally:
            server.shutdown()
            server.server_close()

    def test_check_cdp_bad_responses(self):
        for mode in ("error", "html", "emptyjson"):
            server, port = start_cdp_server(mode)
            try:
                self.assertFalse(gui_core.check_cdp(port, timeout=1.0), mode)
            finally:
                server.shutdown()
                server.server_close()

    def test_check_cdp_closed_port(self):
        server, port = start_cdp_server("good")
        server.shutdown()
        server.server_close()
        self.assertFalse(gui_core.check_cdp(port, timeout=0.3))
        self.assertFalse(gui_core.check_cdp(0))

    def test_wait_for_ports(self):
        calls = {"n": 0}

        def checker(port):
            calls["n"] += 1
            return calls["n"] >= 3

        result = gui_core.wait_for_ports({"a": 1, "b": 2}, timeout=2.0, interval=0.02, checker=checker)
        self.assertEqual(result, {"a": True, "b": True})

        start = time.time()
        result = gui_core.wait_for_ports({"a": 1}, timeout=0.05, interval=0.02, checker=lambda p: False)
        self.assertEqual(result, {"a": False})
        self.assertLess(time.time() - start, 1.0)


class CommandTests(unittest.TestCase):
    def test_runner_command_has_unbuffered(self):
        cmd = gui_core.build_runner_command(sys.executable, Path("/tmp/repo"), "moonikotin")
        self.assertEqual(cmd[0], sys.executable)
        self.assertEqual(cmd[1], "-u")
        self.assertTrue(cmd[2].endswith("runner.py"))
        self.assertEqual(cmd[3:], ["--watch", "--account", "moonikotin"])

    def test_runner_env_unbuffered_utf8(self):
        env = gui_core.runner_env({"PATH": "/bin"})
        self.assertEqual(env["PYTHONUNBUFFERED"], "1")
        self.assertEqual(env["PYTHONIOENCODING"], "utf-8")
        self.assertEqual(env["PYTHONUTF8"], "1")
        self.assertEqual(env["PATH"], "/bin")

    def test_console_python_executable(self):
        exe = r"C:\Python312\pythonw.exe"
        self.assertEqual(gui_core.console_python_executable(exe, exists=lambda p: True), r"C:\Python312\python.exe")
        self.assertEqual(gui_core.console_python_executable(exe, exists=lambda p: False), exe)
        self.assertEqual(gui_core.console_python_executable("/usr/bin/python3"), "/usr/bin/python3")

    def test_git_pull_and_brand_commands(self):
        cmd = gui_core.build_git_pull_command(sys.executable)
        self.assertEqual(cmd[1], "-u")
        self.assertIn("git_pull", cmd[-1])
        self.assertIn("import runner", cmd[-1])
        cmd2 = gui_core.build_brand_connect_command(sys.executable, Path("/tmp/repo"))
        self.assertEqual(cmd2[1], "-u")
        self.assertTrue(cmd2[2].endswith("brand_connect.py"))
        self.assertEqual(cmd2[3:], [])  # 수동 실행은 기본 인자 없이

    def test_brand_connect_auto_command(self):
        cmd = gui_core.build_brand_connect_command(sys.executable, Path("/tmp/repo"), wait_cdp=20, lock_wait=300)
        self.assertTrue(cmd[2].endswith("brand_connect.py"))
        self.assertEqual(cmd[3:], ["--wait-cdp", "20", "--lock-wait", "300"])
        auto = gui_core.build_brand_connect_auto_command(sys.executable, Path("/tmp/repo"))
        self.assertEqual(auto[3:], [
            "--wait-cdp", str(gui_core.BRAND_CONNECT_AUTO_WAIT_CDP),
            "--lock-wait", str(gui_core.BRAND_CONNECT_AUTO_LOCK_WAIT),
        ])
        self.assertGreaterEqual(gui_core.BRAND_CONNECT_AUTO_WAIT_CDP, 60)
        manual = gui_core.build_brand_connect_manual_command(sys.executable, Path("/tmp/repo"))
        self.assertEqual(manual[3:], [
            "--wait-cdp", str(gui_core.BRAND_CONNECT_MANUAL_WAIT_CDP),
            "--lock-wait", str(gui_core.BRAND_CONNECT_AUTO_LOCK_WAIT),
        ])
        self.assertGreaterEqual(gui_core.BRAND_CONNECT_MANUAL_WAIT_CDP, 60)

    def test_brand_connect_accounts(self):
        self.assertEqual(gui_core.brand_connect_accounts({"brand_connect_accounts": ["moonikotin"]}), ["moonikotin"])
        self.assertEqual(gui_core.brand_connect_accounts({}), ["moonikotin"])
        self.assertEqual(gui_core.brand_connect_accounts({"brand_connect_accounts": [" "]}), ["moonikotin"])
        self.assertEqual(gui_core.brand_connect_accounts({"brand_connect_accounts": ["pksrh"]}), ["pksrh"])


class JobTests(unittest.TestCase):
    def _build_tree(self, tmp: str) -> Path:
        root = Path(tmp)
        jobs = root / "jobs"
        make_job(jobs / "pending" / "2026-12-21-moonikotin-a-v1.json", {
            "id": "2026-12-21-moonikotin-a-v1", "account": "moonikotin", "mode": "draft",
            "title": "첫 번째 대기 원고",
        }, mtime=1000)
        make_job(jobs / "pending" / "2026-12-21-gkwlgh20-b-v1.json", {
            "id": "2026-12-21-gkwlgh20-b-v1", "account": "gkwlgh20", "mode": "draft",
            "title": "로그인 필요한 원고",
        }, mtime=2000)
        make_job(jobs / "results" / "2026-12-21-gkwlgh20-b-v1.json", {
            "id": "2026-12-21-gkwlgh20-b-v1", "status": "login_required",
        })
        make_job(jobs / "pending" / "2026-12-21-gkwlgh20-c-v1.json", {
            "id": "2026-12-21-gkwlgh20-c-v1", "account": "gkwlgh20", "mode": "publish",
            "title": "발행 모드 원고",
        }, mtime=1500)
        (jobs / "pending" / "broken.json").write_text("{not json", encoding="utf-8")
        (jobs / "pending" / "notes.txt").write_text("무시", encoding="utf-8")
        (jobs / "pending" / ".hidden.json").write_text("{}", encoding="utf-8")
        make_job(jobs / "pending" / "noaccount.json", {"id": "noaccount", "title": "계정 없는 원고"})

        make_job(jobs / "done" / "2026-12-20-moonikotin-d1.json", {
            "id": "2026-12-20-moonikotin-d1", "account": "moonikotin", "mode": "draft", "title": "완료 1",
        }, mtime=500)
        make_job(jobs / "results" / "2026-12-20-moonikotin-d1.json", {
            "id": "2026-12-20-moonikotin-d1", "status": "drafted", "finishedAt": "2026-12-21T14:12:44",
        })
        make_job(jobs / "done" / "2026-12-19-gkwlgh20-d2.json", {
            "id": "2026-12-19-gkwlgh20-d2", "account": "gkwlgh20", "mode": "publish", "title": "완료 2",
        }, mtime=900)
        make_job(jobs / "results" / "2026-12-19-gkwlgh20-d2.json", {
            "id": "2026-12-19-gkwlgh20-d2", "status": "published", "finishedAt": "2026-12-20T09:00:00",
        })
        make_job(jobs / "done" / "2026-12-18-moonikotin-d3.json", {
            "id": "2026-12-18-moonikotin-d3", "account": "moonikotin", "mode": "draft", "title": "완료 3",
        }, mtime=700)
        make_job(jobs / "failed" / "2026-12-17-gkwlgh20-f1.json", {
            "id": "2026-12-17-gkwlgh20-f1", "account": "gkwlgh20", "mode": "draft", "title": "실패 원고",
        }, mtime=800)
        make_job(jobs / "results" / "2026-12-17-gkwlgh20-f1.json", {
            "id": "2026-12-17-gkwlgh20-f1", "status": "failed",
        })
        (jobs / "done" / ".gitkeep").write_text("", encoding="utf-8")
        return root

    def test_collect_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._build_tree(tmp)
            view = gui_core.collect_jobs(root, default_account="moonikotin")

            self.assertEqual(len(view.pending), 5)  # 정상 4 + 깨진 파일 1 (txt/hidden 제외)
            self.assertEqual(len(view.done), 3)
            self.assertEqual(len(view.failed), 1)
            self.assertEqual(len(view.errors), 1)

            by_name = {e.filename: e for e in view.pending}
            self.assertNotIn("notes.txt", by_name)
            self.assertNotIn(".hidden.json", by_name)
            self.assertEqual(by_name["2026-12-21-moonikotin-a-v1.json"].status_label, "대기")
            self.assertEqual(by_name["2026-12-21-gkwlgh20-b-v1.json"].status_label, "로그인 필요")
            self.assertEqual(by_name["2026-12-21-gkwlgh20-b-v1.json"].status_key, "login_required")
            self.assertEqual(by_name["2026-12-21-gkwlgh20-c-v1.json"].mode_label, "발행")
            self.assertEqual(by_name["2026-12-21-moonikotin-a-v1.json"].mode_label, "임시저장")
            self.assertEqual(by_name["broken.json"].status_label, "파일 오류")
            self.assertEqual(by_name["noaccount.json"].account, "moonikotin")

            done_by_name = {e.filename: e for e in view.done}
            self.assertEqual(done_by_name["2026-12-20-moonikotin-d1.json"].status_label, "임시저장 완료")
            self.assertEqual(done_by_name["2026-12-20-moonikotin-d1.json"].time_label, "12-21 14:12")
            self.assertEqual(done_by_name["2026-12-19-gkwlgh20-d2.json"].status_label, "발행 완료")
            self.assertEqual(done_by_name["2026-12-18-moonikotin-d3.json"].status_label, "완료")
            # 최근 완료는 finishedAt 기준 내림차순
            self.assertEqual([e.job_id for e in view.done], [
                "2026-12-20-moonikotin-d1", "2026-12-19-gkwlgh20-d2", "2026-12-18-moonikotin-d3",
            ])
            self.assertEqual(view.failed[0].status_label, "실패")

            pending_counts, done_counts = gui_core.account_counts(view, ["moonikotin", "gkwlgh20"])
            self.assertEqual(pending_counts, {"moonikotin": 2, "gkwlgh20": 2})
            self.assertEqual(done_counts, {"moonikotin": 2, "gkwlgh20": 1})

    def test_collect_jobs_missing_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            view = gui_core.collect_jobs(Path(tmp))
            self.assertEqual((view.pending, view.done, view.failed, view.errors), ([], [], [], []))

    def test_jobs_signature_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._build_tree(tmp)
            sig1 = gui_core.jobs_signature(root)
            self.assertEqual(sig1, gui_core.jobs_signature(root))
            make_job(root / "jobs" / "pending" / "new-job.json", {"id": "new", "title": "새 원고"})
            self.assertNotEqual(sig1, gui_core.jobs_signature(root))

    def test_format_iso_short(self):
        self.assertEqual(gui_core.format_iso_short("2026-12-21T14:12:44"), "12-21 14:12")
        self.assertEqual(gui_core.format_iso_short(""), "")


class LogTests(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(gui_core.parse_log_level("[14:00:01] INFO    [moonikotin] 시작"), "INFO")
        self.assertEqual(gui_core.parse_log_level("[14:00:01] WARN    [moonikotin] 경고"), "WARN")
        self.assertEqual(gui_core.parse_log_level("[14:00:01] ERROR   [moonikotin] 실패"), "ERROR")
        self.assertEqual(gui_core.parse_log_level("[14:00:01] SYS     전체 시작"), "SYS")
        self.assertEqual(gui_core.parse_log_level("Traceback (most recent call last):"), "ERROR")
        self.assertEqual(gui_core.parse_log_level("평범한 줄"), "INFO")
        self.assertEqual(gui_core.parse_log_level("\x1b[31mERROR\x1b[0m 색 제거"), "ERROR")
        self.assertEqual(gui_core.strip_ansi("\x1b[31mERROR\x1b[0m"), "ERROR")

    def test_buffer_filter_and_clear(self):
        buf = gui_core.LogBuffer(maxlen=3)
        r1 = buf.append("moonikotin", "[1] WARN a")
        r2 = buf.append("gkwlgh20", "[2] ERROR b")
        r3 = buf.append("시스템", "[3] SYS c")
        r4 = buf.append("moonikotin", "[4] INFO d")
        self.assertEqual([r1.seq, r2.seq, r3.seq, r4.seq], [1, 2, 3, 4])
        self.assertEqual(r1.level, "WARN")
        self.assertEqual(len(buf), 3)  # maxlen=3 → 가장 오래된 것 밀려남
        self.assertEqual([r.text for r in buf.filtered("전체")], ["[2] ERROR b", "[3] SYS c", "[4] INFO d"])
        self.assertEqual([r.text for r in buf.filtered("moonikotin")], ["[4] INFO d"])
        self.assertEqual([r.text for r in buf.filtered("gkwlgh20")], ["[2] ERROR b"])
        buf.clear()
        self.assertEqual(len(buf), 0)

    def test_system_line(self):
        line = gui_core.system_line("테스트", "WARN")
        self.assertRegex(line, r"^\[\d\d:\d\d:\d\d\] WARN    테스트$")


class ProcessManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "runner.py").write_text(FAKE_RUNNER_SOURCE, encoding="utf-8")
        self.events: queue.Queue = queue.Queue()
        self.logs: list = []
        self.statuses: list = []
        self.exits: list = []
        self.oneshots: list = []

    def tearDown(self):
        try:
            getattr(self, "manager", None) and self.manager.shutdown(timeout=2.0)
        except Exception:
            pass
        self.tmp.cleanup()

    def _emit(self, kind, **payload):
        self.events.put((kind, payload))

    def _drain(self):
        while True:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self.logs.append((payload.get("source"), payload.get("text")))
            elif kind == "status":
                self.statuses.append((payload.get("account"), payload.get("runner")))
            elif kind == "runner_exit":
                self.exits.append(payload)
            elif kind == "oneshot":
                self.oneshots.append(payload)
            else:
                self.logs.append(("event", (kind, payload)))

    def _make_manager(self, restart_delay=0.3):
        self.manager = gui_core.ProcessManager(
            self.root, self._emit, python_exe=sys.executable, restart_delay=restart_delay,
        )
        return self.manager

    def _texts(self):
        return [t for _, t in self.logs]

    def test_streams_unbuffered_logs_and_stops(self):
        mgr = self._make_manager()
        self.assertEqual(mgr.state("moonikotin"), "stopped")
        self.assertTrue(mgr.start_runner("moonikotin"))
        # 중복 시작은 거부
        self.assertFalse(mgr.start_runner("moonikotin"))

        def got_sleeping():
            self._drain()
            return any("fake runner sleeping" in t for t in self._texts())

        self.assertTrue(wait_until(got_sleeping, timeout=6.0), self._texts())
        texts = self._texts()
        self.assertTrue(any("args=--watch --account moonikotin" in t for t in texts), texts)
        self.assertTrue(any("env_unbuffered=1" in t for t in texts), texts)
        self.assertTrue(any("write_through=True" in t for t in texts), texts)  # -u 확인
        self.assertTrue(any("PYTHONUTF8=1" in t for t in texts), texts)
        self.assertIn("한글 로그 줄", texts)  # UTF-8 파이프 디코딩
        self.assertEqual(mgr.state("moonikotin"), "running")
        self.assertTrue(mgr.is_runner_running("moonikotin"))

        # 로그 줄이 프로세스가 살아 있는 동안(수면 중) 먼저 도착해야 한다
        self.assertNotIn("fake runner exiting", " ".join(texts))

        self.assertTrue(mgr.stop_runner("moonikotin", timeout=5.0))
        self.assertTrue(wait_until(lambda: mgr.state("moonikotin") == "stopped"))
        self.assertFalse(mgr.is_runner_running("moonikotin"))
        self.assertTrue(wait_until(lambda: (self._drain(), any(e.get("stopped") for e in self.exits))[1], timeout=3.0), self.exits)
        self.assertTrue(any("중지했습니다" in t for t in self._texts()), self._texts())

    def test_exit_code_2_sets_login_required(self):
        (self.root / "exit_code.txt").write_text("2", encoding="utf-8")
        mgr = self._make_manager()
        mgr.start_runner("gkwlgh20")
        self.assertTrue(wait_until(lambda: mgr.state("gkwlgh20") == "login_required", timeout=6.0))
        self._drain()
        self.assertIn(("gkwlgh20", "login_required"), self.statuses)
        self.assertTrue(any("login_required" in t for t in self._texts()), self._texts())
        self.assertEqual(self.exits[-1]["code"], 2)

    def test_exit_code_3_sets_error(self):
        (self.root / "exit_code.txt").write_text("3", encoding="utf-8")
        mgr = self._make_manager()
        mgr.start_runner("moonikotin")
        self.assertTrue(wait_until(lambda: mgr.state("moonikotin") == "error", timeout=6.0))
        self._drain()
        self.assertTrue(any("코드 3" in t for t in self._texts()), self._texts())

    def test_exit_code_42_auto_restarts(self):
        (self.root / "exit_code.txt").write_text("42", encoding="utf-8")
        mgr = self._make_manager(restart_delay=0.2)
        mgr.start_runner("moonikotin")
        self.assertTrue(wait_until(lambda: mgr.state("moonikotin") == "starting", timeout=6.0))
        self.assertTrue(wait_until(lambda: mgr.state("moonikotin") == "running" and len(self._starts()) >= 2, timeout=6.0), self._texts())

    def _starts(self):
        self._drain()
        return [t for t in self._texts() if "러너 시작" in t]

    def test_oneshot_streams_and_reports(self):
        mgr = self._make_manager()
        code = "print('oneshot line', flush=False); print('oneshot second 줄', flush=False)"
        self.assertTrue(mgr.run_oneshot("t1", [sys.executable, "-u", "-c", code], label="테스트 작업"))

        def finished():
            self._drain()
            return len(self.oneshots) >= 2 and self.oneshots[-1].get("running") is False

        self.assertTrue(wait_until(finished, timeout=6.0), self.oneshots)
        self._drain()
        self.assertEqual(self.oneshots[0]["running"], True)
        self.assertEqual(self.oneshots[-1]["running"], False)
        self.assertEqual(self.oneshots[-1]["rc"], 0)
        texts = self._texts()
        self.assertIn("oneshot line", texts)
        self.assertIn("oneshot second 줄", texts)
        self.assertTrue(any("테스트 작업 완료" in t for t in texts), texts)

    def test_oneshot_nonzero_exit_warns(self):
        mgr = self._make_manager()
        self.assertTrue(mgr.run_oneshot("t2", [sys.executable, "-u", "-c", "import sys; print('boom'); sys.exit(4)"], label="실패 작업"))

        def finished():
            self._drain()
            return len(self.oneshots) >= 2 and self.oneshots[-1].get("running") is False

        self.assertTrue(wait_until(finished, timeout=6.0), self.oneshots)
        self.assertEqual(self.oneshots[-1]["rc"], 4)
        texts = self._texts()
        self.assertTrue(any("실패 작업 종료 (코드 4)" in t for t in texts), texts)

    def test_shutdown_terminates_runners(self):
        mgr = self._make_manager()
        mgr.start_runner("moonikotin")
        mgr.start_runner("gkwlgh20")
        self.assertTrue(wait_until(lambda: len(mgr.running_accounts()) == 2, timeout=5.0))
        start = time.time()
        mgr.shutdown(timeout=3.0)
        self.assertLess(time.time() - start, 5.0)
        self.assertEqual(mgr.running_accounts(), [])
        self.assertFalse(mgr.start_runner("moonikotin"))  # 종료 후에는 새로 시작하지 않음


class ShortcutTests(unittest.TestCase):
    def test_build_shortcut_script(self):
        script = gui_core.build_shortcut_script(
            shortcut_name="네이버 블로그 러너.lnk",
            target_path=r"C:\Python312\pythonw.exe",
            arguments=r'"C:\repo\naver_blog_gui.pyw"',
            working_dir=r"C:\repo",
            desktop_dir=r"C:\Users\gkwlg\Desktop",
        )
        self.assertIn("WScript.Shell", script)
        self.assertIn("$desktop = 'C:\\Users\\gkwlg\\Desktop'", script)
        self.assertIn("'네이버 블로그 러너.lnk'", script)
        self.assertIn("$lnk.TargetPath = 'C:\\Python312\\pythonw.exe'", script)
        self.assertIn("$lnk.Arguments = '\"C:\\repo\\naver_blog_gui.pyw\"'", script)
        self.assertIn("$lnk.WorkingDirectory = 'C:\\repo'", script)
        self.assertIn("$lnk.Save()", script)
        #작은따옴표는 PowerShell 규칙대로 두 번 써서 이스케이프
        script2 = gui_core.build_shortcut_script("O'Brien.lnk", "t", "a", "w")
        self.assertIn("'O''Brien.lnk'", script2)
        self.assertIn("[Environment]::GetFolderPath('Desktop')", script2)

    def test_encode_ps_command_roundtrip(self):
        script = "Write-Output '한글 테스트'"
        enc = gui_core.encode_ps_command(script)
        self.assertEqual(base64.b64decode(enc).decode("utf-16-le"), script)

    def test_create_desktop_shortcut_non_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok, msg = gui_core.create_desktop_shortcut(Path(tmp), platform_name="posix")
            self.assertFalse(ok)
            self.assertIn("Windows", msg)

    def test_create_desktop_shortcut_with_runner(self):
        captured = {}

        def fake_runner(cmd):
            captured["cmd"] = cmd
            return SimpleNamespace(returncode=0, stdout="C:\\Users\\u\\Desktop\\네이버 블로그 러너.lnk\n", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok, msg = gui_core.create_desktop_shortcut(
                root, python_exe=r"C:\Python312\python.exe", platform_name="nt",
                exists=lambda p: p.lower().endswith("pythonw.exe"), runner=fake_runner,
            )
            self.assertTrue(ok, msg)
            self.assertIn("네이버 블로그 러너.lnk", msg)
            cmd = captured["cmd"]
            self.assertEqual(cmd[0], "powershell")
            self.assertIn("-EncodedCommand", cmd)
            script = base64.b64decode(cmd[-1]).decode("utf-16-le")
            self.assertIn("$lnk.TargetPath = 'C:\\Python312\\pythonw.exe'", script)
            self.assertIn(str(root / "naver_blog_gui.pyw"), script)
            self.assertIn(str(root), script)

            # pythonw.exe 가 없으면 python.exe 로 대신
            ok2, _ = gui_core.create_desktop_shortcut(
                root, python_exe=r"C:\Python312\python.exe", platform_name="nt",
                exists=lambda p: False, runner=fake_runner,
            )
            self.assertTrue(ok2)
            script2 = base64.b64decode(captured["cmd"][-1]).decode("utf-16-le")
            self.assertIn("$lnk.TargetPath = 'C:\\Python312\\python.exe'", script2)

    def test_create_desktop_shortcut_failure(self):
        def fake_runner(cmd):
            return SimpleNamespace(returncode=1, stdout="", stderr="boom")

        with tempfile.TemporaryDirectory() as tmp:
            ok, msg = gui_core.create_desktop_shortcut(
                Path(tmp), python_exe=r"C:\Python312\python.exe", platform_name="nt",
                exists=lambda p: False, runner=fake_runner,
            )
            self.assertFalse(ok)
            self.assertIn("boom", msg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
