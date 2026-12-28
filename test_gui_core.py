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

    def test_brand_search_default_queries(self):
        self.assertEqual(gui_core.BRAND_CONNECT_TAB_LABEL, "🛍️ 브랜드 커넥트")
        self.assertEqual(gui_core.BRAND_SEARCH_SCRIPT, "search_bc.py")
        self.assertEqual(gui_core.BRAND_SEARCH_REPORT_REL, "reports/brand_connect_search.json")
        self.assertEqual(
            gui_core.BRAND_CONNECT_DEFAULT_QUERIES,
            ("채칼가위", "5중날 채칼가위", "해피콜 채칼가위"),
        )
        self.assertEqual(
            gui_core.brand_queries_text(), "채칼가위, 5중날 채칼가위, 해피콜 채칼가위"
        )
        self.assertEqual(gui_core.brand_queries_text(["사과", "배"]), "사과, 배")
        # 입력 칸 문자열 → 키워드 목록 (공백 정리 · 중복 제거 · 순서 유지 · 빈 값이면 기본값)
        self.assertEqual(gui_core.parse_brand_queries(" 채칼가위 , 5중날  채칼가위 , 채칼가위 "), ["채칼가위", "5중날 채칼가위"])
        self.assertEqual(gui_core.parse_brand_queries("사과\n배，귤"), ["사과", "배", "귤"])
        self.assertEqual(gui_core.parse_brand_queries(""), list(gui_core.BRAND_CONNECT_DEFAULT_QUERIES))
        self.assertEqual(gui_core.parse_brand_queries(" , ,"), list(gui_core.BRAND_CONNECT_DEFAULT_QUERIES))

    def test_brand_search_command(self):
        cmd = gui_core.build_brand_search_command(
            sys.executable, Path("/tmp/repo"), ["채칼가위", "해피콜 채칼가위"],
        )
        self.assertEqual(cmd[0], sys.executable)
        self.assertEqual(cmd[1], "-u")
        self.assertTrue(cmd[2].endswith("search_bc.py"))
        self.assertEqual(cmd[3], "--queries")
        self.assertEqual(cmd[4], "채칼가위,해피콜 채칼가위")
        self.assertEqual(cmd[5:], [
            "--limit", "15", "--wait-cdp", "60", "--lock-wait", "300",
        ])
        auto = gui_core.build_brand_search_command(
            sys.executable, Path("/tmp/repo"), None, limit=5, wait_cdp=20, lock_wait=100, account="moonikotin",
        )
        self.assertEqual(auto[4], "채칼가위,5중날 채칼가위,해피콜 채칼가위")
        self.assertEqual(auto[5:], [
            "--limit", "5", "--account", "moonikotin", "--wait-cdp", "20", "--lock-wait", "100",
        ])
        no_wait = gui_core.build_brand_search_command(
            sys.executable, Path("/tmp/repo"), ["사과"], limit=None, wait_cdp=0, lock_wait=None,
        )
        self.assertEqual(no_wait[3:], ["--queries", "사과"])

    def test_brand_search_report_rows_and_summary(self):
        self.assertEqual(gui_core.brand_search_rows(None), [])
        self.assertIn("아직 키워드 검색 결과가 없습니다", gui_core.brand_search_summary(None))
        report = {
            "schema_version": 1,
            "updated_at": "2026-12-28T21:05:00+09:00",
            "updated_at_label": "2026-12-28 21:05",
            "account": "moonikotin",
            "space_id": "1018265485397984",
            "status": "ok",
            "message": "",
            "queries": ["채칼가위", "해피콜 채칼가위"],
            "results": {
                "채칼가위": {
                    "query": "채칼가위", "status": "ok", "count": 2, "error": "",
                    "search_url": "https://brandconnect.naver.com/1018265485397984/affiliate/products/search?query=x",
                    "items": [
                        {"rank": 1, "name": "5중날 만능 채칼가위", "store": "와이에스씨티", "price": 11900,
                         "commission_rate": 10.0, "commission_extra": "추가 3%", "expected_revenue": 1190},
                        {"name": "이지쿠킹 채칼가위", "store": "", "price": None,
                         "commission_rate": 8.0, "commission_extra": "", "expected_revenue": 0},
                    ],
                },
                "해피콜 채칼가위": {
                    "query": "해피콜 채칼가위", "status": "login_required", "count": 0, "items": [],
                    "error": "로그인 필요",
                },
            },
        }
        rows = gui_core.brand_search_rows(report)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], ("1", "채칼가위", "5중날 만능 채칼가위", "와이에스씨티", "11,900원", "10% (추가 3%)", "1,190원"))
        self.assertEqual(rows[1], ("2", "채칼가위", "이지쿠킹 채칼가위", "-", "-", "8%", "0원"))
        summary = gui_core.brand_search_summary(report)
        self.assertIn("최근 검색 2026-12-28 21:05", summary)
        self.assertIn("moonikotin", summary)
        self.assertIn("총 2개 상품", summary)
        self.assertIn("채칼가위 2개", summary)
        self.assertIn("해피콜 채칼가위 로그인 필요", summary)
        # results 가 목록(list) 형식이어도 읽는다
        listed = dict(report)
        listed["results"] = [
            {"query": "사과", "status": "empty", "count": 0, "items": [], "error": "검색 결과가 없습니다."},
        ]
        self.assertEqual(gui_core.brand_search_rows(listed), [])
        self.assertIn("사과 0개", gui_core.brand_search_summary(listed))

    def test_brand_search_report_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(gui_core.brand_search_signature(tmp))
            self.assertIsNone(gui_core.load_brand_search_report(tmp))
            path = gui_core.brand_search_report_path(tmp)
            self.assertEqual(path, Path(tmp) / "reports" / "brand_connect_search.json")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                "queries": ["채칼가위"],
                "results": {"채칼가위": {"query": "채칼가위", "status": "ok", "count": 1, "items": [
                    {"name": "채칼가위", "store": "A", "price": 1000, "commission_rate": 5, "expected_revenue": 50},
                ]}},
            }, ensure_ascii=False), encoding="utf-8")
            sig1 = gui_core.brand_search_signature(tmp)
            self.assertIsNotNone(sig1)
            loaded = gui_core.load_brand_search_report(tmp)
            self.assertEqual(len(gui_core.brand_search_rows(loaded)), 1)
            # 깨진 JSON 이면 None
            path.write_text("{broken", encoding="utf-8")
            self.assertIsNone(gui_core.load_brand_search_report(tmp))
            self.assertNotEqual(gui_core.brand_search_signature(tmp), sig1)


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


def make_youtube_tree(base: Path) -> Path:
    """가짜 youtube-uploader 폴더를 만든다 (youtube_runner.py + config.json + jobs/*)."""
    yt = Path(base) / "youtube-uploader"
    (yt / "jobs" / "pending").mkdir(parents=True, exist_ok=True)
    (yt / "jobs" / "done").mkdir(parents=True, exist_ok=True)
    (yt / "jobs" / "failed").mkdir(parents=True, exist_ok=True)
    (yt / "jobs" / "results").mkdir(parents=True, exist_ok=True)
    (yt / "youtube_runner.py").write_text("# fake youtube runner\n", encoding="utf-8")
    (yt / "config.json").write_text(json.dumps({
        "chrome_debug_url": "http://127.0.0.1:9226",
        "studio_url": "https://studio.youtube.com",
        "chrome_profile_dir": r"%LOCALAPPDATA%\YouTubeUploader\chrome_youtube_profile",
        "git_enabled": True,
    }), encoding="utf-8")
    make_job(yt / "jobs" / "pending" / "2026-12-24-ep03-mirror-guest-v2.json", {
        "id": "2026-12-24-ep03-mirror-guest-v2",
        "title": "거울 속 붉은 눈 악령의 반전 #Shorts",
        "visibility": "public",
        "expected_channel_contains": ["마음대로원하는대로"],
    }, mtime=2000)
    make_job(yt / "jobs" / "pending" / "2026-12-25-ep04-red-light-v1.json", {
        "id": "2026-12-25-ep04-red-light-v1",
        "title": "EP.04 붉은 신호등",
        "visibility": "unlisted",
        "expected_channel_contains": "방울이",
    }, mtime=1000)
    broken = yt / "jobs" / "pending" / "broken.json"
    broken.write_text("{oops", encoding="utf-8")
    os.utime(broken, (500, 500))
    (yt / "jobs" / "pending" / "notes.txt").write_text("무시", encoding="utf-8")
    (yt / "jobs" / "pending" / ".hidden.json").write_text("{}", encoding="utf-8")
    make_job(yt / "jobs" / "done" / "2026-12-23-ep02-v1.json", {"id": "2026-12-23-ep02-v1"})
    make_job(yt / "jobs" / "failed" / "2026-12-24-ep03-mirror-guest-v2.json", {
        "id": "2026-12-24-ep03-mirror-guest-v2",
    })
    make_job(yt / "jobs" / "results" / "2026-12-24-ep03-mirror-guest-v2.json", {
        "id": "2026-12-24-ep03-mirror-guest-v2",
        "status": "failed",
        "title": "거울 속 붉은 눈 악령의 반전 #Shorts",
        "channel": {"name": "마음대로원하는대로"},
        "guard": {"channel": {"channel": "마음대로원하는대로"}},
        "url": "",
        "error": "UploadError: 업로드 창(ytcp-uploads-dialog)이 열리지 않았습니다.",
        "finishedAt": "2026-12-24T22:29:56+09:00",
    }, mtime=3000)
    make_job(yt / "jobs" / "results" / "2026-12-23-ep02-v1.json", {
        "id": "2026-12-23-ep02-v1",
        "status": "uploaded",
        "title": "EP.02 막차",
        "channel": {"name": "마음대로원하는대로"},
        "url": "https://youtu.be/abcdefghijk",
        "error": "",
        "finishedAt": "2026-12-23T20:00:00+09:00",
    }, mtime=1500)
    make_job(yt / "jobs" / "results" / "2026-12-22-ep01-aborted.json", {
        "id": "2026-12-22-ep01-aborted",
        "status": "aborted_channel",
        "title": "EP.01 달밤 고양이",
        "guard": {"channel": {"ok": False, "channel": "준브레드0610"}},
        "error": "현재 활성 채널이 기대 채널과 다릅니다.",
        "finishedAt": "2026-12-22T18:00:00+09:00",
    }, mtime=500)
    (yt / "jobs" / "results" / "2026-12-24-ep03-mirror-guest-v2-failed.png").write_bytes(b"png")
    return yt


class YoutubeCoreTests(unittest.TestCase):
    def test_gui_config_roundtrip_merge_and_broken(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(gui_core.load_gui_config(root), {})
            self.assertTrue(gui_core.save_gui_config(root, {"youtube_dir": r"D:\work\youtube-uploader"}))
            self.assertEqual(gui_core.load_gui_config(root)["youtube_dir"], r"D:\work\youtube-uploader")
            # 합쳐서 저장 (기존 키 유지)
            self.assertTrue(gui_core.save_gui_config(root, {"other": 1}))
            data = gui_core.load_gui_config(root)
            self.assertEqual(data["youtube_dir"], r"D:\work\youtube-uploader")
            self.assertEqual(data["other"], 1)
            # 깨진 파일은 빈 dict 로 버틴다
            (root / "gui_config.json").write_text("{broken", encoding="utf-8")
            self.assertEqual(gui_core.load_gui_config(root), {})

    def test_is_youtube_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(gui_core.is_youtube_dir(Path(tmp) / "none"))
            self.assertFalse(gui_core.is_youtube_dir(Path(tmp)))
            self.assertFalse(gui_core.is_youtube_dir(""))
            self.assertFalse(gui_core.is_youtube_dir(None))
            yt = make_youtube_tree(tmp)
            self.assertTrue(gui_core.is_youtube_dir(yt))
            # jobs 폴더만 있어도 인정하되, youtube_runner.py 도 없고 jobs 도 없으면 거부
            only_jobs = Path(tmp) / "other"
            (only_jobs / "jobs").mkdir(parents=True)
            self.assertTrue(gui_core.is_youtube_dir(only_jobs))

    def test_detect_youtube_dir_saved_auto_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "naver-blog-runner"
            root.mkdir()
            # 아무것도 없으면 형제 ../youtube-uploader 를 기본값으로 (missing)
            path, source = gui_core.detect_youtube_dir(root, {})
            self.assertEqual(source, "missing")
            self.assertEqual(path, tmp_path / "youtube-uploader")
            # 형제 폴더가 생기면 자동 탐색
            yt = make_youtube_tree(tmp_path)
            path, source = gui_core.detect_youtube_dir(root, {})
            self.assertEqual((path, source), (yt, "auto"))
            # gui_config 에 저장된 경로가 있으면 그걸 우선
            other = tmp_path / "elsewhere" / "yt"
            other.mkdir(parents=True)
            (other / "youtube_runner.py").write_text("#", encoding="utf-8")
            path, source = gui_core.detect_youtube_dir(root, {"youtube_dir": str(other)})
            self.assertEqual((path, source), (other, "saved"))
            # 저장된 경로가 사라졌으면 자동 탐색으로 되돌아간다
            path, source = gui_core.detect_youtube_dir(root, {"youtube_dir": str(tmp_path / "gone")})
            self.assertEqual((path, source), (yt, "auto"))
            # 상대 경로 저장(루트 기준)도 지원
            path, source = gui_core.detect_youtube_dir(root, {"youtube_dir": "../youtube-uploader"})
            self.assertEqual(source, "saved")
            self.assertEqual(path.resolve(), yt.resolve())
            self.assertEqual(gui_core.resolve_youtube_dir(root, {}), yt)

    def test_read_youtube_config_and_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            yt = make_youtube_tree(tmp)
            cfg = gui_core.read_youtube_config(yt)
            self.assertEqual(cfg["chrome_debug_url"], "http://127.0.0.1:9226")
            self.assertEqual(gui_core.youtube_port(yt, cfg), 9226)
            self.assertEqual(gui_core.youtube_port(yt), 9226)
            # 설정이 없거나 깨져도 기본 포트 9226
            self.assertEqual(gui_core.youtube_port(Path(tmp) / "nothing"), 9226)
            self.assertEqual(gui_core.youtube_port(None, {}), 9226)
            (yt / "config.json").write_text("{broken", encoding="utf-8")
            self.assertEqual(gui_core.youtube_port(yt), 9226)
            (yt / "config.json").write_text(json.dumps({"chrome_debug_url": "http://127.0.0.1:9333"}), encoding="utf-8")
            self.assertEqual(gui_core.youtube_port(yt), 9333)
            cfg2 = gui_core.read_youtube_config(yt)
            self.assertEqual(cfg2["studio_url"], "https://studio.youtube.com")
            self.assertIn("YouTubeUploader", cfg2["chrome_profile_dir"])

    def test_youtube_profile_dir_expands_localappdata(self):
        env = {"LOCALAPPDATA": r"C:\Users\gkwlg\AppData\Local"}
        self.assertEqual(
            gui_core.youtube_profile_dir({}, env),
            r"C:\Users\gkwlg\AppData\Local\YouTubeUploader\chrome_youtube_profile",
        )
        self.assertEqual(gui_core.youtube_profile_dir({"chrome_profile_dir": r"D:\yt-profile"}, env), r"D:\yt-profile")

    def test_collect_youtube_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            yt = make_youtube_tree(tmp)
            view = gui_core.collect_youtube_jobs(yt)
            # pending: 정상 2 + 깨진 파일 1 (txt/hidden 제외), 최신 mtime 순
            self.assertEqual(len(view.pending), 3)
            self.assertEqual(view.pending[0].filename, "2026-12-24-ep03-mirror-guest-v2.json")
            self.assertEqual(view.pending[0].title, "거울 속 붉은 눈 악령의 반전 #Shorts")
            self.assertEqual(view.pending[0].expected_channel, "마음대로원하는대로")
            self.assertEqual(view.pending[0].visibility_label, "공개")
            self.assertTrue(view.pending[0].ok)
            second = view.pending[1]
            self.assertEqual(second.expected_channel, "방울이")
            self.assertEqual(second.visibility_label, "일부공개")
            broken = view.pending[2]
            self.assertFalse(broken.ok)
            self.assertEqual(broken.title, "(JSON 읽기 실패)")
            self.assertEqual(len(view.errors), 1)
            self.assertEqual((view.done_count, view.failed_count), (1, 1))
            # results: finishedAt 기준 내림차순, png 는 읽지 않는다
            self.assertEqual(len(view.results), 3)
            ids = [r.job_id for r in view.results]
            self.assertEqual(ids[0], "2026-12-24-ep03-mirror-guest-v2")
            failed = view.results[0]
            self.assertEqual((failed.status, failed.status_label), ("failed", "실패"))
            self.assertEqual(failed.channel_name, "마음대로원하는대로")
            self.assertIn("UploadError", failed.error)
            uploaded = view.results[1]
            self.assertEqual((uploaded.status, uploaded.status_label), ("uploaded", "업로드 완료"))
            self.assertEqual(uploaded.url, "https://youtu.be/abcdefghijk")
            aborted = view.results[2]
            self.assertEqual((aborted.status, aborted.status_label), ("aborted_channel", "채널 불일치 중단"))
            self.assertEqual(aborted.channel_name, "준브레드0610")
            self.assertIs(view.latest, view.results[0])
            # max_results 제한
            self.assertEqual(len(gui_core.collect_youtube_jobs(yt, max_results=1).results), 1)

    def test_collect_youtube_jobs_missing_and_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            view = gui_core.collect_youtube_jobs(Path(tmp) / "nope")
            self.assertEqual((view.pending, view.results, view.done_count, view.failed_count), ([], [], 0, 0))
            self.assertTrue(view.errors)
            self.assertIsNone(view.latest)
            empty = Path(tmp) / "empty"
            (empty / "jobs" / "pending").mkdir(parents=True)
            (empty / "jobs" / "results").mkdir(parents=True)
            view2 = gui_core.collect_youtube_jobs(empty)
            self.assertEqual((view2.pending, view2.results, view2.errors, view2.latest), ([], [], [], None))
            self.assertEqual(gui_core.collect_youtube_jobs(None).errors[0], "youtube-uploader 폴더가 지정되지 않았습니다.")

    def test_youtube_helpers_labels(self):
        self.assertEqual(gui_core.youtube_visibility_label("public"), "공개")
        self.assertEqual(gui_core.youtube_visibility_label("UNLISTED"), "일부공개")
        self.assertEqual(gui_core.youtube_visibility_label("private"), "비공개")
        self.assertEqual(gui_core.youtube_visibility_label(""), "-")
        self.assertEqual(gui_core.youtube_result_label("uploaded")[1], "업로드 완료")
        self.assertEqual(gui_core.youtube_result_label("ok")[0], "uploaded")
        self.assertEqual(gui_core.youtube_result_label("weird")[1], "weird")

    def test_youtube_signature_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            yt = make_youtube_tree(tmp)
            sig1 = gui_core.youtube_signature(yt)
            self.assertEqual(sig1, gui_core.youtube_signature(yt))
            make_job(yt / "jobs" / "pending" / "new.json", {"id": "new", "title": "새 작업"})
            self.assertNotEqual(sig1, gui_core.youtube_signature(yt))
            self.assertEqual(gui_core.youtube_signature(Path(tmp) / "missing"), ())
            self.assertEqual(gui_core.youtube_signature(None), ())

    def test_youtube_commands(self):
        yt = Path("/tmp/youtube-uploader")
        up = gui_core.build_youtube_upload_command(sys.executable, yt)
        self.assertEqual(up[0], sys.executable)
        self.assertEqual(up[1], "-u")
        self.assertEqual(up[2], str(yt / "youtube_runner.py"))
        self.assertEqual(up[3:], [])
        chk = gui_core.build_youtube_check_command(sys.executable, yt)
        self.assertEqual(chk[3:], ["--check"])
        pull = gui_core.build_youtube_git_pull_command(sys.executable)
        self.assertEqual(pull[1], "-u")
        self.assertEqual(pull[2], "-c")
        self.assertIn("import youtube_runner", pull[3])
        self.assertIn("git_pull", pull[3])

    def test_open_youtube_chrome_uses_bat_on_windows(self):
        launched = {}

        def fake_popen(cmd, **kw):
            launched["cmd"] = cmd
            launched["kw"] = kw
            return SimpleNamespace(pid=1)

        with tempfile.TemporaryDirectory() as tmp:
            yt = make_youtube_tree(tmp)
            bat = yt / "start_chrome_youtube.bat"
            bat.write_text("@echo off\n", encoding="utf-8")
            ok, msg = gui_core.open_youtube_chrome(
                yt, popen=fake_popen, platform_name="nt",
                exists=lambda p: p == str(bat), cdp_checker=lambda port: False,
            )
            self.assertTrue(ok, msg)
            self.assertEqual(launched["cmd"], ["cmd", "/c", str(bat)])
            self.assertEqual(launched["kw"]["cwd"], str(yt))
            self.assertIn("creationflags", launched["kw"])
            # 이미 실행 중이면 띄우지 않는다
            ok2, msg2 = gui_core.open_youtube_chrome(
                yt, popen=lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not launch")),
                platform_name="nt", exists=lambda p: True, cdp_checker=lambda port: True,
            )
            self.assertTrue(ok2)
            self.assertIn("이미 실행 중", msg2)

    def test_open_youtube_chrome_direct_fallback(self):
        launched = {}

        def fake_popen(cmd, **kw):
            launched["cmd"] = cmd
            launched["kw"] = kw
            return SimpleNamespace(pid=1)

        with tempfile.TemporaryDirectory() as tmp:
            yt = make_youtube_tree(tmp)
            profile = Path(tmp) / "yt-profile"
            cfg = {
                "chrome_debug_url": "http://127.0.0.1:9299",
                "studio_url": "https://studio.youtube.com",
                "chrome_profile_dir": str(profile),
            }
            ok, msg = gui_core.open_youtube_chrome(
                yt, cfg, env={"ProgramFiles": str(Path(tmp) / "pf")}, popen=fake_popen, platform_name="posix",
                exists=lambda p: p.endswith("chrome.exe"), cdp_checker=lambda port: False,
            )
            self.assertTrue(ok, msg)
            self.assertTrue(profile.exists())
            self.assertIn("--remote-debugging-port=9299", launched["cmd"])
            self.assertIn(f"--user-data-dir={profile}", launched["cmd"])
            self.assertEqual(launched["cmd"][-1], "https://studio.youtube.com")
            self.assertIn("start_new_session", launched["kw"])
            # 크롬이 없으면 실패 메시지
            ok2, msg2 = gui_core.open_youtube_chrome(
                yt, cfg, popen=fake_popen, platform_name="posix", exists=lambda p: False, cdp_checker=lambda port: False,
            )
            self.assertFalse(ok2)
            self.assertIn("Chrome", msg2)
            # 폴더가 없으면 실패 메시지
            ok3, msg3 = gui_core.open_youtube_chrome(
                Path(tmp) / "missing", popen=fake_popen, cdp_checker=lambda port: False,
            )
            self.assertFalse(ok3)
            self.assertIn("youtube-uploader", msg3)

    def test_open_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            called = []
            ok, msg = gui_core.open_folder(tmp, runner=lambda p: called.append(p))
            self.assertTrue(ok, msg)
            self.assertEqual(called, [tmp])
            ok2, msg2 = gui_core.open_folder(tmp, runner=lambda p: called.append(p), platform_name="nt")
            self.assertTrue(ok2, msg2)
            ok3, msg3 = gui_core.open_folder(Path(tmp) / "nope", runner=lambda p: called.append(p))
            self.assertFalse(ok3)
            self.assertIn("찾을 수 없습니다", msg3)
            ok4, msg4 = gui_core.open_folder(None)
            self.assertFalse(ok4)


class ProcessManagerYoutubeTests(unittest.TestCase):
    """유튜브용 cwd 지정 run_oneshot · stop_oneshot 검증."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.yt_dir = self.root / "youtube-uploader"
        self.yt_dir.mkdir()
        self.events: queue.Queue = queue.Queue()
        self.logs: list = []
        self.oneshots: list = []
        self.manager = None

    def tearDown(self):
        try:
            if self.manager:
                self.manager.shutdown(timeout=2.0)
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
            elif kind == "oneshot":
                self.oneshots.append(payload)

    def _texts(self):
        return [t for _, t in self.logs]

    def _make(self):
        self.manager = gui_core.ProcessManager(self.root, self._emit, python_exe=sys.executable)
        return self.manager

    def test_oneshot_runs_in_custom_cwd_with_utf8_and_source(self):
        mgr = self._make()
        code = (
            "import os, sys; print('cwd=' + os.getcwd(), flush=False); "
            "print('utf8=' + str(os.environ.get('PYTHONUTF8')), flush=False); "
            "print('한글 유튜브 로그', flush=False)"
        )
        self.assertTrue(mgr.run_oneshot(
            "yt_check", [sys.executable, "-u", "-c", code], label="유튜브 확인",
            source=gui_core.SOURCE_YOUTUBE, cwd=self.yt_dir,
        ))
        self.assertTrue(wait_until(
            lambda: (self._drain(), len(self.oneshots) >= 2 and self.oneshots[-1].get("running") is False)[1],
            timeout=6.0,
        ), self.oneshots)
        self._drain()
        self.assertTrue(all(src == gui_core.SOURCE_YOUTUBE for src, _ in self.logs), self.logs)
        texts = self._texts()
        self.assertTrue(any("cwd=" + str(self.yt_dir) in t for t in texts), texts)
        self.assertTrue(any("utf8=1" in t for t in texts), texts)
        self.assertIn("한글 유튜브 로그", texts)
        self.assertIn("유튜브 확인 완료", " | ".join(texts))
        self.assertEqual(self.oneshots[-1]["rc"], 0)

    def test_stop_oneshot_terminates_and_logs_stopped(self):
        mgr = self._make()
        code = "import time; print('yt sleeping', flush=False); time.sleep(60)"
        self.assertTrue(mgr.run_oneshot(
            "yt_upload", [sys.executable, "-u", "-c", code], label="유튜브 업로드",
            source=gui_core.SOURCE_YOUTUBE, cwd=self.yt_dir,
        ))
        self.assertTrue(wait_until(lambda: (self._drain(), any("yt sleeping" in t for t in self._texts()))[1], timeout=6.0))
        self.assertTrue(mgr.is_oneshot_running("yt_upload"))
        start = time.time()
        self.assertTrue(mgr.stop_oneshot("yt_upload", timeout=5.0))
        self.assertLess(time.time() - start, 6.0)
        self.assertTrue(wait_until(
            lambda: (self._drain(), len(self.oneshots) >= 2 and self.oneshots[-1].get("running") is False)[1],
            timeout=6.0,
        ), self.oneshots)
        self._drain()
        self.assertTrue(any("유튜브 업로드 작업을 중지했습니다" in t for t in self._texts()), self._texts())
        self.assertFalse(mgr.is_oneshot_running("yt_upload"))
        # 이미 끝난 작업은 다시 중지해도 False
        self.assertFalse(mgr.stop_oneshot("yt_upload"))


class YoutubeProfileCoreTests(unittest.TestCase):
    """9226(maum · 마음대로원하는대로) / 9228(jjaljom · 짤좀봐) / 9230(hasine · 하씨네 장터) 프로필 인식·명령·크롬 열기."""

    def test_youtube_profiles_defaults_without_channels_map(self):
        profiles = gui_core.youtube_profiles(Path("/tmp/nothing-here"), {})
        self.assertEqual([p["key"] for p in profiles], ["maum", "jjaljom", "hasine"])
        self.assertEqual(profiles[0]["port"], 9226)
        self.assertEqual(profiles[1]["port"], 9228)
        self.assertEqual(profiles[2]["port"], 9230)
        self.assertTrue(profiles[0]["is_default"])
        self.assertFalse(profiles[1]["is_default"])
        self.assertFalse(profiles[2]["is_default"])
        self.assertEqual(profiles[0]["label"], "마음대로원하는대로")
        self.assertEqual(profiles[1]["label"], "짤좀봐")
        self.assertEqual(profiles[2]["label"], "하씨네 장터")
        self.assertEqual(profiles[1]["start_chrome_bat"], "start_chrome_jjaljom.bat")
        self.assertIn("chrome_youtube_jjaljom_profile", profiles[1]["chrome_profile_dir"])
        self.assertEqual(profiles[1]["expected_channel"], "짤좀봐")
        self.assertEqual(profiles[1]["account_hint"], "gkwlgh2024@gmail.com")
        self.assertEqual(profiles[2]["start_chrome_bat"], "start_chrome_hasine.bat")
        self.assertIn("chrome_youtube_hasine_profile", profiles[2]["chrome_profile_dir"])
        self.assertEqual(profiles[2]["expected_channel"], "하씨네")
        self.assertEqual(profiles[2]["account_hint"], "gkwlgh0513@gmail.com")
        self.assertIs(gui_core.youtube_default_profile(profiles)["key"], "maum")
        self.assertEqual(gui_core.youtube_alt_profile(profiles)["key"], "jjaljom")
        self.assertEqual(gui_core.youtube_hasine_profile(profiles)["key"], "hasine")

    def test_youtube_profiles_legacy_top_level_values_apply_to_default(self):
        cfg = {
            "chrome_debug_url": "http://127.0.0.1:9333",
            "chrome_profile_dir": r"D:\yt-profile",
        }
        profiles = gui_core.youtube_profiles(None, cfg)
        self.assertEqual(profiles[0]["port"], 9333)
        self.assertEqual(profiles[0]["chrome_profile_dir"], r"D:\yt-profile")
        self.assertEqual(profiles[1]["port"], 9228)

    def test_youtube_profiles_reads_channels_from_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            yt = make_youtube_tree(tmp)
            cfg_path = yt / "config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["default_profile"] = "maum"
            cfg["channels"] = {
                "maum": {
                    "label": "마음대로원하는대로", "port": 9226,
                    "chrome_debug_url": "http://127.0.0.1:9226",
                    "chrome_profile_dir": r"%LOCALAPPDATA%\YouTubeUploader\chrome_youtube_profile",
                    "start_chrome_bat": "start_chrome_youtube.bat",
                    "account_email_hint": "futurelinkha@gmail.com",
                    "expected_channel": ["마음대로원하는대로"],
                },
                "jjaljom": {
                    "label": "짤좀봐", "port": 9228,
                    "chrome_debug_url": "http://127.0.0.1:9228",
                    "chrome_profile_dir": r"%LOCALAPPDATA%\YouTubeUploader\chrome_youtube_jjaljom_profile",
                    "start_chrome_bat": "start_chrome_jjaljom.bat",
                    "account_email_hint": "gkwlgh2024@gmail.com",
                    "expected_channel": ["짤좀봐"],
                },
            }
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
            ycfg = gui_core.read_youtube_config(yt)
            profiles = gui_core.youtube_profiles(yt, ycfg)
            self.assertEqual(len(profiles), 3)
            self.assertEqual(profiles[0]["port"], 9226)
            self.assertEqual(profiles[1]["port"], 9228)
            self.assertEqual(profiles[1]["debug_url"], "http://127.0.0.1:9228")
            self.assertEqual(profiles[1]["expected_channel"], "짤좀봐")
            self.assertEqual(profiles[1]["config"]["chrome_debug_url"], "http://127.0.0.1:9228")
            self.assertEqual(profiles[2]["port"], 9230)
            self.assertEqual(profiles[2]["debug_url"], "http://127.0.0.1:9230")
            self.assertEqual(profiles[2]["expected_channel"], "하씨네")
            self.assertEqual(profiles[2]["start_chrome_bat"], "start_chrome_hasine.bat")

    def test_youtube_commands_profile_flags(self):
        yt = Path("/tmp/youtube-uploader")
        base = [sys.executable, "-u", str(yt / "youtube_runner.py")]
        self.assertEqual(gui_core.build_youtube_upload_command(sys.executable, yt), base)
        self.assertEqual(gui_core.build_youtube_upload_command(sys.executable, yt, "maum"), base)
        self.assertEqual(gui_core.build_youtube_upload_command(sys.executable, yt, "jjaljom"), base + ["--profile", "jjaljom"])
        self.assertEqual(gui_core.build_youtube_check_command(sys.executable, yt), base + ["--check"])
        self.assertEqual(
            gui_core.build_youtube_check_command(sys.executable, yt, "jjaljom"),
            base + ["--profile", "jjaljom", "--check"],
        )
        alt = gui_core.youtube_alt_profile(gui_core.youtube_profiles(yt, {}))
        self.assertEqual(
            gui_core.build_youtube_upload_command(sys.executable, yt, alt), base + ["--profile", "jjaljom"],
        )
        default = gui_core.youtube_default_profile(gui_core.youtube_profiles(yt, {}))
        self.assertEqual(gui_core.build_youtube_upload_command(sys.executable, yt, default), base)
        hasine = gui_core.youtube_hasine_profile(gui_core.youtube_profiles(yt, {}))
        self.assertEqual(
            gui_core.build_youtube_upload_command(sys.executable, yt, hasine), base + ["--profile", "hasine"],
        )
        self.assertEqual(
            gui_core.build_youtube_check_command(sys.executable, yt, hasine),
            base + ["--profile", "hasine", "--check"],
        )

    def test_open_youtube_chrome_profile_uses_jjaljom_bat_and_port(self):
        launched = {}

        def fake_popen(cmd, **kw):
            launched["cmd"] = cmd
            launched["kw"] = kw
            return SimpleNamespace(pid=1)

        with tempfile.TemporaryDirectory() as tmp:
            yt = make_youtube_tree(tmp)
            bat = yt / "start_chrome_jjaljom.bat"
            bat.write_text("@echo off\n", encoding="utf-8")
            alt = gui_core.youtube_alt_profile(gui_core.youtube_profiles(yt, gui_core.read_youtube_config(yt)))
            ports = []
            ok, msg = gui_core.open_youtube_chrome(
                yt, popen=fake_popen, platform_name="nt",
                exists=lambda p: p == str(bat),
                cdp_checker=lambda port: (ports.append(port) or False),
                profile=alt,
            )
            self.assertTrue(ok, msg)
            self.assertEqual(ports, [9228])
            self.assertEqual(launched["cmd"], ["cmd", "/c", str(bat)])
            self.assertIn("CDP 9228", msg)
            self.assertIn("start_chrome_jjaljom.bat", msg)
            # 이미 실행 중이면 9228 확인 후 띄우지 않는다
            ok2, msg2 = gui_core.open_youtube_chrome(
                yt, popen=lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not launch")),
                platform_name="nt", exists=lambda p: True, cdp_checker=lambda port: port == 9228,
                profile=alt,
            )
            self.assertTrue(ok2)
            self.assertIn("9228", msg2)
            self.assertIn("이미 실행 중", msg2)

    def test_open_youtube_chrome_profile_by_string_key(self):
        launched = {}

        def fake_popen(cmd, **kw):
            launched["cmd"] = cmd
            return SimpleNamespace(pid=1)

        with tempfile.TemporaryDirectory() as tmp:
            yt = make_youtube_tree(tmp)
            bat = yt / "start_chrome_jjaljom.bat"
            bat.write_text("@echo off\n", encoding="utf-8")
            ok, msg = gui_core.open_youtube_chrome(
                yt, popen=fake_popen, platform_name="nt",
                exists=lambda p: p == str(bat), cdp_checker=lambda port: False,
                profile="jjaljom",
            )
            self.assertTrue(ok, msg)
            self.assertEqual(launched["cmd"], ["cmd", "/c", str(bat)])
            ok_bad, msg_bad = gui_core.open_youtube_chrome(
                yt, popen=fake_popen, platform_name="nt", exists=lambda p: True, profile="nope",
            )
            self.assertFalse(ok_bad)
            self.assertIn("알 수 없는", msg_bad)

    def test_open_youtube_chrome_profile_uses_hasine_bat_and_port(self):
        launched = {}

        def fake_popen(cmd, **kw):
            launched["cmd"] = cmd
            return SimpleNamespace(pid=1)

        with tempfile.TemporaryDirectory() as tmp:
            yt = make_youtube_tree(tmp)
            bat = yt / "start_chrome_hasine.bat"
            bat.write_text("@echo off\n", encoding="utf-8")
            hasine = gui_core.youtube_hasine_profile(gui_core.youtube_profiles(yt, gui_core.read_youtube_config(yt)))
            ports = []
            ok, msg = gui_core.open_youtube_chrome(
                yt, popen=fake_popen, platform_name="nt",
                exists=lambda p: p == str(bat),
                cdp_checker=lambda port: (ports.append(port) or False),
                profile=hasine,
            )
            self.assertTrue(ok, msg)
            self.assertEqual(ports, [9230])
            self.assertEqual(launched["cmd"], ["cmd", "/c", str(bat)])
            self.assertIn("CDP 9230", msg)
            self.assertIn("start_chrome_hasine.bat", msg)
            self.assertIn("하씨네 장터", msg)

    def test_collect_youtube_jobs_profile_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            yt = make_youtube_tree(tmp)
            make_job(yt / "jobs" / "pending" / "2026-12-25-lightning-zigzag-30s.json", {
                "id": "2026-12-25-lightning-zigzag-30s",
                "title": "번개 지그재그",
                "visibility": "public",
                "profile": "jjaljom",
                "cdp_port": 9228,
                "expected_channel_contains": ["짤좀봐"],
            }, mtime=9000)
            make_job(yt / "jobs" / "results" / "lightning.json", {
                "id": "lightning", "status": "uploaded", "title": "번개 지그재그",
                "profile": "jjaljom", "channel": {"name": "짤좀봐"},
                "url": "https://youtu.be/zzzzzzzzzzz",
                "finishedAt": "2026-12-25T00:30:00+09:00",
            }, mtime=9500)
            view = gui_core.collect_youtube_jobs(yt)
            by_name = {e.filename: e for e in view.pending}
            self.assertEqual(by_name["2026-12-25-lightning-zigzag-30s.json"].profile, "jjaljom")
            # 프로필이 없는 기존 작업은 기본(maum)
            self.assertEqual(by_name["2026-12-24-ep03-mirror-guest-v2.json"].profile, "maum")
            self.assertEqual(view.results[0].job_id, "lightning")
            self.assertEqual(view.results[0].profile, "jjaljom")
            self.assertEqual(view.results[1].profile, "")

    def test_youtube_job_profile_key(self):
        self.assertEqual(gui_core.youtube_job_profile_key({"profile": "jjaljom"}), "jjaljom")
        self.assertEqual(gui_core.youtube_job_profile_key({"profile": "default"}), "maum")
        self.assertEqual(gui_core.youtube_job_profile_key({"cdp_port": 9228}), "jjaljom")
        self.assertEqual(gui_core.youtube_job_profile_key({"cdp_port": 9226}), "maum")
        self.assertEqual(gui_core.youtube_job_profile_key({}), "maum")

if __name__ == "__main__":
    unittest.main(verbosity=2)
