#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Playwright Sync API asyncio 루프 충돌 회귀 테스트 (브라우저 없이 실행)

    python test_playwright_lifecycle.py

재현한 증상 (2026-12-24 14:45, 지호 님 노트북 gkwlgh20 러너):
    [14:45:15] INFO    [gkwlgh20] 대기 작업 3건 (계정 gkwlgh20 전용)
    [14:45:15] ERROR   [gkwlgh20] 반복 중 오류: Error: It looks like you are using Playwright Sync API inside the asyncio loop.
    Please use the Async API instead.

원인:
- Playwright Sync API 는 sync_playwright().start() 로 연 이벤트 루프를 stop() 하기 전까지
  '실행 중'으로 표시한다. 같은 스레드에서 stop() 없이 start() 를 또 부르면 위 오류가 난다.
- keep_browser_open=True 인데 러너가 직접 띄운 크롬(owns_browser=True, CDP 연결 실패 시)은
  close_browsers() 가 닫지 않고 남겨 두었고, 그 Playwright 인스턴스도 stop() 되지 않았다.
  → 다음 주기(또는 다음에 대기 작업이 생겼을 때) Browser.open() 이 start() 를 다시 부르며 오류.
- 한 주기에 두 계정을 처리할 때(같은 스레드에서 Browser.open() 두 번)도 같은 이유로 실패했다.

여기서는 실제 Playwright API 와 똑같이 'stop() 전에 start() 를 다시 부르면 오류' 를 내는
가짜 Playwright 로 러너의 주기 반복·계정 2개·브랜드 커넥트 링크 발급 흐름을 검증한다.
마지막에는 실제 Playwright 패키지로도 '남아 있던 asyncio loop 표시' 를 복구하는지 확인한다.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import runner  # noqa: E402

ok = 0
fail = 0


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  ✅ {name}")
    else:
        fail += 1
        print(f"  ❌ {name} {detail}")


PLAYWRIGHT_LOOP_ERROR = (
    "It looks like you are using Playwright Sync API inside the asyncio loop.\n"
    "Please use the Async API instead."
)


class FakeError(RuntimeError):
    pass


# ------------------------------------------------------------------ 가짜 Playwright
# 실제 playwright.sync_api 와 같은 규칙: 살아 있는 인스턴스를 stop() 하지 않고 start() 를
# 다시 부르면 'Playwright Sync API inside the asyncio loop' 오류를 낸다.


class FakePage:
    def __init__(self, url="https://blog.naver.com/moonikotin"):
        self.url = url
        self._closed = False
        self.handlers = {}

    def on(self, event, fn):
        self.handlers[event] = fn

    def is_closed(self):
        return self._closed

    def close(self):
        self._closed = True


class FakeContext:
    def __init__(self, url="https://blog.naver.com/moonikotin"):
        self.pages = [FakePage(url)]
        self.closed = False

    def new_page(self):
        page = FakePage("about:blank")
        self.pages.append(page)
        return page

    def close(self):
        self.closed = True
        for page in self.pages:
            page._closed = True


class FakeCDPBrowser:
    def __init__(self, context):
        self.contexts = [context]
        self.closed = False

    def close(self):
        self.closed = True


class FakeChromium:
    def __init__(self, pw):
        self.pw = pw

    def connect_over_cdp(self, url, timeout=0):
        self.pw.hub.connect_urls.append(url)
        if not self.pw.hub.connect_ok(url):
            raise RuntimeError("browser closed")
        context = FakeContext()
        browser = FakeCDPBrowser(context)
        self.pw.cdp_browsers.append((url, browser))
        return browser

    def launch_persistent_context(self, user_data_dir=None, channel=None, headless=False, args=None, viewport=None):
        self.pw.launch_calls.append({"user_data_dir": user_data_dir, "headless": headless})
        context = FakeContext("https://blog.naver.com/gkwlgh20")
        self.pw.launched_contexts.append(context)
        return context


class FakePlaywright:
    def __init__(self, hub):
        self.hub = hub
        self.stopped = False
        self.chromium = FakeChromium(self)
        self.cdp_browsers = []
        self.launched_contexts = []
        self.launch_calls = []

    def stop(self):
        if self.stopped:
            return
        self.stopped = True
        self.hub.stop_calls += 1
        if self.hub.instance is self:
            self.hub.instance = None


class FakeHub:
    def __init__(self, connect_ok=None):
        self.instance = None
        self.start_calls = 0
        self.stop_calls = 0
        self.instances = []
        self.connect_urls = []
        self.connect_ok = connect_ok or (lambda url: True)

    def sync_playwright(self):
        return self

    def start(self):
        if self.instance is not None:
            raise FakeError(PLAYWRIGHT_LOOP_ERROR)
        self.start_calls += 1
        pw = FakePlaywright(self)
        self.instance = pw
        self.instances.append(pw)
        return pw


def install_fake_playwright(hub):
    saved = {k: sys.modules.get(k) for k in ("playwright", "playwright.sync_api")}
    pkg = types.ModuleType("playwright")
    pkg.__path__ = []
    sync = types.ModuleType("playwright.sync_api")
    sync.sync_playwright = hub.sync_playwright
    sys.modules["playwright"] = pkg
    sys.modules["playwright.sync_api"] = sync
    return saved


def restore_modules(saved):
    for key, value in saved.items():
        if value is None:
            sys.modules.pop(key, None)
        else:
            sys.modules[key] = value


PROCESSED: list[str] = []


def fake_process_job(writer, job, path):
    PROCESSED.append(job["id"])
    return {
        "id": job["id"],
        "account": job.get("account"),
        "mode": job.get("mode"),
        "status": "drafted",
        "startedAt": runner.now_iso(),
        "finishedAt": runner.now_iso(),
        "warnings": [],
    }


class Env:
    """run_once 를 임시 폴더 + 가짜 Playwright 로 돌리는 시험 환경."""

    def __init__(self, hub: FakeHub, cfg_overrides: dict | None = None):
        self.hub = hub
        self.root = Path(tempfile.mkdtemp(prefix=".pwlife-", dir=str(runner.ROOT)))
        self.pending = self.root / "pending"
        self.pending.mkdir()
        self.done = self.root / "done"
        self.failed = self.root / "failed"
        self.results = self.root / "results"
        self.logs = self.root / "logs"
        self.logs.mkdir()
        self.cfg = runner.load_config()
        self.cfg.update(
            {
                "account_ports": {"moonikotin": 9222, "gkwlgh20": 9224},
                "account_profiles": {
                    "moonikotin": str(self.root / "prof-moonikotin"),
                    "gkwlgh20": str(self.root / "prof-gkwlgh20"),
                },
                "chrome_debug_url": "http://127.0.0.1:9222",
                "keep_browser_open": True,
                "write_lock_yield_seconds": 0,
            }
        )
        if cfg_overrides:
            self.cfg.update(cfg_overrides)
        self.orig = None
        self.saved = None

    def __enter__(self):
        self.orig = (
            runner.PENDING, runner.DONE, runner.FAILED, runner.RESULTS,
            runner.LOGS, runner.WRITE_LOCK, runner.process_job,
        )
        runner.PENDING = self.pending
        runner.DONE = self.done
        runner.FAILED = self.failed
        runner.RESULTS = self.results
        runner.LOGS = self.logs
        runner.WRITE_LOCK = self.logs / ".runner_write.lock"
        runner.process_job = fake_process_job
        runner._shared_pws.clear()
        runner._kept_browsers.clear()
        self.saved = install_fake_playwright(self.hub)
        return self

    def __exit__(self, *exc):
        runner.release_write_lock()
        runner.stop_shared_playwright()
        runner._shared_pws.clear()
        runner._kept_browsers.clear()
        (
            runner.PENDING, runner.DONE, runner.FAILED, runner.RESULTS,
            runner.LOGS, runner.WRITE_LOCK, runner.process_job,
        ) = self.orig
        restore_modules(self.saved)
        shutil.rmtree(self.root, ignore_errors=True)

    def add_job(self, job_id: str, account: str = "moonikotin", **extra):
        job = {
            "id": job_id,
            "account": account,
            "mode": "draft",
            "title": "t",
            "body": [{"type": "p", "text": "본문"}],
        }
        job.update(extra)
        (self.pending / f"{job_id}.json").write_text(
            json.dumps(job, ensure_ascii=False), encoding="utf-8"
        )

    def run(self):
        return runner.run_once(self.cfg, dry_run=False, use_git=False)


# ------------------------------------------------------------------ 1. 가짜 Playwright 자체 점검

print("가짜 Playwright 는 실제와 같이 stop() 전에 두 번째 start() 를 부르면 오류")
_hub = FakeHub()
_hub.sync_playwright().start()
try:
    _hub.sync_playwright().start()
    check("stop 전 재시작 → asyncio loop 오류", False)
except FakeError as _exc:
    check("stop 전 재시작 → asyncio loop 오류", "Playwright Sync API inside the asyncio loop" in str(_exc), _exc)
_hub.instance.stop()
_pw_again = _hub.sync_playwright().start()
check("stop 뒤에는 다시 시작 가능", isinstance(_pw_again, FakePlaywright))
_pw_again.stop()

# ------------------------------------------------------------------ 2. CDP 연결(일반) 주기 반복

print("CDP 연결(일반) — 같은 프로세스에서 주기 2번, 매번 깨끗하게")
hub = FakeHub()
with Env(hub) as env:
    env.add_job("m1")
    PROCESSED.clear()
    code1 = env.run()
    check("1주기 성공", code1 == 0 and PROCESSED == ["m1"], (code1, PROCESSED))
    check("1주기 뒤 Playwright 정지", hub.instance is None and hub.stop_calls == 1, (hub.instance, hub.stop_calls))
    env.add_job("m2")
    code2 = env.run()
    check("2주기 성공 (같은 스레드에서 두 번째 start 없음)", code2 == 0 and PROCESSED == ["m1", "m2"], (code2, PROCESSED))
    check("2주기 시작·정지 횟수", hub.start_calls == 2 and hub.stop_calls == 2, (hub.start_calls, hub.stop_calls))
    pw_last = hub.instances[-1]
    check("CDP 연결은 닫힘", bool(pw_last.cdp_browsers) and all(b.closed for _, b in pw_last.cdp_browsers),
          pw_last.cdp_browsers)
    check("CDP 모드에서는 크롬을 띄우지 않음", not pw_last.launch_calls, pw_last.launch_calls)
    check("다음 주기에 열어 둘 크롬 없음", not runner._kept_browsers, runner._kept_browsers)

# ------------------------------------------------------------------ 3. 2026-12-24 오류 재현 경로

print("CDP 실패 → 직접 띄운 크롬(keep_browser_open)을 다음 주기에도 재사용 — 2026-12-24 오류 경로")
hub = FakeHub(connect_ok=lambda url: False)
with Env(hub) as env:
    env.add_job("g1", account="gkwlgh20")
    PROCESSED.clear()
    code1 = env.run()
    check("1주기: 크롬 직접 띄워 임시저장 성공", code1 == 0 and PROCESSED == ["g1"], (code1, PROCESSED))
    pw1 = hub.instances[0]
    check("1주기: CDP 실패 후 새 크롬 창 띄움", len(pw1.launch_calls) == 1, pw1.launch_calls)
    check("1주기 뒤 Playwright 살아 있음 (열어 둔 크롬 때문)", hub.instance is pw1 and hub.stop_calls == 0,
          (hub.instance, hub.stop_calls))
    check("열어 둔 크롬 보관됨", "http://127.0.0.1:9224" in runner._kept_browsers, list(runner._kept_browsers))
    # 이 상태에서 예전 코드처럼 start() 를 다시 부르면 실제와 같은 오류가 나는지 확인
    try:
        hub.sync_playwright().start()
        _second_start_error = ""
    except FakeError as exc:
        _second_start_error = str(exc)
    check("열어 둔 채 다시 start() 하면 실제와 같은 오류 메시지",
          "Playwright Sync API inside the asyncio loop" in _second_start_error, _second_start_error)

    env.add_job("g2", account="gkwlgh20")
    code2 = env.run()
    check("2주기: 오류 없이 이어서 임시저장", code2 == 0 and PROCESSED == ["g1", "g2"], (code2, PROCESSED))
    check("2주기: Playwright 를 새로 start() 하지 않음", hub.start_calls == 1, hub.start_calls)
    check("2주기: 열어 둔 크롬을 그대로 다시 씀", len(pw1.launch_calls) == 1, pw1.launch_calls)
    check("2주기: 여전히 열어 둔 크롬 보관", "http://127.0.0.1:9224" in runner._kept_browsers)

    kept = runner._kept_browsers.pop("http://127.0.0.1:9224")
    kept.close()
    runner._stop_playwright_if_idle()
    check("열어 둔 크롬을 닫으면 Playwright 정리", hub.instance is None and hub.stop_calls == 1,
          (hub.instance, hub.stop_calls))

# ------------------------------------------------------------------ 4. 사용자가 열어 둔 크롬 창을 닫았을 때

print("열어 둔 크롬을 사용자가 닫았을 때 — 죽었으면 정리하고 새로 연다")
hub = FakeHub(connect_ok=lambda url: False)
with Env(hub) as env:
    env.add_job("g1", account="gkwlgh20")
    PROCESSED.clear()
    env.run()
    kept = runner._kept_browsers["http://127.0.0.1:9224"]
    kept.context.close()  # 사용자가 크롬 창을 닫음
    env.add_job("g2", account="gkwlgh20")
    code2 = env.run()
    check("죽은 크롬 대신 새로 열어 이어서 처리", code2 == 0 and PROCESSED == ["g1", "g2"], (code2, PROCESSED))
    check("새 Playwright 로 다시 시작", hub.start_calls == 2 and hub.instance is hub.instances[-1],
          (hub.start_calls, hub.instance))
    check("새 크롬을 다시 띄움", len(hub.instances[-1].launch_calls) == 1, hub.instances[-1].launch_calls)

# ------------------------------------------------------------------ 5. 한 주기에 두 계정

print("한 주기에 두 계정(moonikotin·gkwlgh20) — Playwright 인스턴스는 하나만")
hub = FakeHub()
with Env(hub) as env:
    env.add_job("m1", account="moonikotin")
    env.add_job("g1", account="gkwlgh20")
    PROCESSED.clear()
    code = env.run()
    check("두 계정 모두 처리", code == 0 and sorted(PROCESSED) == ["g1", "m1"], (code, PROCESSED))
    check("Playwright 는 한 번만 start()", hub.start_calls == 1, hub.start_calls)
    check("두 크롬(9222·9224)에 같은 인스턴스로 연결",
          set(hub.connect_urls) == {"http://127.0.0.1:9222", "http://127.0.0.1:9224"}, hub.connect_urls)
    check("주기 끝나면 Playwright 정지", hub.instance is None and hub.stop_calls == 1,
          (hub.instance, hub.stop_calls))

# ------------------------------------------------------------------ 6. keep_browser_open=False

print("keep_browser_open=False 이면 직접 띄운 크롬도 주기 끝에 닫고 Playwright 정지")
hub = FakeHub(connect_ok=lambda url: False)
with Env(hub, {"keep_browser_open": False}) as env:
    env.add_job("g1", account="gkwlgh20")
    PROCESSED.clear()
    code = env.run()
    pw1 = hub.instances[0]
    check("처리 성공", code == 0 and PROCESSED == ["g1"], (code, PROCESSED))
    check("크롬·Playwright 모두 정리",
          pw1.launched_contexts[0].closed and hub.instance is None and hub.stop_calls == 1,
          (pw1.launched_contexts[0].closed, hub.instance, hub.stop_calls))
    check("보관하는 크롬 없음", not runner._kept_browsers, runner._kept_browsers)
    env.add_job("g2", account="gkwlgh20")
    code2 = env.run()
    check("다음 주기도 새 Playwright 로 정상", code2 == 0 and hub.start_calls == 2, (code2, hub.start_calls))

# ------------------------------------------------------------------ 7. gkwlgh20 → moonikotin(9222) 제휴 링크 발급

print("gkwlgh20 글 제휴 링크 — moonikotin(9222) 크롬에서 같은 Playwright 인스턴스로 발급")
import brand_connect as bc  # noqa: E402

hub = FakeHub()
with Env(hub) as env:
    pw = runner.shared_playwright()
    orig_issue_tab = bc._issue_in_tab
    issued = []

    def _fake_issue_in_tab(tab, account, spec, logf):
        issued.append({"account": account, "query": spec.get("query"), "tab": tab})
        return {
            "status": "ok",
            "url": "https://naver.me/PwTest1",
            "source": "issued",
            "account": account,
            "message": "ok",
            "steps": [],
        }

    bc._issue_in_tab = _fake_issue_in_tab
    try:
        spec = {
            "query": "프로젝트슬립 양털부츠양말 수면양말",
            "product_name": "프로젝트슬립 양털부츠양말 수면양말",
            "product_url": "https://brand.naver.com/projectsleep/products/6021807432",
        }
        res = bc.issue_affiliate_link("gkwlgh20", spec, env.cfg, page=None, log_fn=lambda *a, **k: None, pw=None)
        check("pw=None 이어도 발급 성공", res.get("status") == "ok" and res.get("url") == "https://naver.me/PwTest1", res)
        check("발급 계정은 moonikotin(9222)", res.get("account") == "moonikotin"
              and "http://127.0.0.1:9222" in hub.connect_urls, (res.get("account"), hub.connect_urls))
        check("러너의 공유 Playwright 를 빌려 씀 (start 추가 없음)", hub.start_calls == 1, hub.start_calls)
        check("빌려 쓴 인스턴스는 stop 하지 않음", hub.instance is pw and hub.stop_calls == 0,
              (hub.instance, hub.stop_calls))
        check("임시 탭·CDP 연결은 닫음",
              bool(issued) and issued[0]["tab"].is_closed() and bool(pw.cdp_browsers) and pw.cdp_browsers[-1][1].closed,
              issued)

        res2 = bc.issue_affiliate_link("gkwlgh20", spec, env.cfg, page=None, log_fn=lambda *a, **k: None, pw=pw)
        check("pw 를 직접 넘겨도 같은 인스턴스 사용 (start 추가 없음)",
              res2.get("status") == "ok" and hub.start_calls == 1, (res2, hub.start_calls))
    finally:
        bc._issue_in_tab = orig_issue_tab

    runner.stop_shared_playwright()
    check("정리 후 Playwright 닫힘", hub.instance is None and hub.stop_calls == 1, (hub.instance, hub.stop_calls))

# ------------------------------------------------------------------ 8. 실제 Playwright 로 stale loop 복구 확인

print("실제 Playwright — 다른 코드가 남긴 asyncio loop 표시가 있어도 공유 인스턴스가 시작된다")
try:
    from playwright.sync_api import sync_playwright as _real_sync_playwright
except Exception as _exc:  # playwright 미설치 환경
    print(f"  (건너뜀: playwright 없음 — {_exc})")
else:
    runner._shared_pws.clear()
    runner._kept_browsers.clear()
    try:
        stale = _real_sync_playwright().start()  # stop() 하지 않고 남긴 이전 인스턴스
        try:
            pw_shared = runner.shared_playwright()
            check("실제 Playwright: stale loop 표시를 지우고 공유 인스턴스 시작",
                  pw_shared is not None and pw_shared is not stale)
            runner.stop_shared_playwright()
            check("실제 Playwright: 공유 인스턴스 정리", runner._shared_pws == {}, runner._shared_pws)
        finally:
            stale.stop()
    except Exception as _exc:
        check("실제 Playwright stale loop 복구", False, f"{type(_exc).__name__}: {_exc}")

print(f"\n통과 {ok} / 실패 {fail}")
sys.exit(1 if fail else 0)
