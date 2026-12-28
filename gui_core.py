#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
네이버 블로그 러너 GUI 의 핵심 로직 (tkinter 없이 동작)

- GUI(naver_blog_gui.py)가 화면을 그리는 동안 필요한 일을 여기서 처리한다.
  · config.json / 계정 포트 / 크롬 프로필 경로
  · 크롬 CDP 포트 확인 (http://127.0.0.1:<port>/json/version)
  · jobs/pending · jobs/done · jobs/failed · jobs/results 읽기
  · 러너 subprocess (python -u runner.py --watch --account <계정>) 실행·로그 스트림·종료 코드 처리
  · 일회성 작업 (git pull, brand_connect.py) 실행
    — 전체 시작 때 브랜드 커넥트 동기화를 자동으로 한 번 실행하는 명령도 여기서 만든다
  · 바탕화면 바로가기(.lnk) 생성용 PowerShell 스크립트
- 이 모듈은 tkinter 를 import 하지 않으므로 헤드리스 환경에서도 단위 테스트할 수 있다.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional

ROOT = Path(__file__).resolve().parent

# GUI 에 표시하는 계정 (순서 고정). 포트는 config.json 의 account_ports 를 우선한다.
DEFAULT_ACCOUNTS = ("moonikotin", "gkwlgh20")
DEFAULT_PORTS = {"moonikotin": 9222, "pksrh": 9223, "gkwlgh20": 9224}

SOURCE_ALL = "전체"
SOURCE_SYSTEM = "시스템"
SOURCE_YOUTUBE = "유튜브"

# 유튜브 업로더 탭이 쓰는 기본값 (youtube-uploader 폴더의 config.json 이 있으면 그 값을 우선한다)
YOUTUBE_TAB_LABEL = "🎬 유튜브"
YOUTUBE_DEFAULT_DIRNAME = "youtube-uploader"
YOUTUBE_DEFAULT_PORT = 9226
YOUTUBE_ALT_PROFILE_KEY = "jjaljom"
YOUTUBE_ALT_PORT = 9228
YOUTUBE_HASINE_PROFILE_KEY = "hasine"
YOUTUBE_HASINE_PORT = 9230
YOUTUBE_DEFAULT_STUDIO_URL = "https://studio.youtube.com"
YOUTUBE_DEFAULT_PROFILE = r"%LOCALAPPDATA%\YouTubeUploader\chrome_youtube_profile"
YOUTUBE_ALT_PROFILE = r"%LOCALAPPDATA%\YouTubeUploader\chrome_youtube_jjaljom_profile"
YOUTUBE_HASINE_PROFILE = r"%LOCALAPPDATA%\YouTubeUploader\chrome_youtube_hasine_profile"
# 채널 프로필 기본값 — youtube-uploader/config.json 의 channels(map)가 있으면 그 값을 우선한다.
YOUTUBE_PROFILE_DEFAULTS = (
    {
        "key": "maum", "label": "마음대로원하는대로", "port": YOUTUBE_DEFAULT_PORT,
        "debug_url": f"http://127.0.0.1:{YOUTUBE_DEFAULT_PORT}",
        "chrome_profile_dir": YOUTUBE_DEFAULT_PROFILE,
        "start_chrome_bat": "start_chrome_youtube.bat",
        "account_email_hint": "futurelinkha@gmail.com",
        "expected_channel": ["마음대로원하는대로"], "expected_account": "futurelinkha",
    },
    {
        "key": YOUTUBE_ALT_PROFILE_KEY, "label": "짤좀봐", "port": YOUTUBE_ALT_PORT,
        "debug_url": f"http://127.0.0.1:{YOUTUBE_ALT_PORT}",
        "chrome_profile_dir": YOUTUBE_ALT_PROFILE,
        "start_chrome_bat": "start_chrome_jjaljom.bat",
        "account_email_hint": "gkwlgh2024@gmail.com",
        "expected_channel": ["짤좀봐"], "expected_account": "gkwlgh2024",
    },
    {
        "key": YOUTUBE_HASINE_PROFILE_KEY, "label": "하씨네 장터", "port": YOUTUBE_HASINE_PORT,
        "debug_url": f"http://127.0.0.1:{YOUTUBE_HASINE_PORT}",
        "chrome_profile_dir": YOUTUBE_HASINE_PROFILE,
        "start_chrome_bat": "start_chrome_hasine.bat",
        "account_email_hint": "gkwlgh0513@gmail.com",
        "expected_channel": ["하씨네"], "expected_account": "gkwlgh0513",
    },
)
GUI_CONFIG_NAME = "gui_config.json"

# youtube_runner.py 종료 코드 (러너와 맞춘 값)
YT_EXIT_OK = 0
YT_EXIT_ERROR = 1
YT_EXIT_LOGIN_REQUIRED = 2
YT_EXIT_DUPLICATE = 3
YT_EXIT_CDP_UNAVAILABLE = 4
YT_EXIT_CHANNEL_ABORT = 5

DEFAULT_SHORTCUT_NAME = "네이버 블로그 러너.lnk"

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

# 러너 종료 코드 (runner.py 와 맞춘 값)
EXIT_OK = 0
EXIT_LOGIN_REQUIRED = 2
EXIT_ACCOUNT_LOCK = 3
EXIT_SELF_UPDATE = 42

_WINVAR_RE = re.compile(r"%([^%]+)%")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_LEVEL_RE = re.compile(r"\b(ERROR|WARN|WARNING|CRITICAL|FATAL|INFO|DEBUG|SYS)\b")


# ------------------------------------------------------------------ 설정 / 경로


def _env_get(env: Mapping[str, str], key: str) -> str:
    """Windows 처럼 환경변수 이름을 대소문자 구분 없이 찾는다."""
    if key in env:
        return str(env[key])
    low = key.lower()
    for k, v in env.items():
        if str(k).lower() == low and v:
            return str(v)
    return ""


def expand_env_vars(value: str, env: Optional[Mapping[str, str]] = None) -> str:
    """%LOCALAPPDATA% 같은 %VAR% 를 모든 플랫폼에서 같은 규칙으로 펼친다."""
    env_map = os.environ if env is None else env
    lookup = {str(k).lower(): str(v) for k, v in env_map.items() if v}

    def repl(match: re.Match) -> str:
        return lookup.get(match.group(1).lower(), match.group(0))

    return _WINVAR_RE.sub(repl, str(value))


def load_config(root_dir: Optional[Path] = None) -> dict:
    root = Path(root_dir) if root_dir else ROOT
    cfg: dict = {}
    path = root / "config.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg = data
        except Exception:
            cfg = {}
    cfg.setdefault("chrome_debug_url", "http://127.0.0.1:9222")
    cfg.setdefault("default_blog_id", DEFAULT_ACCOUNTS[0])
    cfg.setdefault("account_ports", dict(DEFAULT_PORTS))
    cfg.setdefault("account_profiles", {})
    return cfg


def load_gui_config(root_dir: Optional[Path] = None) -> dict:
    """GUI 개인 설정(gui_config.json — 예: youtube_dir)을 읽는다. 깨져 있어도 빈 dict 로 버틴다."""
    root = Path(root_dir) if root_dir else ROOT
    path = root / GUI_CONFIG_NAME
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_gui_config(root_dir: Optional[Path] = None, updates: Optional[Mapping] = None) -> bool:
    """gui_config.json 에 항목을 합쳐 저장한다(UTF-8, 한글 그대로). 실패하면 False."""
    root = Path(root_dir) if root_dir else ROOT
    data = load_gui_config(root)
    if updates:
        data.update(dict(updates))
    path = root / GUI_CONFIG_NAME
    try:
        root.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(str(tmp), str(path))
        return True
    except Exception:
        return False


def _port_from_url(url: str) -> int:
    m = re.search(r":(\d+)", str(url or ""))
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            pass
    return 9222


def account_ports(cfg: Optional[dict] = None, accounts: Iterable[str] = DEFAULT_ACCOUNTS) -> dict:
    """계정별 CDP 포트. config.json 의 account_ports → 기본값 → chrome_debug_url 순."""
    cfg = cfg or {}
    ports_cfg = cfg.get("account_ports") or {}
    default_port = _port_from_url(cfg.get("chrome_debug_url", ""))
    result: dict = {}
    for acct in accounts:
        try:
            port = int(ports_cfg.get(acct) or 0)
        except (TypeError, ValueError):
            port = 0
        if port <= 0:
            port = int(DEFAULT_PORTS.get(acct) or default_port)
        result[acct] = port
    return result


def _expand_profile_path(raw: str, env: Optional[Mapping[str, str]] = None) -> str:
    """%LOCALAPPDATA% 같은 환경변수가 든 프로필 경로를 펼친다 (Linux 에서도 같은 규칙)."""
    env_map = os.environ if env is None else env
    expanded = expand_env_vars(str(raw), env_map)
    if "%" in expanded:
        local = _env_get(env_map, "LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        expanded = _WINVAR_RE.sub(
            lambda m: local if m.group(1).lower() == "localappdata" else m.group(0), expanded
        )
    return expanded


def resolve_profile_dir(account: str, cfg: Optional[dict] = None, env: Optional[Mapping[str, str]] = None) -> str:
    """크롬 사용자 프로필 경로 (start_chrome_*.bat 과 같은 위치)."""
    cfg = cfg or {}
    profiles = cfg.get("account_profiles") or {}
    raw = profiles.get(account)
    if not raw:
        if account == DEFAULT_ACCOUNTS[0]:
            raw = r"%LOCALAPPDATA%\NaverBlogRunner\chrome-profile"
        else:
            raw = r"%LOCALAPPDATA%\NaverBlogRunner\chrome-profile-" + str(account)
    return _expand_profile_path(str(raw), env)


def _join_win(base: str, *parts: str) -> str:
    """Windows 경로 구분자(\\ 또는 /)를 살려서 이어 붙인다."""
    base = str(base)
    sep = "\\" if ("\\" in base or re.match(r"^[A-Za-z]:", base)) else os.sep
    return base.rstrip("\\/") + sep + sep.join(parts)


def _sibling_exe(exe: str, name: str) -> str:
    """'C:\\Python312\\python.exe' → 'C:\\Python312\\pythonw.exe' (구분자 종류와 무관하게)."""
    exe = str(exe)
    m = re.match(r"^(.*[\\/])[^\\/]*$", exe)
    if m:
        return m.group(1) + name
    return name


def find_chrome_exe(env: Optional[Mapping[str, str]] = None, exists: Optional[Callable[[str], bool]] = None) -> Optional[str]:
    env_map = os.environ if env is None else env
    is_file = exists or os.path.isfile
    candidates: list = []
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = _env_get(env_map, key)
        if base:
            candidates.append(_join_win(base, r"Google\Chrome\Application\chrome.exe"))
    for name in ("chrome.exe", "chrome", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for cand in candidates:
        if is_file(cand):
            return cand
    return None


def build_chrome_command(chrome_exe: str, port: int, profile_dir: str, start_url: str = "https://blog.naver.com") -> list:
    return [
        str(chrome_exe),
        f"--remote-debugging-port={int(port)}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        start_url,
    ]


def check_cdp(port: Optional[int], host: str = "127.0.0.1", timeout: float = 0.6) -> bool:
    """크롬 원격 디버깅(CDP) 포트가 열려 있고 실제 크롬인지 /json/version 으로 확인."""
    if not port:
        return False
    url = f"http://{host}:{int(port)}/json/version"
    # 시스템 프록시 설정을 타지 않도록 빈 ProxyHandler 를 쓴다 (localhost 는 프록시 예외지만 안전하게).
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return False
            body = resp.read(4096)
        try:
            data = json.loads(body.decode("utf-8", errors="replace"))
            return isinstance(data, dict) and ("Browser" in data or "webSocketDebuggerUrl" in data)
        except Exception:
            return False
    except Exception:
        return False


def wait_for_ports(
    ports: Mapping[str, int],
    timeout: float = 20.0,
    interval: float = 0.6,
    checker: Optional[Callable[[int], bool]] = None,
) -> dict:
    """모든 포트가 열릴 때까지 (또는 timeout 까지) 기다린 뒤 계정별 결과를 돌려준다."""
    check = checker or check_cdp
    deadline = time.time() + max(0.0, timeout)
    result = {acct: False for acct in ports}
    while True:
        for acct, port in ports.items():
            if not result.get(acct):
                try:
                    result[acct] = bool(check(port))
                except Exception:
                    result[acct] = False
        if all(result.values()) or time.time() >= deadline:
            return result
        time.sleep(max(0.0, interval))


def open_chrome(
    account: str,
    cfg: Optional[dict] = None,
    env: Optional[Mapping[str, str]] = None,
    popen: Optional[Callable] = None,
    platform_name: Optional[str] = None,
    exists: Optional[Callable[[str], bool]] = None,
    cdp_checker: Optional[Callable[[int], bool]] = None,
) -> tuple:
    """해당 계정용 크롬을 디버깅 포트와 전용 프로필로 띄운다. (이미 열려 있으면 그대로 둔다)"""
    cfg = cfg or {}
    port = account_ports(cfg, [account])[account]
    check = cdp_checker or check_cdp
    if check(port):
        return True, f"{account} 크롬은 이미 실행 중입니다 (CDP {port})."
    chrome = find_chrome_exe(env, exists=exists)
    if not chrome:
        return False, "Chrome 실행 파일을 찾지 못했습니다. Google Chrome 설치 또는 PATH를 확인하세요."
    profile = resolve_profile_dir(account, cfg, env)
    try:
        Path(profile).mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    cmd = build_chrome_command(chrome, port, profile)
    launcher = popen or subprocess.Popen
    kwargs: dict = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if (platform_name or os.name) == "nt":
        kwargs["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        kwargs["close_fds"] = True
    else:
        kwargs["start_new_session"] = True
    try:
        launcher(cmd, **kwargs)
    except Exception as exc:
        return False, f"크롬 실행 실패: {type(exc).__name__}: {exc}"
    return True, f"크롬 실행 중... (CDP {port}, 프로필 {profile})"


# ------------------------------------------------------------------ 러너 subprocess


def console_python_executable(exe: Optional[str] = None, exists: Optional[Callable[[str], bool]] = None) -> str:
    """pythonw.exe(pythonw 런처)로 GUI 를 켰을 때도 subprocess 는 콘솔용 python.exe 로 띄운다."""
    exe = str(exe or sys.executable)
    is_file = exists or os.path.isfile
    base = re.split(r"[\\/]", exe)[-1]
    if base.lower() == "pythonw.exe":
        candidate = _sibling_exe(exe, "python.exe")
        if is_file(candidate):
            return candidate
    return exe


def runner_env(base_env: Optional[Mapping[str, str]] = None) -> dict:
    env = dict(os.environ if base_env is None else base_env)
    # 파이프로 받는 자식 프로세스의 출력을 버퍼링 없이 한 줄씩 즉시 받는다.
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def build_runner_command(python_exe: str, root_dir: Path, account: str) -> list:
    # -u (unbuffered) 로 실행해 로그가 한 줄씩 바로 GUI 로 흘러오게 한다.
    return [str(python_exe), "-u", str(Path(root_dir) / "runner.py"), "--watch", "--account", str(account)]


def build_git_pull_command(python_exe: str) -> list:
    # runner.py 의 git_pull() 을 그대로 써서 .runner_git.lock 직렬화·복구 동작을 공유한다.
    code = "import sys; sys.path.insert(0, '.'); import runner; runner.git_pull()"
    return [str(python_exe), "-u", "-c", code]


def build_brand_connect_command(
    python_exe: str,
    root_dir: Path,
    wait_cdp: float = 0,
    lock_wait: Optional[float] = None,
) -> list:
    cmd = [str(python_exe), "-u", str(Path(root_dir) / "brand_connect.py")]
    if wait_cdp and float(wait_cdp) > 0:
        cmd += ["--wait-cdp", str(int(wait_cdp))]
    if lock_wait is not None:
        cmd += ["--lock-wait", str(int(lock_wait))]
    return cmd


# 전체 시작 자동 동기화: 크롬 CDP 가 열릴 때까지 최대 60초, 러너 쓰기 잠금은 최대 5분 기다린다.
BRAND_CONNECT_AUTO_WAIT_CDP = 60
BRAND_CONNECT_AUTO_LOCK_WAIT = 300
# 수동 [🛍️ 브랜드 커넥트 동기화] 버튼도 크롬을 먼저 띄우고 CDP 가 열릴 때까지 기다린다.
BRAND_CONNECT_MANUAL_WAIT_CDP = 60


def brand_connect_accounts(cfg: Optional[dict] = None) -> list:
    """config.json 의 brand_connect_accounts (없으면 기본 moonikotin)."""
    cfg = cfg or {}
    names = cfg.get("brand_connect_accounts")
    if isinstance(names, (list, tuple)):
        clean = [str(x).strip() for x in names if str(x).strip()]
        if clean:
            return clean
    return [DEFAULT_ACCOUNTS[0]]


def build_brand_connect_auto_command(python_exe: str, root_dir: Path) -> list:
    return build_brand_connect_command(
        python_exe, root_dir,
        wait_cdp=BRAND_CONNECT_AUTO_WAIT_CDP,
        lock_wait=BRAND_CONNECT_AUTO_LOCK_WAIT,
    )


def build_brand_connect_manual_command(python_exe: str, root_dir: Path) -> list:
    return build_brand_connect_command(
        python_exe, root_dir,
        wait_cdp=BRAND_CONNECT_MANUAL_WAIT_CDP,
        lock_wait=BRAND_CONNECT_AUTO_LOCK_WAIT,
    )


# ---- 🛍️ 브랜드 커넥트 키워드 검색 (search_bc.py · GUI 🛍️ 브랜드 커넥트 탭)

BRAND_CONNECT_TAB_LABEL = "🛍️ 브랜드 커넥트"
BRAND_SEARCH_SCRIPT = "search_bc.py"
BRAND_SEARCH_REPORT_REL = "reports/brand_connect_search.json"
BRAND_SEARCH_DEFAULT_LIMIT = 15
BRAND_SEARCH_MANUAL_WAIT_CDP = 60
# 키워드 입력 칸의 기본값 — 지호 님이 바로 찾던 채칼가위 상품 (쉼표로 여러 개)
BRAND_CONNECT_DEFAULT_QUERIES = ("채칼가위", "5중날 채칼가위", "해피콜 채칼가위")


def brand_queries_text(queries: Optional[Iterable] = None) -> str:
    """키워드 목록(또는 기본값)을 입력 칸에 넣을 '키워드1, 키워드2' 문자열로 만든다."""
    items = [str(q).strip() for q in (queries or BRAND_CONNECT_DEFAULT_QUERIES) if str(q).strip()]
    return ", ".join(items or list(BRAND_CONNECT_DEFAULT_QUERIES))


def parse_brand_queries(text) -> list:
    """'채칼가위, 5중날 채칼가위' → ['채칼가위', '5중날 채칼가위'] (공백 정리·중복 제거·순서 유지).

    비어 있으면 기본 키워드(BRAND_CONNECT_DEFAULT_QUERIES)를 돌려준다.
    """
    out: list = []
    for raw in re.split(r"[,\n\r，]+", str(text or "")):
        token = re.sub(r"\s+", " ", raw).strip()
        if token and token not in out:
            out.append(token)
    return out or list(BRAND_CONNECT_DEFAULT_QUERIES)


def build_brand_search_command(
    python_exe: str,
    root_dir: Path,
    queries: Optional[Iterable] = None,
    limit: Optional[int] = BRAND_SEARCH_DEFAULT_LIMIT,
    wait_cdp: float = BRAND_SEARCH_MANUAL_WAIT_CDP,
    lock_wait: Optional[float] = BRAND_CONNECT_AUTO_LOCK_WAIT,
    account: Optional[str] = None,
) -> list:
    """GUI [🔍 키워드 검색] 버튼이 실행할 search_bc.py 명령."""
    qs = [str(q).strip() for q in (queries or BRAND_CONNECT_DEFAULT_QUERIES) if str(q).strip()]
    if not qs:
        qs = list(BRAND_CONNECT_DEFAULT_QUERIES)
    cmd = [str(python_exe), "-u", str(Path(root_dir) / BRAND_SEARCH_SCRIPT), "--queries", ",".join(qs)]
    if limit is not None:
        cmd += ["--limit", str(int(limit))]
    if account:
        cmd += ["--account", str(account)]
    if wait_cdp and float(wait_cdp) > 0:
        cmd += ["--wait-cdp", str(int(wait_cdp))]
    if lock_wait is not None:
        cmd += ["--lock-wait", str(int(lock_wait))]
    return cmd


def brand_search_report_path(root_dir) -> Path:
    return Path(root_dir) / BRAND_SEARCH_REPORT_REL


def brand_search_signature(root_dir):
    """보고서 파일의 (mtime_ns, size) — 바뀌었을 때만 다시 읽는다. 없으면 None."""
    try:
        st = brand_search_report_path(root_dir).stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def load_brand_search_report(root_dir) -> Optional[dict]:
    """reports/brand_connect_search.json 을 안전하게 읽는다 (없거나 깨지면 None)."""
    try:
        data = json.loads(brand_search_report_path(root_dir).read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _brand_won(value) -> str:
    try:
        return f"{int(value):,}원"
    except Exception:
        return "-"


def _brand_rate(item: dict) -> str:
    rate = item.get("commission_rate")
    if rate is None:
        return "-"
    try:
        text = f"{float(rate):g}%"
    except Exception:
        return "-"
    extra = str(item.get("commission_extra") or "").strip()
    if extra:
        text += f" ({extra})"
    return text


def _brand_result_entries(report: Optional[dict]) -> list:
    """보고서의 results(키워드별 dict 또는 list)를 순서대로 정리한 결과 항목 목록."""
    if not isinstance(report, dict):
        return []
    results = report.get("results")
    if isinstance(results, dict):
        out = []
        for q in report.get("queries") or []:
            r = results.get(q)
            if isinstance(r, dict):
                out.append(r)
        for r in results.values():
            if isinstance(r, dict) and r not in out:
                out.append(r)
        return out
    if isinstance(results, list):
        return [r for r in results if isinstance(r, dict)]
    return []


def brand_search_rows(report: Optional[dict]) -> list:
    """검색 결과 JSON → GUI 표 행.

    행 = (순위, 키워드, 상품명, 스토어, 가격, 수수료율, 예상 수익)
    """
    rows: list = []
    for r in _brand_result_entries(report):
        query = str(r.get("query") or "")
        for idx, it in enumerate(r.get("items") or [], 1):
            if not isinstance(it, dict):
                continue
            rows.append((
                str(it.get("rank") or idx),
                query,
                str(it.get("name") or ""),
                str(it.get("store") or "-"),
                _brand_won(it.get("price")),
                _brand_rate(it),
                _brand_won(it.get("expected_revenue")),
            ))
    return rows


def brand_search_summary(report: Optional[dict]) -> str:
    """GUI 상태 줄에 보여 줄 한 줄 요약."""
    if not isinstance(report, dict) or not report:
        return "아직 키워드 검색 결과가 없습니다 — [🔍 키워드 검색]을 눌러 주세요."
    parts = []
    for r in _brand_result_entries(report):
        q = str(r.get("query") or "")
        st = r.get("status")
        if st == "ok":
            parts.append(f"{q} {r.get('count', len(r.get('items') or []))}개")
        elif st == "empty":
            parts.append(f"{q} 0개")
        elif st == "login_required":
            parts.append(f"{q} 로그인 필요")
        else:
            parts.append(f"{q} 실패")
    label = str(report.get("updated_at_label") or report.get("updated_at") or "-")
    head = (
        f"최근 검색 {label} · {report.get('account') or '-'} · "
        f"총 {len(brand_search_rows(report))}개 상품"
    )
    line = head + ((" · 키워드: " + " / ".join(parts)) if parts else "")
    msg = str(report.get("message") or "").strip()
    if msg:
        line += f" · {msg}"
    return line


class ProcessManager:
    """러너 2개와 일회성 작업(git pull / 브랜드 커넥트)의 subprocess 를 관리한다.

    emit(event_name, **payload) 는 어떤 스레드에서든 호출 가능한 콜백(큐에 넣기)이어야 한다.
      - emit("log", source=<계정명|시스템>, text=<한 줄>)
      - emit("status", account=<계정>, runner=<stopped|starting|running|stopping|login_required|error>)
      - emit("runner_exit", account=<계정>, code=<int>, stopped=<bool>)
      - emit("oneshot", key=<key>, running=<bool>, rc=<int|None>)
    """

    RESTART_DELAY_SECONDS = 1.2

    def __init__(
        self,
        root_dir: Path,
        emit: Callable,
        python_exe: Optional[str] = None,
        platform_name: Optional[str] = None,
        popen: Optional[Callable] = None,
        restart_delay: Optional[float] = None,
    ):
        self.root_dir = Path(root_dir)
        self.emit = emit
        self.platform_name = platform_name or os.name
        self.python_exe = console_python_executable(python_exe or sys.executable)
        self._popen = popen or subprocess.Popen
        self._restart_delay = self.RESTART_DELAY_SECONDS if restart_delay is None else float(restart_delay)
        self._lock = threading.RLock()
        self._procs: dict = {}
        self._states: dict = {}
        self._stopping: set = set()
        self._oneshots: dict = {}
        self._oneshot_stopping: set = set()
        self._closed = False
        self._stop_restart = threading.Event()

    # ---- 상태

    def state(self, account: str) -> str:
        with self._lock:
            return self._states.get(account, "stopped")

    def is_runner_running(self, account: str) -> bool:
        with self._lock:
            proc = self._procs.get(account)
        return proc is not None and proc.poll() is None

    def running_accounts(self) -> list:
        with self._lock:
            items = list(self._procs.items())
        return [acct for acct, proc in items if proc.poll() is None]

    def active_oneshots(self) -> list:
        with self._lock:
            items = list(self._oneshots.items())
        return [key for key, proc in items if proc.poll() is None]

    def is_oneshot_running(self, key: str) -> bool:
        with self._lock:
            proc = self._oneshots.get(key)
        return proc is not None and proc.poll() is None

    def _set_state(self, account: str, state: str) -> None:
        with self._lock:
            self._states[account] = state
        self.emit("status", account=account, runner=state)

    def _popen_kwargs(self, cwd: Optional[Path] = None) -> dict:
        kw: dict = dict(
            cwd=str(Path(cwd) if cwd else self.root_dir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=runner_env(),
        )
        if self.platform_name == "nt":
            kw["creationflags"] = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        return kw

    # ---- 스트림 읽기

    def _read_stream(self, source: str, proc) -> None:
        stream = getattr(proc, "stdout", None)
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, ""):
                line = raw.rstrip("\r\n")
                self.emit("log", source=source, text=line)
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    # ---- 러너 시작 / 중지

    def start_runner(self, account: str) -> bool:
        account = str(account).strip()
        sys_line = system_line(f"{account} 러너가 이미 실행 중입니다.")
        with self._lock:
            if self._closed:
                return False
            proc = self._procs.get(account)
            if proc is not None and proc.poll() is None:
                self.emit("log", source=SOURCE_SYSTEM, text=sys_line)
                return False
            self._stopping.discard(account)
            cmd = build_runner_command(self.python_exe, self.root_dir, account)
            self._states[account] = "starting"
            try:
                proc = self._popen(cmd, **self._popen_kwargs())
            except Exception as exc:
                self._states[account] = "error"
                self.emit("status", account=account, runner="error")
                self.emit(
                    "log",
                    source=SOURCE_SYSTEM,
                    text=system_line(f"{account} 러너를 시작하지 못했습니다: {type(exc).__name__}: {exc}", "ERROR"),
                )
                return False
            self._procs[account] = proc
            self._states[account] = "running"
        self.emit("status", account=account, runner="running")
        self.emit(
            "log",
            source=SOURCE_SYSTEM,
            text=system_line(
                f"{account} 러너 시작 — python -u runner.py --watch --account {account} (PID {getattr(proc, 'pid', '?')})"
            ),
        )
        threading.Thread(target=self._read_stream, args=(account, proc), daemon=True).start()
        threading.Thread(target=self._wait_runner, args=(account, proc), daemon=True).start()
        return True

    def _wait_runner(self, account: str, proc) -> None:
        try:
            rc = proc.wait()
        except Exception:
            rc = -1
        time.sleep(0.05)  # 마지막 로그 줄이 reader 스레드에서 빠져나갈 시간
        with self._lock:
            if self._procs.get(account) is proc:
                self._procs.pop(account, None)
            user_stopped = account in self._stopping
            closed = self._closed
            self._stopping.discard(account)
            restart = (rc == EXIT_SELF_UPDATE and not user_stopped and not closed)
            if restart:
                state = "starting"
            elif rc == EXIT_LOGIN_REQUIRED and not user_stopped:
                state = "login_required"
            elif rc == EXIT_ACCOUNT_LOCK and not user_stopped:
                state = "error"
            elif rc != EXIT_OK and not user_stopped:
                state = "error"
            else:
                state = "stopped"
            self._states[account] = state
        self.emit("status", account=account, runner=state)
        self.emit("runner_exit", account=account, code=rc, stopped=user_stopped)

        if restart:
            self.emit(
                "log",
                source=SOURCE_SYSTEM,
                text=system_line(f"{account} runner.py 가 업데이트되어 자동 재시작합니다.", "INFO"),
            )
            if self._stop_restart.wait(self._restart_delay):
                return
            with self._lock:
                if self._closed or account in self._stopping:
                    return
            self.start_runner(account)
            return

        if user_stopped:
            self.emit("log", source=SOURCE_SYSTEM, text=system_line(f"{account} 러너를 중지했습니다."))
        elif rc == EXIT_LOGIN_REQUIRED:
            self.emit(
                "log",
                source=SOURCE_SYSTEM,
                text=system_line(
                    f"{account} login_required — 크롬 창에서 네이버에 다시 로그인한 뒤 [러너 시작]을 눌러 주세요.",
                    "WARN",
                ),
            )
        elif rc == EXIT_ACCOUNT_LOCK:
            self.emit(
                "log",
                source=SOURCE_SYSTEM,
                text=system_line(f"{account} 이미 같은 계정 러너가 실행 중이라 종료됐습니다 (코드 3).", "WARN"),
            )
        elif rc == EXIT_OK:
            self.emit("log", source=SOURCE_SYSTEM, text=system_line(f"{account} 러너가 종료되었습니다 (코드 0)."))
        else:
            self.emit(
                "log",
                source=SOURCE_SYSTEM,
                text=system_line(f"{account} 러너가 비정상 종료됐습니다 (코드 {rc}) — 위 로그를 확인하세요.", "WARN"),
            )

    def stop_runner(self, account: str, timeout: float = 5.0) -> bool:
        account = str(account).strip()
        with self._lock:
            self._stopping.add(account)
            proc = self._procs.get(account)
            if proc is None or proc.poll() is not None:
                self._procs.pop(account, None)
                if self._states.get(account, "stopped") != "stopped":
                    self._states[account] = "stopped"
                    self.emit("status", account=account, runner="stopped")
                return False
            self._states[account] = "stopping"
        self.emit("status", account=account, runner="stopping")
        self.emit("log", source=SOURCE_SYSTEM, text=system_line(f"{account} 러너 중지 중..."))
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except Exception:
                pass
            self.emit(
                "log",
                source=SOURCE_SYSTEM,
                text=system_line(f"{account} 러너가 응답하지 않아 강제 종료했습니다.", "WARN"),
            )
        with self._lock:
            if self._procs.get(account) is proc:
                self._procs.pop(account, None)
            if not (proc.poll() is None):
                self._states[account] = "stopped"
        self.emit("status", account=account, runner="stopped")
        return True

    def stop_all(self, accounts: Iterable[str], timeout: float = 5.0) -> list:
        stopped = []
        for acct in accounts:
            if self.is_runner_running(acct) or self.state(acct) in ("starting", "running", "stopping"):
                if self.stop_runner(acct, timeout=timeout):
                    stopped.append(acct)
        return stopped

    # ---- 일회성 작업

    def run_oneshot(
        self,
        key: str,
        cmd: list,
        label: str = "",
        source: str = SOURCE_SYSTEM,
        cwd: Optional[Path] = None,
    ) -> bool:
        """일회성 명령을 실행한다. cwd 를 주면 다른 폴더(예: youtube-uploader)에서 실행한다."""
        label = label or key
        with self._lock:
            if self._closed:
                return False
            proc = self._oneshots.get(key)
            if proc is not None and proc.poll() is None:
                self.emit("log", source=source, text=system_line(f"{label} 이(가) 이미 진행 중입니다."))
                return False
            self._oneshot_stopping.discard(key)
            try:
                proc = self._popen(list(cmd), **self._popen_kwargs(cwd))
            except Exception as exc:
                self.emit(
                    "log",
                    source=source,
                    text=system_line(f"{label} 을(를) 시작하지 못했습니다: {type(exc).__name__}: {exc}", "ERROR"),
                )
                self.emit("oneshot", key=key, running=False, rc=-1)
                return False
            self._oneshots[key] = proc
        self.emit("oneshot", key=key, running=True, rc=None)
        self.emit("log", source=source, text=system_line(f"{label} 시작..."))
        threading.Thread(target=self._read_stream, args=(source, proc), daemon=True).start()
        threading.Thread(target=self._wait_oneshot, args=(key, label, source, proc), daemon=True).start()
        return True

    def _wait_oneshot(self, key: str, label: str, source: str, proc) -> None:
        try:
            rc = proc.wait()
        except Exception:
            rc = -1
        time.sleep(0.05)
        with self._lock:
            if self._oneshots.get(key) is proc:
                self._oneshots.pop(key, None)
            user_stopped = key in self._oneshot_stopping
            self._oneshot_stopping.discard(key)
        if user_stopped:
            self.emit("log", source=source, text=system_line(f"{label} 작업을 중지했습니다."))
        elif rc == 0:
            self.emit("log", source=source, text=system_line(f"{label} 완료", "INFO"))
        else:
            self.emit(
                "log",
                source=source,
                text=system_line(f"{label} 종료 (코드 {rc}) — 위 로그를 확인하세요.", "WARN"),
            )
        self.emit("oneshot", key=key, running=False, rc=rc)

    def stop_oneshot(self, key: str, timeout: float = 5.0) -> bool:
        """실행 중인 일회성 작업을 안전하게 끊는다 (terminate → 기다려도 안 끝나면 kill)."""
        with self._lock:
            proc = self._oneshots.get(key)
            if proc is None or proc.poll() is not None:
                self._oneshots.pop(key, None)
                return False
            self._oneshot_stopping.add(key)
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except Exception:
                pass
        return True

    # ---- 종료

    def shutdown(self, timeout: float = 4.0) -> None:
        with self._lock:
            self._closed = True
            self._stop_restart.set()
            runners = [acct for acct, p in self._procs.items() if p.poll() is None]
            ones = [k for k, p in self._oneshots.items() if p.poll() is None]
            for acct in runners:
                self._stopping.add(acct)
            procs = [self._procs[a] for a in runners] + [self._oneshots[k] for k in ones]
        for p in procs:
            try:
                p.terminate()
            except Exception:
                pass
        deadline = time.time() + max(0.0, timeout)
        for p in procs:
            remaining = max(0.0, deadline - time.time())
            try:
                p.wait(timeout=remaining)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass


# ------------------------------------------------------------------ 로그


@dataclass(frozen=True)
class LogRecord:
    seq: int
    source: str
    text: str
    level: str


def now_hms() -> str:
    return datetime.now().strftime("%H:%M:%S")


def system_line(message: str, level: str = "SYS") -> str:
    return f"[{now_hms()}] {level:<7} {message}"


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", str(text or ""))


def parse_log_level(text: str) -> str:
    """로그 한 줄에서 수준을 읽어 ERROR / WARN / SYS / INFO / DEBUG 중 하나로 돌려준다."""
    raw = strip_ansi(text or "")
    m = _LEVEL_RE.search(raw)
    if m:
        lv = m.group(1)
        if lv in ("WARN", "WARNING"):
            return "WARN"
        if lv in ("ERROR", "CRITICAL", "FATAL"):
            return "ERROR"
        if lv == "SYS":
            return "SYS"
        if lv == "DEBUG":
            return "DEBUG"
        return "INFO"
    low = raw.lower()
    if any(k in low for k in ("traceback", "exception", "error", "실패", "❌")):
        return "ERROR"
    if any(k in low for k in ("warning", "warn", "경고", "⚠")):
        return "WARN"
    return "INFO"


class LogBuffer:
    """로그 한 줄을 (source, text, level) 로 보관하는 스레드 안전한 링 버퍼."""

    def __init__(self, maxlen: int = 5000):
        self._records: deque = deque(maxlen=maxlen)
        self._seq = 0
        self._lock = threading.Lock()

    def append(self, source: str, text: str) -> LogRecord:
        with self._lock:
            self._seq += 1
            rec = LogRecord(self._seq, source, str(text), parse_log_level(text))
            self._records.append(rec)
            return rec

    def filtered(self, source_filter: str = SOURCE_ALL) -> list:
        with self._lock:
            records = list(self._records)
        if not source_filter or source_filter == SOURCE_ALL:
            return records
        return [r for r in records if r.source == source_filter]

    def clear(self) -> None:
        with self._lock:
            self._records.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)


# ------------------------------------------------------------------ 작업(원고) 목록


@dataclass
class JobEntry:
    filename: str
    job_id: str
    account: str
    title: str
    mode: str
    mode_label: str
    status_key: str
    status_label: str
    time_label: str
    updated_ts: float = 0.0


@dataclass
class JobCollection:
    pending: list = field(default_factory=list)
    done: list = field(default_factory=list)
    failed: list = field(default_factory=list)
    errors: list = field(default_factory=list)


def _fmt_mtime(ts: float) -> str:
    try:
        return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")
    except Exception:
        return ""


def _parse_iso_ts(value) -> Optional[float]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except Exception:
        return None


def format_iso_short(value) -> str:
    """'2026-12-21T14:12:44' → '12-21 14:12'."""
    ts = _parse_iso_ts(value)
    if ts is None:
        return str(value or "")
    try:
        return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")
    except Exception:
        return str(value or "")


def _guess_account(filename: str, accounts: Iterable[str]) -> str:
    low = str(filename).lower()
    for acct in accounts:
        if acct and str(acct).lower() in low:
            return str(acct)
    return ""


def read_result(results_dir: Path, job_id: str) -> Optional[dict]:
    if not job_id:
        return None
    path = Path(results_dir) / f"{job_id}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def collect_jobs(
    root_dir: Optional[Path] = None,
    default_account: str = "",
    accounts: Iterable[str] = DEFAULT_ACCOUNTS,
    max_done: int = 150,
) -> JobCollection:
    """jobs/pending, jobs/done, jobs/failed 를 읽어 화면에 보여줄 목록으로 정리한다."""
    root = Path(root_dir) if root_dir else ROOT
    jobs_dir = root / "jobs"
    pending_dir = jobs_dir / "pending"
    done_dir = jobs_dir / "done"
    failed_dir = jobs_dir / "failed"
    results_dir = jobs_dir / "results"
    accts = [a for a in dict.fromkeys([*accounts, default_account]) if a]
    errors: list = []

    def load_dir(directory: Path, kind: str) -> list:
        entries: list = []
        try:
            files = [
                p for p in directory.iterdir()
                if p.is_file() and p.suffix.lower() == ".json" and not p.name.startswith(".")
            ]
        except OSError:
            return entries
        for path in files:
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = 0.0
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(job, dict):
                    raise ValueError("JSON 최상위가 객체가 아님")
            except Exception as exc:
                errors.append(f"{path.name}: {type(exc).__name__}: {exc}")
                entries.append(
                    JobEntry(
                        filename=path.name,
                        job_id=path.stem,
                        account=_guess_account(path.name, accts) or "-",
                        title="(JSON 읽기 실패)",
                        mode="",
                        mode_label="-",
                        status_key="error",
                        status_label="파일 오류",
                        time_label=_fmt_mtime(mtime),
                        updated_ts=mtime,
                    )
                )
                continue

            job_id = str(job.get("id") or path.stem)
            account = str(job.get("account") or job.get("blog_id") or "").strip()
            if not account:
                account = _guess_account(path.name, accts) or default_account or "-"
            title = str(job.get("title") or job_id).strip() or job_id
            mode = str(job.get("mode") or "draft")
            if mode == "publish":
                mode_label = "발행"
            elif mode == "draft":
                mode_label = "임시저장"
            else:
                mode_label = mode

            result = read_result(results_dir, job_id) or {}
            rstatus = str(result.get("status") or "")
            finished_ts = _parse_iso_ts(result.get("finishedAt"))
            finished_label = format_iso_short(result.get("finishedAt")) if result else ""

            if kind == "pending":
                if rstatus == "login_required":
                    status_key, status_label = "login_required", "로그인 필요"
                else:
                    status_key, status_label = "pending", "대기"
                sort_ts = mtime
                time_label = _fmt_mtime(mtime)
            elif kind == "done":
                mapping = {
                    "drafted": ("drafted", "임시저장 완료"),
                    "published": ("published", "발행 완료"),
                    "failed": ("failed", "실패"),
                    "login_required": ("login_required", "로그인 필요"),
                }
                status_key, status_label = mapping.get(rstatus, ("done", "완료"))
                sort_ts = finished_ts if finished_ts is not None else mtime
                time_label = finished_label or _fmt_mtime(mtime)
            else:  # failed
                if rstatus == "login_required":
                    status_key, status_label = "login_required", "로그인 필요"
                else:
                    status_key, status_label = "failed", "실패"
                sort_ts = finished_ts if finished_ts is not None else mtime
                time_label = finished_label or _fmt_mtime(mtime)

            entries.append(
                JobEntry(
                    filename=path.name,
                    job_id=job_id,
                    account=account,
                    title=title,
                    mode=mode,
                    mode_label=mode_label,
                    status_key=status_key,
                    status_label=status_label,
                    time_label=time_label,
                    updated_ts=sort_ts,
                )
            )
        entries.sort(key=lambda e: (-e.updated_ts, e.filename))
        return entries

    pending = load_dir(pending_dir, "pending")
    done = load_dir(done_dir, "done")
    if max_done and max_done > 0:
        done = done[:max_done]
    failed = load_dir(failed_dir, "failed")
    return JobCollection(pending=pending, done=done, failed=failed, errors=errors)


def jobs_signature(root_dir: Optional[Path] = None) -> tuple:
    """폴더가 바뀌었는지 싸게 비교하기 위한 서명 (파일명·수정시각·크기)."""
    root = Path(root_dir) if root_dir else ROOT
    parts = []
    for sub in ("pending", "done", "failed", "results"):
        directory = root / "jobs" / sub
        items = []
        try:
            for entry in directory.iterdir():
                if entry.is_file() and not entry.name.startswith("."):
                    try:
                        st = entry.stat()
                        items.append((entry.name, st.st_mtime_ns, st.st_size))
                    except OSError:
                        continue
        except OSError:
            pass
        items.sort()
        parts.append(tuple(items))
    return tuple(parts)


def account_counts(collection: JobCollection, accounts: Iterable[str]) -> tuple:
    """계정별 (대기 원고 수, 최근 완료 수)."""
    accts = list(accounts)
    pending = {a: 0 for a in accts}
    done = {a: 0 for a in accts}
    for entry in collection.pending:
        if entry.account in pending:
            pending[entry.account] += 1
    for entry in collection.done:
        if entry.account in done:
            done[entry.account] += 1
    return pending, done


# ------------------------------------------------------------------ 유튜브 업로더 (youtube-uploader) 연동
#
# 기존 블로그 러너·크롬(9222·9224)과는 완전히 별개(크롬 CDP 9226, 별도 폴더)다.
# 여기서는 youtube-uploader 폴더 찾기/저장, 대기·결과 읽기, CDP·명령 만들기만 한다.


YOUTUBE_VISIBILITY_LABELS = {"public": "공개", "unlisted": "일부공개", "private": "비공개"}
YOUTUBE_RESULT_LABELS = {
    "uploaded": ("uploaded", "업로드 완료"),
    "ok": ("uploaded", "업로드 완료"),
    "aborted_channel": ("aborted_channel", "채널 불일치 중단"),
    "login_required": ("login_required", "로그인 필요"),
    "failed": ("failed", "실패"),
}


@dataclass
class YoutubeJobEntry:
    filename: str
    job_id: str
    title: str
    expected_channel: str
    visibility: str
    visibility_label: str
    time_label: str
    updated_ts: float = 0.0
    ok: bool = True
    profile: str = ""


@dataclass
class YoutubeResultEntry:
    filename: str
    job_id: str
    status: str
    status_label: str
    channel_name: str
    url: str
    error: str
    title: str
    time_label: str
    updated_ts: float = 0.0
    profile: str = ""


@dataclass
class YoutubeCollection:
    pending: list = field(default_factory=list)
    results: list = field(default_factory=list)
    done_count: int = 0
    failed_count: int = 0
    errors: list = field(default_factory=list)
    latest: Optional[YoutubeResultEntry] = None


def youtube_dir_candidates(root_dir: Optional[Path] = None) -> list:
    """자동 탐색 후보: 보통 naver-blog-runner 의 형제 폴더 ../youtube-uploader."""
    root = Path(root_dir) if root_dir else ROOT
    names = (YOUTUBE_DEFAULT_DIRNAME, "youtube_uploader", f"{YOUTUBE_DEFAULT_DIRNAME}-main")
    out: list = []
    seen: set = set()
    for base in (root.parent, root):
        for name in names:
            cand = base / name
            key = str(cand)
            if key not in seen:
                seen.add(key)
                out.append(cand)
    return out


def is_youtube_dir(path) -> bool:
    """youtube_uploader 폴더인지 (youtube_runner.py 또는 jobs 폴더가 있는지) 판별한다. 예외를 내지 않는다."""
    if not path:
        return False
    try:
        p = Path(path)
        if not p.is_dir():
            return False
        return (p / "youtube_runner.py").is_file() or (p / "jobs").is_dir()
    except OSError:
        return False


def _expand_user_dir(raw: str, root: Path) -> Path:
    text = expand_env_vars(os.path.expanduser(str(raw).strip()))
    p = Path(text)
    if not p.is_absolute():
        p = root / p
    return p


def detect_youtube_dir(root_dir: Optional[Path] = None, gui_cfg: Optional[Mapping] = None) -> tuple:
    """(폴더 경로, source) 를 돌려준다. source: 'saved'(gui_config.json) / 'auto'(자동 탐색) / 'missing'."""
    root = Path(root_dir) if root_dir else ROOT
    saved = str((gui_cfg or {}).get("youtube_dir") or "").strip()
    if saved:
        p = _expand_user_dir(saved, root)
        if is_youtube_dir(p):
            return p, "saved"
    for cand in youtube_dir_candidates(root):
        if is_youtube_dir(cand):
            return cand, "auto"
    if saved:
        return _expand_user_dir(saved, root), "missing"
    return root.parent / YOUTUBE_DEFAULT_DIRNAME, "missing"


def resolve_youtube_dir(root_dir: Optional[Path] = None, gui_cfg: Optional[Mapping] = None) -> Path:
    return detect_youtube_dir(root_dir, gui_cfg)[0]


def read_youtube_config(yt_dir) -> dict:
    """youtube-uploader/config.json 을 읽는다. 없거나 깨져도 기본값(포트 9226 등)으로 채운다."""
    data: dict = {}
    if yt_dir:
        try:
            path = Path(yt_dir) / "config.json"
            if path.is_file():
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    data = raw
        except Exception:
            data = {}
    data.setdefault("chrome_debug_url", f"http://127.0.0.1:{YOUTUBE_DEFAULT_PORT}")
    data.setdefault("studio_url", YOUTUBE_DEFAULT_STUDIO_URL)
    data.setdefault("chrome_profile_dir", YOUTUBE_DEFAULT_PROFILE)
    return data


def youtube_port(yt_dir=None, cfg: Optional[Mapping] = None) -> int:
    """유튜브 크롬 CDP 포트 (기본 9226, youtube-uploader/config.json 의 chrome_debug_url 우선)."""
    ycfg = cfg if cfg is not None else read_youtube_config(yt_dir)
    m = re.search(r":(\d+)", str((ycfg or {}).get("chrome_debug_url") or ""))
    if m:
        try:
            port = int(m.group(1))
            if port > 0:
                return port
        except ValueError:
            pass
    return YOUTUBE_DEFAULT_PORT


def youtube_profile_dir(cfg: Optional[Mapping] = None, env: Optional[Mapping[str, str]] = None) -> str:
    raw = (cfg or {}).get("chrome_profile_dir") or YOUTUBE_DEFAULT_PROFILE
    return _expand_profile_path(str(raw), env)


def youtube_profiles(yt_dir=None, cfg: Optional[Mapping] = None, env: Optional[Mapping[str, str]] = None) -> list:
    """🎬 유튜브 탭에 나란히 보여줄 채널 프로필 목록 (기본 maum → jjaljom → hasine 순).

    youtube-uploader/config.json 의 channels 가 있으면 그 값을 쓰고, 없거나 옛 형식이면
    내장 기본값(9226 chrome_youtube_profile / 9228 chrome_youtube_jjaljom_profile /
    9230 chrome_youtube_hasine_profile)으로 채운다.
    """
    ycfg = dict(cfg) if isinstance(cfg, Mapping) else read_youtube_config(yt_dir)
    raw_channels = ycfg.get("channels") if isinstance(ycfg.get("channels"), Mapping) else {}
    default_key = str(ycfg.get("default_profile") or YOUTUBE_PROFILE_DEFAULTS[0]["key"]).strip().lower()
    default_key = default_key or YOUTUBE_PROFILE_DEFAULTS[0]["key"]

    entries: list = []
    seen: set = set()
    for base in YOUTUBE_PROFILE_DEFAULTS:
        key = base["key"]
        entry = dict(base)
        over = raw_channels.get(key)
        if isinstance(over, Mapping):
            entry.update({k: v for k, v in over.items() if v is not None})
        entries.append(entry)
        seen.add(key)
    for k, over in raw_channels.items():
        key = str(k).strip().lower()
        if not key or key in seen or not isinstance(over, Mapping):
            continue
        entry = dict(YOUTUBE_PROFILE_DEFAULTS[0])
        entry.pop("port", None)
        entry["debug_url"] = ""
        entry["label"] = key
        entry["expected_channel"] = []
        entry.update({kk: v for kk, v in over.items() if v is not None})
        entry["key"] = key
        entries.append(entry)
        seen.add(key)

    # 옛 형식(채널 맵 없음): 기본 프로필은 최상위 chrome_debug_url · chrome_profile_dir 를 따른다.
    if not raw_channels:
        for entry in entries:
            if entry["key"] == default_key:
                if ycfg.get("chrome_debug_url"):
                    entry["debug_url"] = str(ycfg["chrome_debug_url"])
                    entry.pop("port", None)
                if ycfg.get("chrome_profile_dir"):
                    entry["chrome_profile_dir"] = str(ycfg["chrome_profile_dir"])
                if ycfg.get("account_email_hint"):
                    entry["account_email_hint"] = str(ycfg["account_email_hint"])

    out: list = []
    for entry in entries:
        debug_url = str(entry.get("debug_url") or entry.get("chrome_debug_url") or "").strip()
        port_i = 0
        port_raw = entry.get("port")
        if isinstance(port_raw, int) and not isinstance(port_raw, bool) and port_raw > 0:
            port_i = int(port_raw)
        if not port_i:
            m = re.search(r":(\d+)", debug_url)
            if m:
                try:
                    port_i = int(m.group(1))
                except ValueError:
                    port_i = 0
        if not port_i:
            port_i = YOUTUBE_DEFAULT_PORT
        if not debug_url:
            debug_url = f"http://127.0.0.1:{port_i}"
        raw_dir = str(entry.get("chrome_profile_dir") or YOUTUBE_DEFAULT_PROFILE)
        expected_raw = entry.get("expected_channel")
        if expected_raw is None:
            expected_raw = entry.get("expected_channel_contains")
        if isinstance(expected_raw, str):
            expected_list = [expected_raw.strip()] if expected_raw.strip() else []
        elif isinstance(expected_raw, (list, tuple)):
            expected_list = [str(x).strip() for x in expected_raw if str(x).strip()]
        else:
            expected_list = []
        prof_cfg = dict(ycfg)
        prof_cfg["chrome_debug_url"] = debug_url
        prof_cfg["chrome_profile_dir"] = raw_dir
        if entry.get("account_email_hint"):
            prof_cfg["account_email_hint"] = str(entry["account_email_hint"])
        out.append({
            "key": str(entry.get("key") or ""),
            "label": str(entry.get("label") or (expected_list[0] if expected_list else entry.get("key") or "")),
            "port": port_i,
            "debug_url": debug_url,
            "chrome_profile_dir": raw_dir,
            "profile_dir": _expand_profile_path(raw_dir, env),
            "start_chrome_bat": str(entry.get("start_chrome_bat") or "start_chrome_youtube.bat"),
            "account_hint": str(entry.get("account_email_hint") or ""),
            "expected_channel": "·".join(expected_list) or "-",
            "expected_channel_list": expected_list,
            "expected_account": str(entry.get("expected_account") or "").strip(),
            "is_default": str(entry.get("key") or "") == default_key,
            "config": prof_cfg,
        })
    out.sort(key=lambda p: 0 if p["is_default"] else 1)
    if out and not any(p["is_default"] for p in out):
        out[0]["is_default"] = True
    return out


def youtube_default_profile(profiles) -> Optional[dict]:
    for p in profiles or []:
        if isinstance(p, Mapping) and p.get("is_default"):
            return dict(p)
    return dict(profiles[0]) if profiles else None


def youtube_alt_profile(profiles) -> Optional[dict]:
    """짤좀봐(jjaljom) 프로필 — 없으면 기본을 뺀 첫 번째 프로필."""
    profs = list(profiles or [])
    for p in profs:
        if isinstance(p, Mapping) and p.get("key") == YOUTUBE_ALT_PROFILE_KEY:
            return dict(p)
    for p in profs:
        if isinstance(p, Mapping) and not p.get("is_default"):
            return dict(p)
    return None


def youtube_hasine_profile(profiles) -> Optional[dict]:
    """하씨네 장터(hasine) 프로필 — 없으면 None."""
    for p in profiles or []:
        if isinstance(p, Mapping) and p.get("key") == YOUTUBE_HASINE_PROFILE_KEY:
            return dict(p)
    return None


def youtube_job_profile_key(job, profiles=None) -> str:
    """작업 JSON 이 향하는 프로필 key (profile 또는 cdp_port, 없으면 기본 프로필)."""
    profs = list(profiles) if profiles else youtube_profiles()
    default_key = next((p["key"] for p in profs if p.get("is_default")), YOUTUBE_PROFILE_DEFAULTS[0]["key"])
    if not isinstance(job, Mapping):
        return default_key
    name = job.get("profile")
    if isinstance(name, str) and name.strip():
        key = name.strip().lower()
        return default_key if key == "default" else key
    port = job.get("cdp_port")
    if isinstance(port, int) and not isinstance(port, bool):
        for p in profs:
            if p.get("port") == port:
                return p["key"]
    return default_key


def youtube_visibility_label(value) -> str:
    key = str(value or "").strip().lower()
    return YOUTUBE_VISIBILITY_LABELS.get(key, str(value or "-"))


def youtube_result_label(status) -> tuple:
    """결과 JSON 의 status → (태그 키, 한글 표시)."""
    key = str(status or "").strip().lower()
    return YOUTUBE_RESULT_LABELS.get(key, (key or "unknown", str(status or "결과 없음")))


def _expected_channel_text(value) -> str:
    if isinstance(value, (list, tuple)):
        parts = [str(x).strip() for x in value if str(x).strip()]
        return "·".join(parts) or "-"
    text = str(value or "").strip()
    return text or "-"


def collect_youtube_jobs(yt_dir, max_results: int = 20) -> YoutubeCollection:
    """youtube-uploader/jobs/{pending,done,failed,results} 를 읽어 화면에 보여줄 목록으로 정리한다."""
    collection = YoutubeCollection()
    if not yt_dir:
        collection.errors.append("youtube-uploader 폴더가 지정되지 않았습니다.")
        return collection
    yt = Path(yt_dir)
    if not is_youtube_dir(yt):
        collection.errors.append(f"youtube-uploader 폴더를 찾지 못했습니다: {yt}")
        return collection
    jobs_dir = yt / "jobs"
    pending_dir = jobs_dir / "pending"
    results_dir = jobs_dir / "results"

    def _list_json(directory: Path) -> list:
        try:
            return [
                p for p in directory.iterdir()
                if p.is_file() and p.suffix.lower() == ".json" and not p.name.startswith(".")
            ]
        except OSError:
            return []

    collection.done_count = len(_list_json(jobs_dir / "done"))
    collection.failed_count = len(_list_json(jobs_dir / "failed"))
    profiles = youtube_profiles(yt, read_youtube_config(yt))
    default_profile_key = next((p["key"] for p in profiles if p.get("is_default")), YOUTUBE_PROFILE_DEFAULTS[0]["key"])

    for path in _list_json(pending_dir):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        try:
            job = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(job, dict):
                raise ValueError("JSON 최상위가 객체가 아님")
        except Exception as exc:
            collection.errors.append(f"{path.name}: {type(exc).__name__}: {exc}")
            collection.pending.append(
                YoutubeJobEntry(
                    filename=path.name, job_id=path.stem, title="(JSON 읽기 실패)",
                    expected_channel="-", visibility="", visibility_label="-",
                    time_label=_fmt_mtime(mtime), updated_ts=mtime, ok=False,
                )
            )
            continue
        job_id = str(job.get("id") or path.stem)
        visibility = str(job.get("visibility") or "")
        collection.pending.append(
            YoutubeJobEntry(
                filename=path.name, job_id=job_id,
                title=str(job.get("title") or job_id).strip() or job_id,
                expected_channel=_expected_channel_text(job.get("expected_channel_contains")),
                visibility=visibility, visibility_label=youtube_visibility_label(visibility),
                time_label=_fmt_mtime(mtime), updated_ts=mtime, ok=True,
                profile=youtube_job_profile_key(job, profiles),
            )
        )
    collection.pending.sort(key=lambda e: (-e.updated_ts, e.filename))

    entries: list = []
    for path in _list_json(results_dir):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        try:
            res = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(res, dict):
                raise ValueError("JSON 최상위가 객체가 아님")
        except Exception as exc:
            collection.errors.append(f"{path.name}: {type(exc).__name__}: {exc}")
            entries.append(
                YoutubeResultEntry(
                    filename=path.name, job_id=path.stem, status="error", status_label="파일 오류",
                    channel_name="-", url="", error=f"{type(exc).__name__}: {exc}",
                    title="(JSON 읽기 실패)", time_label=_fmt_mtime(mtime), updated_ts=mtime,
                )
            )
            continue
        status_key, status_label = youtube_result_label(res.get("status"))
        channel = res.get("channel") if isinstance(res.get("channel"), dict) else {}
        channel_name = str(channel.get("name") or "").strip()
        if not channel_name:
            guard = res.get("guard") if isinstance(res.get("guard"), dict) else {}
            gch = guard.get("channel") if isinstance(guard.get("channel"), dict) else {}
            channel_name = str(gch.get("channel") or "").strip()
        err_text = " ".join(str(res.get("error") or "").split())
        finished_ts = _parse_iso_ts(res.get("finishedAt")) or _parse_iso_ts(res.get("startedAt"))
        time_label = format_iso_short(res.get("finishedAt") or res.get("startedAt")) or _fmt_mtime(mtime)
        entries.append(
            YoutubeResultEntry(
                filename=path.name, job_id=str(res.get("id") or path.stem),
                status=status_key, status_label=status_label, channel_name=channel_name or "-",
                url=str(res.get("url") or "").strip(), error=err_text[:160],
                title=str(res.get("title") or res.get("id") or path.stem).strip(),
                time_label=time_label, updated_ts=finished_ts if finished_ts is not None else mtime,
                profile=str(res.get("profile") or "").strip().lower(),
            )
        )
    entries.sort(key=lambda e: (-e.updated_ts, e.filename))
    if max_results and max_results > 0:
        entries = entries[:max_results]
    collection.results = entries
    collection.latest = entries[0] if entries else None
    return collection


def youtube_signature(yt_dir) -> tuple:
    """유튜브 폴더의 pending/done/failed/results 가 바뀌었는지 싸게 비교하는 서명."""
    if not yt_dir:
        return ()
    yt = Path(yt_dir)
    if not yt.is_dir():
        return ()
    parts = []
    for sub in ("pending", "done", "failed", "results"):
        directory = yt / "jobs" / sub
        items = []
        try:
            for entry in directory.iterdir():
                if entry.is_file() and not entry.name.startswith("."):
                    try:
                        st = entry.stat()
                        items.append((entry.name, st.st_mtime_ns, st.st_size))
                    except OSError:
                        continue
        except OSError:
            pass
        items.sort()
        parts.append(tuple(items))
    return tuple(parts)


def build_youtube_command(python_exe: str, yt_dir, args=()) -> list:
    return [str(python_exe), "-u", str(Path(yt_dir) / "youtube_runner.py"), *[str(a) for a in args]]


def _youtube_profile_flag_args(profile) -> list:
    """비기본 프로필이면 ['--profile', key]. 기본 프로필(None·'default'·maum)은 예전처럼 인자 없음."""
    if not profile:
        return []
    if isinstance(profile, str):
        key = profile.strip().lower()
        if key in ("", "default", YOUTUBE_PROFILE_DEFAULTS[0]["key"]):
            return []
        return ["--profile", key]
    if isinstance(profile, Mapping):
        if profile.get("is_default"):
            return []
        key = str(profile.get("key") or profile.get("name") or "").strip().lower()
        return ["--profile", key] if key else []
    return []


def build_youtube_upload_command(python_exe: str, yt_dir, profile=None) -> list:
    # youtube_runner.py 는 그대로 실행되고 자체적으로 git pull → 업로드 → 결과 push 를 한다.
    # 비기본 프로필(짤좀봐)은 --profile jjaljom 으로 그 프로필 작업만 처리한다.
    return build_youtube_command(python_exe, yt_dir, _youtube_profile_flag_args(profile))


def build_youtube_check_command(python_exe: str, yt_dir, profile=None) -> list:
    return build_youtube_command(python_exe, yt_dir, [*_youtube_profile_flag_args(profile), "--check"])


def build_youtube_git_pull_command(python_exe: str) -> list:
    # youtube_runner.git_pull() 을 그대로 써서 .runner_git.lock 직렬화·충돌 복구를 공유한다.
    code = "import sys; sys.path.insert(0, '.'); import youtube_runner as yr; yr.git_pull()"
    return [str(python_exe), "-u", "-c", code]


def open_youtube_chrome(
    yt_dir,
    cfg: Optional[dict] = None,
    env: Optional[Mapping[str, str]] = None,
    popen: Optional[Callable] = None,
    platform_name: Optional[str] = None,
    exists: Optional[Callable[[str], bool]] = None,
    cdp_checker: Optional[Callable[[int], bool]] = None,
    profile=None,
) -> tuple:
    """유튜브 전용 크롬을 띄운다. Windows 에서는 프로필별 start_chrome_*.bat 을 먼저 쓴다.

    profile 이 없으면 기존 동작 그대로(CDP 9226 · start_chrome_youtube.bat).
    profile 을 주면(프로필 dict 또는 key) 그 프로필의 포트·폴더·전용 bat 으로 띄운다.
    """
    yt = Path(yt_dir) if yt_dir else None
    if not is_youtube_dir(yt):
        return False, "youtube-uploader 폴더를 찾지 못했습니다 — [폴더 선택]으로 지정하세요."
    base_cfg = cfg if cfg is not None else read_youtube_config(yt)
    prof = None
    if profile is not None:
        if isinstance(profile, Mapping):
            prof = dict(profile)
        else:
            cands = youtube_profiles(yt, base_cfg, env=env)
            key = str(profile).strip().lower()
            prof = next((p for p in cands if p["key"] == key), None)
            if prof is None:
                return False, f"알 수 없는 유튜브 프로필: {profile}"
    ycfg = prof.get("config") if prof and isinstance(prof.get("config"), Mapping) else base_cfg
    port = int(prof["port"]) if prof else youtube_port(yt, ycfg)
    who = f"({prof['label']})" if prof and not prof.get("is_default") else ""
    check = cdp_checker or check_cdp
    if check(port):
        return True, f"유튜브 크롬{who}은 이미 실행 중입니다 (CDP {port})."
    plat = platform_name or os.name
    is_file = exists or os.path.isfile
    bat_name = (prof or {}).get("start_chrome_bat") or "start_chrome_youtube.bat"
    bat = yt / bat_name
    launcher = popen or subprocess.Popen
    if plat == "nt" and is_file(str(bat)):
        cmd = ["cmd", "/c", str(bat)]
        kwargs: dict = dict(
            cwd=str(yt), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        kwargs["creationflags"] = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        kwargs["close_fds"] = True
        try:
            launcher(cmd, **kwargs)
        except Exception as exc:
            return False, f"유튜브 크롬 실행 실패: {type(exc).__name__}: {exc}"
        return True, f"유튜브 크롬{who} 실행 중... ({bat.name}, CDP {port})"
    chrome = find_chrome_exe(env, exists=exists)
    if not chrome:
        return False, "Chrome 실행 파일을 찾지 못했습니다. Google Chrome 설치 또는 PATH를 확인하세요."
    profile_dir = (prof or {}).get("profile_dir") or youtube_profile_dir(ycfg, env)
    try:
        Path(profile_dir).mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    studio = str(ycfg.get("studio_url") or YOUTUBE_DEFAULT_STUDIO_URL)
    cmd = build_chrome_command(chrome, port, profile_dir, start_url=studio)
    kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if plat == "nt":
        kwargs["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        kwargs["close_fds"] = True
    else:
        kwargs["start_new_session"] = True
    try:
        launcher(cmd, **kwargs)
    except Exception as exc:
        return False, f"유튜브 크롬 실행 실패: {type(exc).__name__}: {exc}"
    return True, f"유튜브 크롬{who} 실행 중... (CDP {port}, 프로필 {profile_dir})"


def open_folder(path, runner: Optional[Callable] = None, platform_name: Optional[str] = None, exists: Optional[Callable] = None) -> tuple:
    """탐색기(Finder/xdg-open)로 폴더를 연다. 없으면 False 와 안내 메시지."""
    p = Path(path) if path else None
    is_dir = exists or (lambda x: Path(x).is_dir())
    if p is None or not is_dir(str(p)):
        return False, f"폴더를 찾을 수 없습니다: {path}"
    plat = platform_name or os.name
    try:
        if runner is not None:
            runner(str(p))
        elif plat == "nt":
            os.startfile(str(p))  # type: ignore[attr-defined]
        elif plat == "darwin":
            subprocess.Popen(["open", str(p)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["xdg-open", str(p)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:
        return False, f"폴더를 열지 못했습니다: {type(exc).__name__}: {exc}"
    return True, f"폴더 열기: {p}"


# ------------------------------------------------------------------ 바탕화면 바로가기


def _ps_quote(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def build_shortcut_script(
    shortcut_name: str,
    target_path: str,
    arguments: str,
    working_dir: str,
    description: str = "네이버 블로그 러너",
    desktop_dir: Optional[str] = None,
    icon_location: Optional[str] = None,
) -> str:
    if desktop_dir:
        desktop_line = f"$desktop = {_ps_quote(desktop_dir)}"
    else:
        desktop_line = (
            "$desktop = [Environment]::GetFolderPath('Desktop')\n"
            "if ([string]::IsNullOrWhiteSpace($desktop)) { $desktop = Join-Path $env:USERPROFILE 'Desktop' }"
        )
    icon_line = ""
    if icon_location:
        icon_line = f"$lnk.IconLocation = {_ps_quote(str(icon_location) + ',0')}\n"
    return (
        "$ErrorActionPreference = 'Stop'\n"
        "$ws = New-Object -ComObject WScript.Shell\n"
        f"{desktop_line}\n"
        f"$lnkPath = Join-Path $desktop {_ps_quote(shortcut_name)}\n"
        "$lnk = $ws.CreateShortcut($lnkPath)\n"
        f"$lnk.TargetPath = {_ps_quote(target_path)}\n"
        f"$lnk.Arguments = {_ps_quote(arguments)}\n"
        f"$lnk.WorkingDirectory = {_ps_quote(working_dir)}\n"
        "$lnk.WindowStyle = 1\n"
        f"$lnk.Description = {_ps_quote(description)}\n"
        f"{icon_line}"
        "$lnk.Save()\n"
        "Write-Output $lnkPath\n"
    )


def encode_ps_command(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def create_desktop_shortcut(
    root_dir: Optional[Path] = None,
    python_exe: Optional[str] = None,
    desktop_dir: Optional[str] = None,
    shortcut_name: str = DEFAULT_SHORTCUT_NAME,
    runner: Optional[Callable] = None,
    platform_name: Optional[str] = None,
    exists: Optional[Callable[[str], bool]] = None,
) -> tuple:
    """바탕화면에 '네이버 블로그 러너' 바로가기(.lnk → pythonw naver_blog_gui.pyw)를 만든다."""
    root = Path(root_dir).resolve() if root_dir else ROOT
    plat = platform_name or os.name
    if runner is None and plat != "nt":
        return False, "바탕화면 바로가기는 Windows에서만 만들 수 있습니다."
    is_file = exists or os.path.isfile
    py = str(python_exe or sys.executable)
    pythonw = _sibling_exe(py, "pythonw.exe")
    launcher = pythonw if is_file(pythonw) else py
    script_path = str(root / "naver_blog_gui.pyw")
    arguments = f'"{script_path}"'
    script = build_shortcut_script(
        shortcut_name=shortcut_name,
        target_path=launcher,
        arguments=arguments,
        working_dir=str(root),
        desktop_dir=desktop_dir,
    )
    cmd = [
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-EncodedCommand",
        encode_ps_command(script),
    ]
    if runner is not None:
        try:
            res = runner(cmd)
        except Exception as exc:
            return False, f"바로가기를 만들지 못했습니다: {type(exc).__name__}: {exc}"
    else:
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                creationflags=CREATE_NO_WINDOW,
            )
        except FileNotFoundError:
            return False, "PowerShell(powershell.exe)을 찾지 못했습니다."
        except Exception as exc:
            return False, f"바로가기를 만들지 못했습니다: {type(exc).__name__}: {exc}"

    rc = getattr(res, "returncode", 0)
    out = (getattr(res, "stdout", "") or "").strip()
    err = (getattr(res, "stderr", "") or "").strip()
    if rc != 0:
        detail = err or out
        return False, "바로가기를 만들지 못했습니다" + (f": {detail}" if detail else f" (코드 {rc})")
    lnk_path = out.splitlines()[-1].strip() if out else shortcut_name
    return True, f"바탕화면에 바로가기를 만들었습니다: {lnk_path}\n  대상: {launcher} {arguments}"
