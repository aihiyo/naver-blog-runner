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


def resolve_profile_dir(account: str, cfg: Optional[dict] = None, env: Optional[Mapping[str, str]] = None) -> str:
    """크롬 사용자 프로필 경로 (start_chrome_*.bat 과 같은 위치)."""
    cfg = cfg or {}
    env_map = os.environ if env is None else env
    profiles = cfg.get("account_profiles") or {}
    raw = profiles.get(account)
    if not raw:
        if account == DEFAULT_ACCOUNTS[0]:
            raw = r"%LOCALAPPDATA%\NaverBlogRunner\chrome-profile"
        else:
            raw = r"%LOCALAPPDATA%\NaverBlogRunner\chrome-profile-" + str(account)
    expanded = expand_env_vars(str(raw), env_map)
    if "%" in expanded:
        local = _env_get(env_map, "LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        expanded = _WINVAR_RE.sub(
            lambda m: local if m.group(1).lower() == "localappdata" else m.group(0), expanded
        )
    return expanded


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

    def _popen_kwargs(self) -> dict:
        kw: dict = dict(
            cwd=str(self.root_dir),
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

    def run_oneshot(self, key: str, cmd: list, label: str = "", source: str = SOURCE_SYSTEM) -> bool:
        label = label or key
        with self._lock:
            if self._closed:
                return False
            proc = self._oneshots.get(key)
            if proc is not None and proc.poll() is None:
                self.emit("log", source=source, text=system_line(f"{label} 이(가) 이미 진행 중입니다."))
                return False
            try:
                proc = self._popen(list(cmd), **self._popen_kwargs())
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
        if rc == 0:
            self.emit("log", source=source, text=system_line(f"{label} 완료", "INFO"))
        else:
            self.emit(
                "log",
                source=source,
                text=system_line(f"{label} 종료 (코드 {rc}) — 위 로그를 확인하세요.", "WARN"),
            )
        self.emit("oneshot", key=key, running=False, rc=rc)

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
