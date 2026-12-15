#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
네이버 블로그 자동 발행 러너 (미니 PC용)

- 미니 PC에 이미 로그인된 크롬(원격 디버깅 포트 9222)에 붙어서 동작합니다.
  그래서 네이버 로그인·캡차를 이 프로그램이 다시 통과할 필요가 없습니다.
- 저장소의 jobs/pending/*.json 을 읽어 제목·본문·이미지·태그를 넣고
  작업 JSON 의 "mode" 에 따라 임시저장(draft) 또는 발행(publish) 합니다.
- 처리한 작업은 jobs/done/ 으로 옮기고 결과를 jobs/results/ 에 남긴 뒤 git push 합니다.

사용법
    python runner.py                 # 대기 작업을 한 번 처리하고 종료
    python runner.py --watch         # 주기적으로 git pull 하며 계속 대기
    python runner.py --check         # 크롬 연결·로그인 상태만 확인
    python runner.py --list          # 대기 작업 목록만 출력
    python runner.py --once --no-git # git 없이 로컬 폴더만으로 시험

계정별 동시 실행 (러너 2개를 같이 켜둘 때)
    python runner.py --watch --account moonikotin   # moonikotin 작업만 (기본 9222 크롬)
    python runner.py --watch --account gkwlgh20     # gkwlgh20 작업만 (9224 크롬)

    --account 를 주면 jobs/pending/ 에서 그 계정 작업만 골라 처리하고,
    다른 계정 작업 파일은 읽지도 옮기지도 않습니다. 크롬은 config.json 의
    account_ports[계정] 포트로 붙고(없으면 chrome_debug_url), 크롬을 직접 띄워야
    할 때는 account_profiles[계정] 프로필을 씁니다. 두 러너가 같은 저장소에서
    git 을 동시에 만지지 않도록 .runner_git.lock 파일 잠금으로 직렬화합니다.

주의
    기본값은 임시저장입니다. 작업 JSON 에 "mode": "publish" 라고 적어야 실제 발행됩니다.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import random
import re
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
JOBS = ROOT / "jobs"
PENDING = JOBS / "pending"
DONE = JOBS / "done"
FAILED = JOBS / "failed"
RESULTS = JOBS / "results"
ASSETS = JOBS / "assets"
LOGS = ROOT / "logs"

# 러너를 계정별로 2개 이상 동시에 켜도 git 작업이 겹치지 않게 하는 파일 잠금
GIT_LOCK = ROOT / ".runner_git.lock"
GIT_LOCK_STALE_SECONDS = 300   # 이보다 오래된 잠금 파일은 죽은 프로세스가 남긴 것으로 보고 회수
GIT_LOCK_WAIT_SECONDS = 150    # 잠금을 기다리는 최대 시간 (넘으면 경고 후 그냥 진행)

LOG_TAG = ""                   # --account 로 실행하면 로그 줄 앞에 계정 이름을 붙인다

DEFAULT_CONFIG = {
    "chrome_debug_url": "http://127.0.0.1:9222",
    "profile_dir": "",              # 크롬을 직접 띄울 때만 사용 (비워두면 자동)
    "default_blog_id": "moonikotin",
    "typing_delay_ms": 22,          # 글자 사이 지연
    "action_delay_ms": 350,         # 클릭 사이 지연
    "image_wait_ms": 6000,          # 이미지 업로드 대기
    "publish_wait_ms": 2500,        # 발행 후 대기
    "poll_seconds": 60,             # --watch 주기
    "keep_browser_open": True,
    "headless_when_launching": False,
    "git_enabled": True,
}


# ---------------------------------------------------------------- 로그 / 유틸

def log(msg: str, level: str = "INFO") -> None:
    tag = f"[{LOG_TAG}] " if LOG_TAG else ""
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {level:<7} {tag}{msg}"
    print(line, flush=True)
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        with open(LOGS / "runner.log", "a", encoding="utf-8") as fp:
            fp.write(f"{datetime.now().isoformat(timespec='seconds')} {level} {msg}\n")
    except OSError:
        pass


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    path = ROOT / "config.json"
    if path.exists():
        try:
            cfg.update(json.loads(path.read_text(encoding="utf-8")))
        except json.JSONDecodeError as exc:
            log(f"config.json 을 읽지 못했습니다({exc}). 기본값으로 진행합니다.", "WARN")
    if not cfg.get("profile_dir"):
        if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
            cfg["profile_dir"] = str(Path(os.environ["LOCALAPPDATA"]) / "NaverBlogRunner" / "chrome-profile")
        else:
            cfg["profile_dir"] = str(Path.home() / ".naver-blog-runner" / "chrome-profile")
    return cfg


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def sleep_ms(ms: int) -> None:
    time.sleep(max(0, ms) / 1000.0)


# ---------------------------------------------------------------- git

def run_git(args: list[str], timeout: int = 120) -> tuple[int, str]:
    try:
        out = subprocess.run(
            ["git", *args], cwd=str(ROOT), capture_output=True, text=True, timeout=timeout
        )
        text = (out.stdout or "") + (out.stderr or "")
        return out.returncode, text.strip()
    except FileNotFoundError:
        return 127, "git 이 설치되어 있지 않습니다."
    except subprocess.TimeoutExpired:
        return 124, "git 명령이 시간 초과됐습니다."


@contextlib.contextmanager
def git_lock(wait_s: float = GIT_LOCK_WAIT_SECONDS, stale_s: float = GIT_LOCK_STALE_SECONDS):
    """여러 러너가 같은 저장소에서 git 을 동시에 만지지 않도록 파일 잠금을 건다.

    .runner_git.lock 파일을 O_CREAT|O_EXCL 로 원자적으로 만든다(Windows 에서도 동작).
    이미 있으면 상대 러너가 git 작업 중이라는 뜻이라 잠깐 기다렸다 다시 시도하고,
    너무 오래된(stale_s, 기본 5분) 잠금 파일은 죽은 프로세스가 남긴 것으로 보고 회수한다.
    wait_s 안에 잠금을 못 잡으면 경고만 남기고 잠금 없이 진행한다(영원히 멈추지 않게).
    """
    acquired = False
    started = time.time()
    while True:
        try:
            fd = os.open(str(GIT_LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = time.time() - GIT_LOCK.stat().st_mtime
            except OSError:
                age = 0.0
            if age > stale_s:
                log(f"오래된 git lock 회수 ({int(age)}초 경과): {GIT_LOCK.name}", "WARN")
                try:
                    GIT_LOCK.unlink()
                except OSError:
                    pass
                continue
            if time.time() - started > wait_s:
                log("git lock 대기 시간 초과 — 다른 러너와 겹칠 수 있지만 진행합니다.", "WARN")
                break
            time.sleep(random.uniform(0.4, 1.5))
            continue
        except OSError as exc:
            log(f"git lock 을 만들지 못했습니다({exc}). 잠금 없이 진행합니다.", "WARN")
            break
        try:
            os.write(fd, f"{os.getpid()} {now_iso()}\n".encode("utf-8"))
        except OSError:
            pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        acquired = True
        break
    try:
        yield acquired
    finally:
        if acquired:
            try:
                GIT_LOCK.unlink()
            except OSError:
                pass


def git_pull() -> None:
    """다른 러너와 겹치지 않게 잠금을 잡고 pull 한다."""
    with git_lock():
        _git_pull()


def git_commit_push(message: str) -> None:
    """결과 파일을 커밋·푸시한다. 러너 2개가 동시에 돌아도 index.lock 이 겹치지 않게 잠금을 쓴다."""
    with git_lock():
        _git_commit_push(message)


def _git_pull() -> None:
    run_git(["rebase", "--abort"])
    run_git(["merge", "--abort"])
    code, text = run_git(["pull", "--rebase", "--autostash"])
    if code == 0:
        log("git pull 완료" + (f" ({text.splitlines()[0]})" if text else ""))
        return
    log(f"git pull 충돌 감지 — 원격 최신 상태로 복구합니다: {text.splitlines()[-1] if text else code}", "WARN")
    run_git(["rebase", "--abort"])
    run_git(["merge", "--abort"])
    f_code, _ = run_git(["fetch", "origin"])
    if f_code == 0:
        r_code, _ = run_git(["reset", "--hard", "origin/main"])
        if r_code == 0:
            log("origin/main 으로 복구 완료")
            return
    log("원격 복구 실패 — 로컬 작업으로 진행합니다.", "WARN")


def _git_commit_push(message: str) -> None:
    run_git(["add", "-A"])
    code, text = run_git(["commit", "-m", message])
    if code != 0 and "nothing to commit" not in text:
        log(f"git commit 실패: {text.splitlines()[-1] if text else code}", "WARN")
        return
    code, text = run_git(["push"])
    if code == 0:
        log("git push 완료")
    else:
        log(
            "git push 실패 — 결과 파일은 jobs/results/ 에 남아 있습니다. "
            f"미니 PC에서 GitHub 로그인(gh auth login)을 한 번 해두면 해결됩니다. ({text.splitlines()[-1] if text else code})",
            "WARN",
        )


# ---------------------------------------------------------------- 작업 파일

def load_jobs() -> list[Path]:
    if not PENDING.exists():
        return []
    jobs = sorted(p for p in PENDING.glob("*.json") if p.is_file())
    return jobs


def job_account(job: dict) -> str:
    """작업이 어느 계정(블로그 아이디) 일인지. account 우선, 없으면 blog_id."""
    return str(job.get("account") or job.get("blog_id") or "").strip()


def filter_jobs_by_account(jobs: list[Path], account: str) -> list[Path]:
    """--account 가 지정되면 그 계정 작업만 남긴다. 다른 계정 작업 파일은 건드리지 않는다."""
    account = (account or "").strip()
    if not account:
        return list(jobs)
    picked: list[Path] = []
    for path in jobs:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = None
        if isinstance(data, dict):
            if job_account(data) == account:
                picked.append(path)
            continue
        # 읽을 수 없는 파일은 이름에 계정이 들어 있을 때만 내가 가져간다.
        if account in path.name:
            picked.append(path)
    return picked


def account_debug_url(account: str, cfg: dict) -> str:
    """계정별 크롬 CDP 주소. account_ports 에 있으면 그 포트, 없으면 chrome_debug_url."""
    ports = cfg.get("account_ports") or {}
    account = (account or "").strip()
    if account:
        try:
            port = int(ports.get(account) or 0)
        except (TypeError, ValueError):
            port = 0
        if port > 0:
            return f"http://127.0.0.1:{port}"
    return str(cfg.get("chrome_debug_url") or DEFAULT_CONFIG["chrome_debug_url"])


def account_profile_dir(account: str, cfg: dict) -> str:
    """계정별 크롬 프로필. 지정이 없으면 기본 profile_dir 을 쓴다."""
    profiles = cfg.get("account_profiles") or {}
    raw = str(profiles.get((account or "").strip()) or "").strip()
    if not raw:
        return str(cfg.get("profile_dir") or "")
    expanded = os.path.expandvars(os.path.expanduser(raw))
    # %LOCALAPPDATA% 같은 환경변수가 풀리지 않은 채 남으면 기본 프로필로 되돌린다.
    if "%" in expanded:
        return str(cfg.get("profile_dir") or "")
    return expanded


def read_job(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("작업 JSON 은 객체여야 합니다.")
    data.setdefault("id", path.stem)
    data.setdefault("account", data.get("blog_id") or "")
    data.setdefault("mode", "draft")
    data.setdefault("category", "")
    data.setdefault("tags", [])
    data.setdefault("body", [])
    if data["mode"] not in ("draft", "publish", "publish_current", "clear_drafts"):
        raise ValueError(f'mode 는 "draft", "publish", "publish_current", "clear_drafts" 여야 합니다. (지금: {data["mode"]})')
    return data


def normalize_blocks(job: dict) -> list[dict]:
    """본문을 블록 리스트로 정규화한다. 문자열만 있는 배열도 받아준다."""
    blocks: list[dict] = []
    for raw in job.get("body") or []:
        if isinstance(raw, str):
            blocks.append({"type": "p", "text": raw})
            continue
        if not isinstance(raw, dict):
            continue
        t = (raw.get("type") or "p").lower()
        if t in ("p", "para", "text", "paragraph"):
            blocks.append({"type": "p", "text": str(raw.get("text", ""))})
        elif t in ("h", "h2", "subtitle", "heading"):
            blocks.append({"type": "h", "text": str(raw.get("text", ""))})
        elif t in ("quote", "q"):
            blocks.append({"type": "quote", "text": str(raw.get("text", ""))})
        elif t in ("sticker", "emo", "emoticon"):
            blocks.append({"type": "sticker", "index": int(raw.get("index", 0))})
        elif t in ("list", "ol", "ul"):
            items = raw.get("items") or []
            blocks.append({"type": "list", "items": [str(i) for i in items]})
        elif t in ("table",):
            rows = raw.get("rows") or []
            blocks.append({"type": "table", "rows": [[str(c) for c in r] for r in rows]})
        elif t in ("image", "img", "photo"):
            files = raw.get("files") or ([raw["file"]] if raw.get("file") else [])
            blocks.append({"type": "image", "files": [str(f) for f in files]})
        else:
            blocks.append({"type": "p", "text": str(raw.get("text", ""))})
    return blocks


def resolve_asset(rel: str) -> Path:
    p = Path(rel)
    if p.is_absolute():
        return p
    for base in (ROOT, JOBS, ASSETS):
        cand = base / rel
        if cand.exists():
            return cand
    return JOBS / rel


# ---------------------------------------------------------------- 브라우저

class Browser:
    """기존 크롬에 CDP 로 붙는다. 실패하면 설치된 크롬을 직접 띄운다."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._pw = None
        self.browser = None
        self.context = None
        self.page = None
        self.owns_browser = False  # 내가 띄운 크롬만 닫는다

    def open(self, debug_url: str | None = None, profile_dir: str | None = None) -> "Browser":
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise SystemExit(
                "playwright 가 설치되어 있지 않습니다. 먼저 실행해 주세요:\n"
                "    python -m pip install -r requirements.txt"
            )

        self._pw = sync_playwright().start()
        try:
            url = debug_url or self.cfg["chrome_debug_url"]
            pdir = profile_dir or self.cfg["profile_dir"]
            try:
                self.browser = self._pw.chromium.connect_over_cdp(url, timeout=15000)
                self.context = self.browser.contexts[0] if self.browser.contexts else self.browser.new_context()
                log(f"크롬에 연결했습니다 (CDP {url})")
            except Exception as exc:
                log(f"CDP 연결 실패({type(exc).__name__}). 크롬을 직접 띄웁니다.", "WARN")
                self.context = self._pw.chromium.launch_persistent_context(
                    user_data_dir=pdir,
                    channel="chrome",
                    headless=bool(self.cfg.get("headless_when_launching")),
                    args=["--start-maximized"],
                    viewport=None,
                )
                self.browser = None
                self.owns_browser = True
                log("새 크롬 창을 띄웠습니다. 이 창에서 네이버에 한 번 로그인해 두세요.")

            self.page = self._pick_page()
            return self
        except Exception:
            self.close()
            raise

    def _pick_page(self):
        pages = [p for p in self.context.pages if not p.is_closed()]
        for p in pages:
            if p.url.startswith("http") and "naver.com" in p.url:
                return p
        if pages:
            return pages[0]
        return self.context.new_page()

    def close(self) -> None:
        # 미니 PC의 크롬에 붙은 경우(CDP)에는 그 창을 닫지 않는다.
        if self.owns_browser:
            try:
                if self.context is not None:
                    self.context.close()
            except Exception:
                pass
            try:
                if self.browser is not None:
                    self.browser.close()
            except Exception:
                pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass


# ---------------------------------------------------------------- 네이버 에디터

LOGIN_HOSTS = ("nid.naver.com", "nidlogin.naver.com")

TITLE_SELECTORS = [
    ".se-documentTitle .se-text-paragraph",
    ".se-title-text .se-text-paragraph",
    ".se-documentTitle",
    ".se-title-text",
    "[data-placeholder='제목']",
]
BODY_SELECTORS = [
    ".se-component.se-text .se-text-paragraph",
    ".se-component-content .se-text-paragraph",
    ".se-text-paragraph",
]
IMAGE_BUTTON_SELECTORS = [
    "[data-name='image'] button",
    ".se-toolbar-item-image button",
    ".se-image-toolbar-button",
    "button[class*='image']",
]
QUOTE_BUTTON_SELECTORS = [
    "[data-name='quote'] button",
    ".se-toolbar-item-quote button",
    "button[class*='quote']",
]
TABLE_BUTTON_SELECTORS = [
    "[data-name='table'] button",
    ".se-toolbar-item-table button",
    "button[class*='table']",
]
STICKER_BUTTON_SELECTORS = [
    "[data-name='sticker'] button",
    ".se-toolbar-item-sticker button",
    "button[class*='sticker']",
]
STICKER_ITEM_SELECTORS = [
    ".se-sidebar-element button",
    ".se-panel-tab-content button",
    ".se-sticker-list button",
    ".se-sticker-item button",
    "[class*='sticker'] li button",
    ".se-sidebar-element img",
    ".se-panel-tab-content img",
    ".se-sticker-list img",
    ".se-sticker-item img",
    "[class*='sticker'] li img",
]


class LoginRequired(RuntimeError):
    pass


class NaverWriter:
    def __init__(self, page, cfg: dict):
        self.page = page
        self.cfg = cfg
        self.typed = self.cfg.get("typing_delay_ms", 22) / 1000.0
        self.gap = self.cfg.get("action_delay_ms", 350)
        self.page.on("dialog", self._on_dialog)

    # -- helpers ---------------------------------------------------------
    def _on_dialog(self, dialog):
        # 네이버 에디터는 저장/발행 확인을 alert / confirm 으로 띄우는 경우가 있다.
        try:
            log(f"대화상자 처리: {dialog.message[:60]}")
            dialog.accept()
        except Exception:
            pass

    def _wait(self, ms: int) -> None:
        sleep_ms(ms)

    def _first(self, frame, selectors):
        for sel in selectors:
            try:
                el = frame.query_selector(sel)
            except Exception:
                el = None
            if el:
                return el
        return None

    def _first_visible(self, frame, selectors):
        for sel in selectors:
            try:
                for el in frame.query_selector_all(sel):
                    try:
                        if el.is_visible():
                            return el
                    except Exception:
                        continue
            except Exception:
                continue
        return None

    def _editor_frame(self, timeout_s: float = 25.0):
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            if any(h in self.page.url for h in LOGIN_HOSTS):
                raise LoginRequired("네이버 로그인 화면으로 넘어갔습니다.")
            for frame in self.page.frames:
                try:
                    if frame.query_selector(".se-title-text, .se-documentTitle, .se-component"):
                        return frame
                except Exception:
                    continue
            sleep_ms(400)
        return None

    # -- open ------------------------------------------------------------
    def open_write_page(self, blog_id: str):
        candidates = [
            f"https://blog.naver.com/{blog_id}/postwrite",
            f"https://blog.naver.com/PostWriteForm.naver?blogId={blog_id}&Redirect=Write",
        ]
        last_error = None
        for url in candidates:
            try:
                log(f"글쓰기 페이지를 엽니다: {url}")
                self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
                self._wait(int(self.gap * 4))
                frame = self._editor_frame()
                if frame:
                    log("에디터를 찾았습니다.")
                    self._dismiss_draft_restore_popup(frame)
                    return frame
                last_error = f"에디터를 찾지 못했습니다. ({self.page.url})"
            except LoginRequired:
                raise
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
        raise RuntimeError(f"글쓰기 페이지를 열지 못했습니다. {last_error}")

    def _dismiss_draft_restore_popup(self, frame) -> None:
        """'작성 중인 글이 있습니다' 이어쓰기 팝업이 뜨면 자동으로 취소를 누른다."""
        self._wait(700)
        for sel in (
            ".se-popup-alert-confirm .se-popup-button-cancel",
            ".se-popup-button-cancel",
        ):
            btn = self._first_visible(frame, [sel])
            if btn:
                try:
                    btn.click()
                    log("기존 작성 중 글 불러오기 팝업을 '취소' 처리했습니다.")
                    self._wait(400)
                    return
                except Exception:
                    pass
        try:
            txt = frame.get_by_text("작성 중인 글이 있습니다", exact=False)
            if txt.count() and txt.first.is_visible():
                cancel_btn = frame.get_by_role("button", name="취소", exact=True)
                if cancel_btn.count():
                    cancel_btn.first.click()
                    log("기존 작성 중 글 불러오기 팝업을 '취소' 처리했습니다.")
                    self._wait(400)
        except Exception:
            pass

    # -- typing ----------------------------------------------------------
    def _human_type(self, text: str) -> None:
        i = 0
        n = len(text)
        base = max(12, int(self.typed * 1000))
        while i < n:
            step = random.randint(2, 5)
            chunk = text[i : i + step]
            delay_ms = random.randint(max(10, int(base * 0.6)), int(base * 1.9))
            self.page.keyboard.type(chunk, delay=delay_ms)
            i += step
            if random.random() < 0.15:
                sleep_ms(random.randint(40, 140))

    def _focus_title(self, frame):
        el = self._first_visible(frame, TITLE_SELECTORS)
        if not el:
            raise RuntimeError("제목 입력칸을 찾지 못했습니다.")
        el.click()
        self._wait(self.gap)

    def _focus_body(self, frame):
        els = []
        for sel in BODY_SELECTORS:
            try:
                els = [e for e in frame.query_selector_all(sel) if e.is_visible()]
            except Exception:
                els = []
            if els:
                break
        if not els:
            raise RuntimeError("본문 입력칸을 찾지 못했습니다.")
        els[-1].click()
        self._wait(self.gap)

    def type_title(self, frame, title: str) -> None:
        self._focus_title(frame)
        self.page.keyboard.insert_text(title)
        self._wait(self.gap)

    @staticmethod
    def wrap_mobile_lines(text: str, max_chars: int = 24) -> list[str]:
        out: list[str] = []
        for raw in text.split("\n"):
            raw = raw.strip()
            if not raw:
                out.append("")
                continue
            if len(raw) <= max_chars:
                out.append(raw)
                continue
            words = raw.split(" ")
            cur = ""
            for w in words:
                cand = f"{cur} {w}".strip() if cur else w
                if len(cand) <= max_chars or not cur:
                    cur = cand
                else:
                    out.append(cur)
                    cur = w
            if cur:
                out.append(cur)
        return out

    def type_lines(self, text: str) -> None:
        lines = self.wrap_mobile_lines(text, max_chars=24)
        for i, line in enumerate(lines):
            if line:
                self.page.keyboard.insert_text(line)
                sleep_ms(random.randint(40, 80))
            if i < len(lines) - 1:
                self.page.keyboard.press("Enter")
                sleep_ms(random.randint(60, 120))

    def _bold(self) -> None:
        self.page.keyboard.press("Control+b")
        sleep_ms(80)

    def _press_button(self, frame, selectors, name: str, *, js_click: bool = False) -> bool:
        el = self._first_visible(frame, selectors)
        if el:
            try:
                if js_click:
                    el.evaluate("e => e.click()")
                else:
                    el.click()
                self._wait(self.gap)
                return True
            except Exception as exc:
                log(f"{name} 버튼 클릭 실패: {exc}", "WARN")
        try:
            btn = frame.get_by_role("button", name=name)
            if btn.count():
                if js_click:
                    btn.first.evaluate("e => e.click()")
                else:
                    btn.first.click()
                self._wait(self.gap)
                return True
        except Exception:
            pass
        try:
            loc = frame.get_by_text(name, exact=False)
            if loc.count():
                if js_click:
                    loc.first.evaluate("e => e.click()")
                else:
                    loc.first.click()
                self._wait(self.gap)
                return True
        except Exception:
            pass
        return False

    # -- images ----------------------------------------------------------
    def insert_images(self, frame, paths: list[Path]) -> bool:
        files = [str(p) for p in paths if p and p.exists()]
        if not files:
            log("이미지 파일을 찾지 못했습니다.", "WARN")
            return False
        before = self._count_images(frame)
        try:
            with self.page.expect_file_chooser(timeout=8000) as fc_info:
                if not self._press_button(frame, IMAGE_BUTTON_SELECTORS, "사진", js_click=True):
                    raise RuntimeError("사진 버튼을 찾지 못했습니다.")
            chooser = fc_info.value
            chooser.set_files(files)
            log(f"이미지 {len(files)}장 업로드 시작")
        except Exception as exc:
            log(f"이미지 업로드 실패({type(exc).__name__}: {exc}). 이미지는 건너뜁니다.", "WARN")
            return False

        deadline = time.time() + self.cfg.get("image_wait_ms", 6000) / 1000.0
        while time.time() < deadline:
            if self._count_images(frame) > before:
                log("이미지가 본문에 들어갔습니다. 렌더링 안정화 대기 중...")
                self._wait(2500)
                return True
            sleep_ms(400)
        log("이미지 업로드 확인이 늦습니다. 화면을 한 번 봐 주세요.", "WARN")
        self._wait(1500)
        return True

    def _count_images(self, frame) -> int:
        try:
            return len(frame.query_selector_all(".se-component-image, .se-image, img.se-image"))
        except Exception:
            return 0

    def _is_inside_table_or_quote(self, frame) -> bool:
        try:
            return bool(frame.evaluate("""() => {
                const sel = window.getSelection();
                let node = sel && sel.anchorNode ? sel.anchorNode : document.activeElement;
                if (node && node.nodeType === 3) node = node.parentElement;
                return !!(node && node.closest && node.closest('.se-table, .se-quotation'));
            }"""))
        except Exception:
            return False

    def _escape_after_element(self, frame, el) -> bool:
        """표/인용구 등 특정 요소(el) 바깥의 바로 다음 본문 줄로 커서를 확실히 옮긴다."""
        try:
            self.page.keyboard.press("Escape")
            sleep_ms(120)
            # 1) el이 속한 최상위 컴포넌트의 바로 다음 형제(.se-text) 클릭
            if el is not None:
                nxt = el.evaluate_handle(
                    "e => { const c = e.closest('.se-component') || e; return c.nextElementSibling; }"
                ).as_element()
                if nxt:
                    nxt.scroll_into_view_if_needed()
                    sleep_ms(100)
                    box = nxt.bounding_box()
                    if box and box["height"] > 0:
                        self.page.mouse.click(box["x"] + 20, box["y"] + min(15, box["height"] / 2))
                        sleep_ms(150)
                        if not self._is_inside_table_or_quote(frame):
                            return True
                # 2) 다음 형제가 없으면 el 바로 아래 빈 공간 클릭
                el.scroll_into_view_if_needed()
                sleep_ms(100)
                box = el.bounding_box()
                if box:
                    self.page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] + 34)
                    sleep_ms(180)
                    if not self._is_inside_table_or_quote(frame):
                        return True
            return self._caret_after_last_image(frame)
        except Exception:
            return False

    def _caret_after_last_image(self, frame) -> bool:
        """표·인용구 바깥의 마지막 본문 문단으로 실제 마우스 클릭으로 커서를 옮긴다."""
        try:
            self.page.keyboard.press("Escape")
            sleep_ms(120)
            texts = [
                el for el in frame.query_selector_all(".se-component.se-text .se-text-paragraph")
                if el.evaluate("e => !e.closest('.se-table, .se-quotation')")
            ]
            if texts:
                last_t = texts[-1]
                last_t.scroll_into_view_if_needed()
                sleep_ms(100)
                box = last_t.bounding_box()
                if box:
                    self.page.mouse.click(box["x"] + 20, box["y"] + box["height"] / 2)
                    sleep_ms(140)
                    if not self._is_inside_table_or_quote(frame):
                        return True
        except Exception:
            return False
        return False

    # -- blocks ----------------------------------------------------------
    def write_blocks(self, frame, blocks: list[dict]) -> list[str]:
        warnings: list[str] = []
        self._focus_body(frame)
        for idx, block in enumerate(blocks):
            t = block["type"]
            if t == "p":
                self.type_lines(block.get("text", ""))
                self.page.keyboard.press("Enter")
                self.page.keyboard.press("Enter")
            elif t == "h":
                if idx > 0:
                    self.page.keyboard.press("Enter")
                self._bold()
                self.type_lines(block.get("text", ""))
                self._bold()
                self.page.keyboard.press("Enter")
                self.page.keyboard.press("Enter")
            elif t == "quote":
                self.page.keyboard.press("Enter")
                sleep_ms(80)
                self.page.keyboard.press("ArrowUp")
                sleep_ms(80)
                before_quotes = len(frame.query_selector_all(".se-quotation, .se-component.se-quotation"))
                ok = self._press_button(frame, QUOTE_BUTTON_SELECTORS, "인용구", js_click=True)
                if ok:
                    self._wait(300)
                    quotes = frame.query_selector_all(".se-quotation, .se-component.se-quotation")
                    if len(quotes) > before_quotes and not self._is_inside_table_or_quote(frame):
                        q_cell = quotes[-1].query_selector(".se-quote, .se-text-paragraph")
                        if q_cell:
                            q_cell.click()
                            sleep_ms(100)
                    q_lines = str(block.get("text", "")).split("\n")
                    for qi, ql in enumerate(q_lines):
                        if ql:
                            self.page.keyboard.insert_text(ql)
                        if qi < len(q_lines) - 1:
                            self.page.keyboard.press("Enter")
                    self._wait(250)
                    quotes_after = frame.query_selector_all(".se-quotation, .se-component.se-quotation")
                    if quotes_after:
                        q_txt = (quotes_after[-1].inner_text() or "").strip()
                        if not q_txt:
                            warnings.append("인용구 내용이 비어 있을 수 있습니다.")
                    if not self._escape_after_element(frame, quotes_after[-1] if quotes_after else None):
                        warnings.append("인용구에서 커서가 완전히 빠져나오지 않았을 수 있습니다.")
                    self.page.keyboard.press("Enter")
                else:
                    warnings.append("인용구 컴포넌트를 찾지 못해 굵은 문단으로 대체했습니다.")
                    self._bold()
                    self.type_lines(block.get("text", ""))
                    self._bold()
                    self.page.keyboard.press("Enter")
            elif t == "list":
                for idx, item in enumerate(block.get("items", []), start=1):
                    self.page.keyboard.insert_text(f"{idx}) {item}")
                    self.page.keyboard.press("Enter")
                self.page.keyboard.press("Enter")
            elif t == "sticker":
                self.page.keyboard.press("Enter")
                sleep_ms(80)
                self.page.keyboard.press("ArrowUp")
                sleep_ms(80)
                ok = self._press_button(frame, STICKER_BUTTON_SELECTORS, "스티커", js_click=True)
                if ok:
                    self._wait(700)
                    items = []
                    for sel in STICKER_ITEM_SELECTORS:
                        try:
                            found = frame.query_selector_all(sel)
                        except Exception:
                            found = []
                        if found:
                            items = [el for el in found if el.is_visible()]
                            if items:
                                break
                    if items:
                        idx = max(0, min(int(block.get("index", 0)), len(items) - 1))
                        try:
                            items[idx].scroll_into_view_if_needed()
                            items[idx].click()
                            self._wait(600)
                            close_btn = self._first_visible(frame, [".se-sidebar-close", "button[class*='sidebar'][class*='close']"])
                            if close_btn:
                                close_btn.click()
                            else:
                                self.page.keyboard.press("Escape")
                            self._wait(250)
                            self._caret_after_last_image(frame)
                            self.page.keyboard.press("Enter")
                        except Exception as exc:
                            warnings.append(f"스티커 선택 중 오류: {exc}")
                            self.page.keyboard.press("Escape")
                    else:
                        warnings.append("스티커 목록을 찾지 못해 건너뛰었습니다.")
                        self.page.keyboard.press("Escape")
                else:
                    warnings.append("스티커 버튼을 찾지 못해 건너뛰었습니다.")
            elif t == "table":
                self.page.keyboard.press("Enter")
                sleep_ms(80)
                self.page.keyboard.press("ArrowUp")
                sleep_ms(80)
                rows = block.get("rows", [])
                before_tables = len(frame.query_selector_all(".se-table-content, .se-component.se-table"))
                ok = self._press_button(frame, TABLE_BUTTON_SELECTORS, "표", js_click=True)
                if ok:
                    self._wait(600)
                    # 행·열 선택 팝업이 뜬 경우 확인 버튼 시도
                    confirm_btn = self._first_visible(
                        frame,
                        [
                            ".se-popup-table button[type='submit']",
                            ".se-popup button.se-popup-button-confirm",
                            "button[class*='confirm']",
                        ],
                    )
                    if confirm_btn:
                        try:
                            confirm_btn.click()
                            self._wait(500)
                        except Exception:
                            pass
                    tables = frame.query_selector_all(".se-table-content, .se-component.se-table")
                    if len(tables) > before_tables and rows:
                        last_tbl = tables[-1]
                        trs = last_tbl.query_selector_all("tr")
                        if trs:
                            try:
                                for r_idx, row in enumerate(rows):
                                    if r_idx >= len(trs):
                                        break
                                    row_cells = trs[r_idx].query_selector_all("td, th, .se-table-cell")
                                    for c_idx, val in enumerate(row):
                                        if c_idx >= len(row_cells):
                                            break
                                        row_cells[c_idx].click()
                                        sleep_ms(100)
                                        self.page.keyboard.insert_text(str(val))
                                        sleep_ms(80)
                                self._wait(200)
                                if not self._escape_after_element(frame, last_tbl):
                                    warnings.append("표에서 커서가 완전히 빠져나오지 않았을 수 있습니다.")
                                self.page.keyboard.press("Enter")
                            except Exception as exc:
                                warnings.append(f"표 셀 입력 중 오류: {exc}")
                        else:
                            warnings.append("표 행을 찾지 못해 화면 확인이 필요합니다.")
                    else:
                        warnings.append("표가 자동 삽입되지 않아 문장으로 대체했습니다.")
                        self.page.keyboard.press("Escape")
                        for row in rows:
                            self.page.keyboard.type(" · ".join(row), delay=self.typed)
                            self.page.keyboard.press("Enter")
                else:
                    warnings.append("표 컴포넌트를 찾지 못해 항목별 문장으로 대체했습니다.")
                    for row in rows:
                        self.page.keyboard.type(" · ".join(row), delay=self.typed)
                        self.page.keyboard.press("Enter")
            elif t == "image":
                self.page.keyboard.press("Enter")
                sleep_ms(80)
                self.page.keyboard.press("ArrowUp")
                sleep_ms(80)
                paths = [resolve_asset(f) for f in block.get("files", [])]
                missing = [str(p) for p in paths if not p.exists()]
                if missing:
                    warnings.append(f"이미지 파일 없음: {', '.join(missing)}")
                self.insert_images(frame, [p for p in paths if p.exists()])
                if not self._caret_after_last_image(frame):
                    warnings.append("이미지 다음 문단 위치를 확신할 수 없습니다. 화면에서 위치를 확인하세요.")
            self._wait(120)
        return warnings

    # -- tags ------------------------------------------------------------
    def append_body_tags(self, frame, tags: list[str]) -> None:
        clean_tags = [("#" + str(t).lstrip("#").strip().replace(" ", "")) for t in tags if str(t).strip()]
        if not clean_tags:
            return
        self.page.keyboard.press("Enter")
        sleep_ms(120)
        for tag in clean_tags:
            self.page.keyboard.type(tag, delay=self.typed)
            self.page.keyboard.press("Space")
            sleep_ms(90)
        self.page.keyboard.press("Enter")
        sleep_ms(120)

    def set_tags(self, frame, tags: list[str]) -> list[str]:
        warnings: list[str] = []
        if not tags:
            return warnings
        tag_input = self._first_visible(
            frame,
            [
                "input[placeholder*='태그']",
                ".se-tag-input input",
                "[class*='tagInput'] input",
                "[class*='tag_input'] input",
            ],
        )
        if not tag_input:
            warnings.append("태그 입력칸을 찾지 못했습니다. 발행 화면에서 직접 넣어 주세요: " + " ".join(tags))
            return warnings
        for tag in tags:
            clean = tag.lstrip("#").strip()
            if not clean:
                continue
            try:
                tag_input.click()
                tag_input.type(clean, delay=self.typed)
                self.page.keyboard.press("Enter")
                sleep_ms(120)
            except Exception as exc:
                warnings.append(f"태그 '{clean}' 입력 실패: {type(exc).__name__}")
        return warnings

    # -- save / publish --------------------------------------------------
    def save_draft(self, frame) -> tuple[bool, list[str]]:
        warnings: list[str] = []
        clicked = self._press_button(frame, ["button[class*='save']", ".se-save-button"], "임시저장")
        if not clicked:
            return False, ["임시저장 버튼을 찾지 못했습니다."]
        self._wait(1500)
        # 저장 확인 팝업
        for name in ("저장", "확인", "예"):
            try:
                btn = frame.get_by_role("button", name=name, exact=True)
                if btn.count():
                    btn.first.click()
                    self._wait(1500)
                    break
            except Exception:
                continue
        self._wait(1200)
        return True, warnings

    def clear_drafts(self, frame) -> tuple[int, list[str]]:
        """임시저장 목록을 열어 저장된 임시글을 모두 삭제한다."""
        warnings: list[str] = []
        targets = [frame, self.page] if frame else [self.page]

        # 1. 임시저장 개수/목록 버튼 탐색
        opened = False
        count_selectors = [
            "button[class*='save_count']",
            "button[class*='saveCount']",
            "button[class*='save_count_btn']",
            "button[class*='save_count_button']",
            ".se-save-count-button",
            "button[class*='save_list']",
            "button[class*='saveList']",
            "button[class*='draft_list']",
            "button[class*='draftList']",
            ".btn_save_list",
            "button[class*='save-count']",
        ]
        for t in targets:
            el = self._first_visible(t, count_selectors)
            if el:
                try:
                    el.click()
                    self._wait(1000)
                    opened = True
                    break
                except Exception:
                    pass

        if not opened:
            # 텍스트가 숫자인 버튼 탐색
            for t in targets:
                try:
                    for b in t.query_selector_all("button"):
                        txt = (b.inner_text() or "").strip()
                        if txt.isdigit() and int(txt) > 0 and b.is_visible():
                            b.click()
                            self._wait(1000)
                            opened = True
                            break
                except Exception:
                    pass
                if opened:
                    break

        if not opened:
            # 저장 버튼 근처 탐색
            for t in targets:
                try:
                    save_btn = self._first_visible(t, ["button[class*='save']", ".se-save-button"])
                    if save_btn:
                        parent = save_btn.evaluate_handle("e => e.parentElement")
                        for b in parent.query_selector_all("button"):
                            if b != save_btn and b.is_visible():
                                b.click()
                                self._wait(1000)
                                opened = True
                                break
                except Exception:
                    pass
                if opened:
                    break

        if not opened:
            return 0, ["임시저장 목록/개수 버튼을 찾지 못했습니다."]

        # 2. '전체삭제' 버튼 우선 시도
        deleted = 0
        for t in targets:
            try:
                for name in ("전체삭제", "전체 삭제"):
                    del_all = t.get_by_role("button", name=name, exact=False)
                    if not del_all.count():
                        del_all = t.get_by_text(name, exact=False)
                    if del_all.count() and del_all.first.is_visible():
                        del_all.first.click()
                        self._wait(700)
                        for cname in ("확인", "삭제", "예"):
                            cbtn = t.get_by_role("button", name=cname, exact=True)
                            if cbtn.count() and cbtn.first.is_visible():
                                cbtn.first.click()
                                self._wait(1000)
                                break
                        log("임시저장 '전체삭제' 실행 완료")
                        deleted = 99
                        break
            except Exception as exc:
                warnings.append(f"전체삭제 시도 중 예외: {exc}")
            if deleted > 0:
                break

        # 3. 개별 삭제 반복
        if deleted == 0:
            for _ in range(50):
                self._wait(400)
                del_btn = None
                for t in targets:
                    del_btn = self._first_visible(
                        t,
                        [
                            "[class*='save'] button[class*='del']",
                            "[class*='draft'] button[class*='del']",
                            "[class*='layer'] button[class*='delete']",
                            ".se-popup button[class*='del']",
                            "button[aria-label*='삭제']",
                        ],
                    )
                    if not del_btn:
                        loc = t.get_by_role("button", name="삭제")
                        if loc.count() and loc.first.is_visible():
                            del_btn = loc.first
                    if del_btn:
                        break
                if not del_btn:
                    break
                try:
                    del_btn.click()
                    self._wait(400)
                    for t in targets:
                        for cname in ("확인", "삭제", "예"):
                            cbtn = t.get_by_role("button", name=cname, exact=True)
                            if cbtn.count() and cbtn.first.is_visible():
                                cbtn.first.click()
                                self._wait(500)
                                break
                    deleted += 1
                except Exception as exc:
                    warnings.append(f"임시저장 개별 삭제 중 오류: {type(exc).__name__}")
                    break

        self.page.keyboard.press("Escape")
        sleep_ms(300)
        log(f"임시저장 삭제 완료 ({deleted}건)")
        return deleted, warnings

    def publish(self, frame, category: str = "", tags: list[str] | None = None) -> tuple[bool, str, list[str]]:
        warnings: list[str] = []
        targets = [frame, self.page] if frame else [self.page]
        opened = False
        for t in targets:
            if self._press_button(
                t,
                [
                    "button[class*='publish_btn']",
                    "button[class*='publish']",
                    ".se-publish-button",
                    "[data-name='publish']",
                ],
                "발행",
            ):
                opened = True
                break
        if not opened:
            return False, "", ["발행 버튼을 찾지 못했습니다."]
        self._wait(1800)

        if category:
            if not self._select_category(frame, category):
                warnings.append(f"카테고리 '{category}' 자동 선택 실패. 기본 카테고리로 발행됩니다.")

        # 태그는 발행 패널이 열린 뒤에만 입력칸이 생긴다.
        for t in targets:
            tag_warns = self.set_tags(t, tags or [])
            if not tag_warns:
                break
        else:
            warnings += tag_warns

        # 최종 발행 버튼: [data-testid=seOnePublishBtn], confirm_btn, 또는 패널 내 '발행'
        clicked_final = False
        for t in targets:
            final_btn = self._first_visible(
                t,
                [
                    "[data-testid='seOnePublishBtn']",
                    "button[class*='confirm_btn']",
                    "button[class*='confirmBtn']",
                    ".se-publish-panel button[class*='confirm']",
                    "[class*='publishPanel'] button[class*='confirm']",
                ],
            )
            if final_btn:
                try:
                    final_btn.click()
                    clicked_final = True
                    break
                except Exception:
                    pass
        if not clicked_final:
            try:
                for t in targets:
                    loc = t.get_by_role("button", name="발행", exact=True)
                    if loc.count() >= 2:
                        loc.last.click()
                        clicked_final = True
                        break
            except Exception as exc:
                return False, "", warnings + [f"최종 발행 클릭 실패: {type(exc).__name__}"]
        if not clicked_final:
            warnings.append("최종 발행 버튼을 찾지 못했습니다.")
            return False, "", warnings

        self._wait(self.cfg.get("publish_wait_ms", 2500))
        url = self.page.url
        for _ in range(15):
            if "postwrite" not in url and "PostWriteForm" not in url:
                break
            self._wait(1000)
            url = self.page.url
        return True, url, warnings

    def _select_category(self, frame, category: str) -> bool:
        # 1) 네이티브 select
        try:
            for sel in frame.query_selector_all("select"):
                labels = []
                for opt in sel.query_selector_all("option"):
                    labels.append((opt.inner_text() or "").strip())
                if category in labels:
                    sel.select_option(label=category)
                    return True
        except Exception:
            pass
        # 2) 커스텀 드롭다운
        try:
            opener = self._first_visible(frame, ["[class*='category'] button", "[class*='categorySelect']"])
            if opener:
                opener.click()
                self._wait(700)
                opt = frame.get_by_text(category, exact=True)
                if opt.count():
                    opt.first.click()
                    self._wait(500)
                    return True
        except Exception:
            pass
        return False


# ---------------------------------------------------------------- 작업 실행

def screenshot(page, job_id: str, tag: str) -> str:
    try:
        RESULTS.mkdir(parents=True, exist_ok=True)
        path = RESULTS / f"{job_id}-{tag}.png"
        page.screenshot(path=str(path), full_page=False)
        return str(path.relative_to(ROOT))
    except Exception:
        return ""


def process_job(writer: NaverWriter, job: dict, path: Path) -> dict:
    job_id = str(job["id"])
    blog_id = job.get("account") or job.get("blog_id")
    mode = job.get("mode", "draft")
    result = {
        "id": job_id,
        "account": blog_id,
        "mode": mode,
        "status": "failed",
        "startedAt": now_iso(),
        "finishedAt": "",
        "url": "",
        "warnings": [],
    }
    log(f"작업 시작: {job_id} ({blog_id}, {mode})")

    if not blog_id:
        result["warnings"].append("account(블로그 아이디)가 없습니다.")
        result["finishedAt"] = now_iso()
        return result

    blocks = normalize_blocks(job)
    if not job.get("title"):
        result["warnings"].append("title 이 비어 있습니다.")
        result["finishedAt"] = now_iso()
        return result

    page = writer.page
    if mode == "publish_current":
        target_page = None
        for p in writer.context.pages if hasattr(writer, "context") else []:
            if "postwrite" in (p.url or "") or "PostWriteForm" in (p.url or ""):
                target_page = p
                break
        if target_page:
            writer.page = target_page
            page = target_page
        frame = writer._editor_frame()
        if not frame:
            result["warnings"].append("열려 있는 글쓰기 에디터를 찾지 못했습니다.")
            result["finishedAt"] = now_iso()
            return result
        tags = [str(t) for t in (job.get("tags") or [])]
        ok, url, warns = writer.publish(frame, str(job.get("category") or ""), tags)
        result["warnings"] += warns
        result["url"] = url
        if ok:
            result["status"] = "published"
            log(f"현재 화면 발행 완료: {url}")
        else:
            result["shot"] = screenshot(page, job_id, "publish-failed")
        result["finishedAt"] = now_iso()
        return result

    frame = writer.open_write_page(blog_id)

    if mode == "clear_drafts":
        deleted, warns = writer.clear_drafts(frame)
        result["warnings"] += warns
        result["deletedDrafts"] = deleted
        result["status"] = "cleared_drafts"
        result["finishedAt"] = now_iso()
        return result

    writer.type_title(frame, str(job["title"]))
    result["warnings"] += writer.write_blocks(frame, blocks)

    tags = [str(t) for t in (job.get("tags") or [])]

    if mode == "publish":
        ok, url, warns = writer.publish(frame, str(job.get("category") or ""), tags)
        result["warnings"] += warns
        result["url"] = url
        if ok:
            result["status"] = "published"
            log(f"발행 요청 완료: {url}")
        else:
            result["shot"] = screenshot(page, job_id, "publish-failed")
    else:
        if tags:
            writer.append_body_tags(frame, tags)
        ok, warns = writer.save_draft(frame)
        result["warnings"] += warns
        if ok:
            result["status"] = "drafted"
            log("임시저장 완료")
            if tags:
                result["tagsToApply"] = tags
                try:
                    RESULTS.mkdir(parents=True, exist_ok=True)
                    (RESULTS / f"{job_id}.tags.txt").write_text(" ".join(tags), encoding="utf-8")
                except OSError:
                    pass
        else:
            result["shot"] = screenshot(page, job_id, "draft-failed")

    result["finishedAt"] = now_iso()
    return result


def move_job(path: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    dest = target / path.name
    if dest.exists():
        dest = target / f"{path.stem}-{datetime.now().strftime('%H%M%S')}{path.suffix}"
    path.replace(dest)


def write_result(result: dict) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{result['id']}.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def close_browsers(browsers: dict, cfg: dict) -> None:
    """이번 실행에서 연 크롬들을 정리한다. CDP 로 붙은 남의 크롬 창은 닫지 않는다."""
    for browser in list(browsers.values()):
        try:
            if not browser.owns_browser or not cfg.get("keep_browser_open", True):
                browser.close()
        except Exception:
            pass


def run_once(cfg: dict, dry_run: bool, use_git: bool, only: str = "", account: str = "") -> int:
    account = (account or "").strip()
    jobs = filter_jobs_by_account(load_jobs(), account)
    if only:
        jobs = [p for p in jobs if p.stem == only or p.name == only]
    if not jobs:
        if account:
            log(f"대기 중인 작업이 없습니다. (계정 {account} 작업 없음)")
        else:
            log("대기 중인 작업이 없습니다. (jobs/pending/ 이 비어 있음)")
        return 0

    log(f"대기 작업 {len(jobs)}건" + (f" (계정 {account} 전용)" if account else ""))
    browsers: dict[str, Browser] = {}
    writers: dict[str, NaverWriter] = {}

    def open_writer(job: dict) -> tuple[Browser, NaverWriter]:
        """작업 계정에 맞는 크롬(포트)에 붙는다. 같은 주소면 이미 열어 둔 것을 다시 쓴다."""
        who = job_account(job)
        url = account_debug_url(who, cfg)
        if url not in browsers:
            browsers[url] = Browser(cfg).open(
                debug_url=url, profile_dir=account_profile_dir(who, cfg)
            )
            writers[url] = NaverWriter(browsers[url].page, cfg)
        return browsers[url], writers[url]

    try:
        for p in jobs:
            try:
                job = read_job(p)
            except Exception as exc:
                log(f"작업 파일을 읽지 못했습니다: {p.name} ({exc})", "ERROR")
                move_job(p, FAILED)
                continue
            if dry_run:
                print(json.dumps(job, ensure_ascii=False, indent=2)[:1200])
                continue

            if account and job_account(job) != account:
                # --account로 걸러졌어야 하는데 여기까지 왔다면 건드리지 않는다.
                log(f"다른 계정 작업이라 건너뜁니다: {p.name} ({job_account(job)})", "WARN")
                continue

            browser, writer = open_writer(job)

            try:
                result = process_job(writer, job, p)
            except LoginRequired as exc:
                log(f"로그인이 필요합니다: {exc}", "ERROR")
                result = {
                    "id": job["id"],
                    "account": job.get("account"),
                    "mode": job.get("mode"),
                    "status": "login_required",
                    "startedAt": now_iso(),
                    "finishedAt": now_iso(),
                    "warnings": ["미니 PC 크롬에서 네이버에 로그인한 뒤 다시 실행해 주세요."],
                    "shot": screenshot(browser.page, str(job["id"]), "login"),
                }
            except Exception as exc:
                log(f"작업 실패: {job['id']} — {type(exc).__name__}: {exc}", "ERROR")
                traceback.print_exc()
                result = {
                    "id": job["id"],
                    "account": job.get("account"),
                    "mode": job.get("mode"),
                    "status": "failed",
                    "startedAt": now_iso(),
                    "finishedAt": now_iso(),
                    "warnings": [f"{type(exc).__name__}: {exc}"],
                    "shot": screenshot(browser.page, str(job["id"]), "error"),
                }
            out = write_result(result)
            log(f"결과 저장: {out.relative_to(ROOT)} ({result['status']})")

            if result["status"] in ("published", "drafted"):
                move_job(p, DONE)
            elif result["status"] == "login_required":
                # 로그인만 하면 되므로 대기 폴더에 그대로 둔다.
                pass
            else:
                move_job(p, FAILED)

            if use_git:
                git_commit_push(f"runner: {job['id']} {result['status']}")

            if result["status"] == "login_required":
                log("로그인 후 다시 실행하면 같은 작업을 이어서 처리합니다.", "WARN")
                return 2
    finally:
        close_browsers(browsers, cfg)
    return 0


def check(cfg: dict, blog_id: str) -> int:
    url = account_debug_url(blog_id, cfg)
    profile = account_profile_dir(blog_id, cfg)
    log(f"연결 확인: 계정 '{blog_id or '기본'}' → CDP {url}")
    browser = Browser(cfg).open(debug_url=url, profile_dir=profile)
    writer = NaverWriter(browser.page, cfg)
    try:
        frame = writer.open_write_page(blog_id)
        print("")
        print("✅ 크롬 연결과 네이버 로그인이 정상입니다.")
        print(f"   - 계정: {blog_id}")
        print(f"   - CDP: {url}")
        print(f"   - 현재 페이지: {browser.page.url}")
        print(f"   - 에디터 프레임: {'찾음' if frame else '없음'}")
        print(f"   - 제목칸: {'찾음' if writer._first_visible(frame, TITLE_SELECTORS) else '없음'}")
        print(f"   - 본문칸: {'찾음' if writer._first_visible(frame, BODY_SELECTORS) else '없음'}")
        print("")
        print("이 창은 그대로 두고, 터미널에서 python runner.py 를 실행하면 됩니다.")
        return 0
    except LoginRequired:
        print("")
        print("❌ 네이버 로그인이 필요합니다.")
        print("   방금 열린 크롬 창에서 blog.naver.com 에 로그인한 뒤 다시 실행해 주세요.")
        return 2
    except Exception as exc:
        print(f"❌ 확인 실패: {type(exc).__name__}: {exc}")
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="네이버 블로그 자동 발행 러너")
    parser.add_argument("--watch", action="store_true", help="주기적으로 대기하며 계속 실행")
    parser.add_argument("--once", action="store_true", help="한 번만 처리하고 종료 (기본)")
    parser.add_argument("--check", action="store_true", help="크롬 연결·로그인 상태 확인")
    parser.add_argument("--list", action="store_true", help="대기 작업 목록")
    parser.add_argument("--dry-run", action="store_true", help="브라우저 없이 작업 JSON 만 출력")
    parser.add_argument("--no-git", action="store_true", help="git pull/push 를 하지 않음")
    parser.add_argument("--only", default="", help="특정 작업 파일만 처리 (확장자 제외 id)")
    parser.add_argument("--blog", default="", help="--check 에서 사용할 블로그 아이디")
    parser.add_argument("--account", default="", help="이 계정(moonikotin, gkwlgh20 …) 작업만 처리")
    args = parser.parse_args()

    global LOG_TAG
    LOG_TAG = args.account.strip()

    cfg = load_config()
    use_git = bool(cfg.get("git_enabled", True)) and not args.no_git

    if LOG_TAG:
        log(f"계정 전용 실행: {LOG_TAG} (CDP {account_debug_url(LOG_TAG, cfg)})")

    if args.list:
        jobs = filter_jobs_by_account(load_jobs(), args.account)
        if not jobs:
            print("대기 작업 없음")
        for p in jobs:
            try:
                job = read_job(p)
                print(f"- {p.name} | {job.get('account')} | {job.get('mode')} | {job.get('title', '')[:40]}")
            except Exception as exc:
                print(f"- {p.name} | 읽기 실패: {exc}")
        return 0

    if args.check:
        return check(cfg, args.account or args.blog or cfg["default_blog_id"])

    if args.dry_run:
        return run_once(cfg, dry_run=True, use_git=False, only=args.only, account=args.account)

    if use_git:
        git_pull()

    if not args.watch:
        return run_once(cfg, dry_run=False, use_git=use_git, only=args.only, account=args.account)

    log(
        f"감시 모드 시작 (주기 {cfg.get('poll_seconds', 60)}초"
        + (f", 계정 {LOG_TAG} 작업만" if LOG_TAG else "")
        + "). Ctrl+C 로 종료."
    )
    self_path = Path(__file__).resolve()
    self_mtime = self_path.stat().st_mtime
    while True:
        try:
            if use_git:
                git_pull()
                if self_path.stat().st_mtime != self_mtime:
                    log("runner.py 가 업데이트되어 자동 재시작합니다.")
                    return 42
            code = run_once(cfg, dry_run=False, use_git=use_git, only=args.only, account=args.account)
            if code == 2:
                log("로그인이 필요해 감시를 멈춥니다. 로그인 후 다시 실행해 주세요.", "ERROR")
                return 2
        except KeyboardInterrupt:
            log("사용자가 중단했습니다.")
            return 0
        except Exception as exc:
            log(f"반복 중 오류: {type(exc).__name__}: {exc}", "ERROR")
        time.sleep(int(cfg.get("poll_seconds", 60)))


if __name__ == "__main__":
    sys.exit(main())
