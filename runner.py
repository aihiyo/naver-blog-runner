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
import atexit
import contextlib
import json
import os
import random
import re
import subprocess
import sys
import threading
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

# 같은 계정 러너가 2개 떠서 같은 크롬 창에 이중 타이핑하는 사고를 막는 계정별 단일 인스턴스 락
# (logs/.runner_{account}.lock — 계정 러너가 이미 살아 있으면 새 프로세스는 경고만 남기고 종료)
ACCOUNT_LOCK_EXIT_CODE = 3     # '이미 같은 계정 러너가 실행 중' 으로 종료할 때의 종료 코드 (42=재시작과 구분)
ACCOUNT_LOCK_UNSURE_WAIT_SECONDS = 1.5   # 잠금 파일이 막 만들어져 PID 가 아직 안 적힌 경우 잠깐 기다린다

# 노트북 전체에서 '한 번에 한 편씩' — 계정이 달라도 에디터 작성·링크 발급은 순서대로
# (logs/.runner_write.lock — 한 계정이 임시저장/발행을 끝낼 때까지 다른 계정 러너는 대기)
WRITE_LOCK = LOGS / ".runner_write.lock"
WRITE_LOCK_WAIT_SECONDS = 1800         # 이 시간까지 기다려도 못 잡으면 이번 차례는 건너뛴다(작업은 pending 에 그대로)
WRITE_LOCK_POLL_SECONDS = 1.5          # 대기 중 다시 시도하는 간격
WRITE_LOCK_STALE_SECONDS = 1200        # 이만큼 갱신이 없으면 잡고 있는 프로세스가 멈춘 것으로 본다
WRITE_LOCK_HEARTBEAT_SECONDS = 20      # 잡고 있는 동안 잠금 파일 mtime 을 이 간격으로 갱신
WRITE_LOCK_UNSURE_WAIT_SECONDS = 3.0   # 잠금 파일이 막 만들어져 PID 가 아직 안 적힌 경우
WRITE_LOCK_YIELD_SECONDS = 5           # 한 편 끝나면 잠깐 비켜 줘서 다른 계정이 다음 차례를 잡게 한다

LOG_TAG = ""                   # --account 로 실행하면 로그 줄 앞에 계정 이름을 붙인다

# 본문에서 쇼핑커넥트 제휴 링크가 들어갈 자리를 표시하는 문구 (brand_connect.py 와 같은 값)
AFFILIATE_PLACEHOLDER = "[여기에 쇼핑커넥트 상품 링크 삽입]"
AFFILIATE_PLACEHOLDER_FAILED = "[여기에 쇼핑커넥트 상품 링크 삽입 (자동 발급 실패 - 수동 삽입 필요)]"
# 본문에 적힌 자리 문구를 찾는다. 뒤에 '(…실패…)' 가 붙은 형태도 같은 자리로 본다.
AFFILIATE_PLACEHOLDER_RE = re.compile(r"\[여기에\s*쇼핑커넥트\s*상품\s*링크\s*삽입[^\]]*\]")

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
        # encoding 을 지정하지 않으면 Windows 로캘(cp949)로 디코딩하다 git 의 UTF-8 한글
        # 출력(커밋 메시지·파일 이름 등)에서 UnicodeDecodeError 가 난다.
        out = subprocess.run(
            ["git", *args], cwd=str(ROOT), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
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


# ---------------------------------------------------------------- 프로세스 확인

def _pid_alive(pid: int) -> bool:
    """PID 가 살아 있는지 확인한다.

    Windows 에서 os.kill(pid, 0) 은 신호를 보내는 대신 프로세스를 종료시킬 수 있어 쓰지 않고,
    ctypes 로 OpenProcess + GetExitCodeProcess 를 본다. 판단이 안 되면 '살아 있다'로 본다(이중 실행 방지가 우선).
    """
    if not isinstance(pid, int) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
        except Exception:
            return True
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                # 권한이 없을 뿐 프로세스는 살아 있는 경우
                return ctypes.get_last_error() == ERROR_ACCESS_DENIED
            try:
                code = wintypes.DWORD()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return True
                return code.value == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _process_start_token(pid: int) -> str:
    """프로세스가 시작된 시각 지문. 잠금을 남긴 PID 를 다른 프로세스가 재사용했는지 가려낸다.

    못 구하면 빈 문자열(이때는 PID 생존 여부만 본다).
    """
    if not isinstance(pid, int) or pid <= 0:
        return ""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetProcessTimes.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
            ]
            kernel32.GetProcessTimes.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return ""
            try:
                created = wintypes.FILETIME()
                exited = wintypes.FILETIME()
                kernel = wintypes.FILETIME()
                user = wintypes.FILETIME()
                if not kernel32.GetProcessTimes(
                    handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)
                ):
                    return ""
                return f"win:{created.dwHighDateTime:08x}{created.dwLowDateTime:08x}"
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return ""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    # comm(프로세스 이름)에 괄호·공백이 들어갈 수 있어 마지막 ')' 뒤부터 필드를 센다. 22번째 필드가 starttime
    fields = stat.rsplit(")", 1)[-1].split()
    if len(fields) < 20:
        return ""
    return f"posix:{fields[19]}"


# ---------------------------------------------------------------- 계정별 단일 인스턴스 락

def account_lock_path(account: str) -> Path:
    """계정 러너 잠금 파일 경로 (logs/.runner_{account}.lock)."""
    safe = re.sub(r"[^0-9A-Za-z._-]+", "_", (account or "").strip()) or "all"
    return LOGS / f".runner_{safe}.lock"


def _read_lock(path: Path) -> tuple[int, str]:
    """잠금 파일에서 (PID, 시작 지문) 을 읽는다. 깨져 있으면 (0, '')."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0, ""
    parts = text.split()
    pid = int(parts[0]) if parts and parts[0].isdigit() else 0
    token = parts[1] if len(parts) > 1 else ""
    return pid, token


def _holder_state(path: Path) -> str:
    """잠금을 잡고 있는 주인이 살아 있는지: 'alive' / 'stale'(죽었거나 PID 재사용) / 'unknown'(내용 없음)."""
    pid, token = _read_lock(path)
    if not pid:
        return "unknown"
    if not _pid_alive(pid):
        return "stale"
    if token:
        live = _process_start_token(pid)
        if live and live != token:
            return "stale"   # PID 만 같고 다른 프로세스 — 남은 잠금
    return "alive"


def _write_lock_file(path: Path, note: str = "") -> bool:
    """락 파일을 원자적으로(O_EXCL) 만든다. 이미 있으면 False."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    except OSError as exc:
        log(f"잠금 파일을 만들지 못했습니다({exc}): {path.name}", "WARN")
        return False
    try:
        token = _process_start_token(os.getpid())
        os.write(fd, f"{os.getpid()} {token} {now_iso()} {note}\n".encode("utf-8"))
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    return True


def _remove_lock_if_mine(path: Path) -> None:
    pid, _ = _read_lock(path)
    if pid and pid != os.getpid():
        return
    try:
        path.unlink()
    except OSError:
        pass


def account_lock_files() -> list[Path]:
    """계정 러너 잠금 파일들(logs/.runner_{account}.lock). git·쓰기 잠금은 뺀다."""
    if not LOGS.exists():
        return []
    skip = {GIT_LOCK.name, WRITE_LOCK.name}
    return sorted(p for p in LOGS.glob(".runner_*.lock") if p.name not in skip)


def _conflicting_runner_lock(key: str, path: Path) -> tuple[str, int] | None:
    """지금 살아 있는, 나와 부딪히는 러너 잠금을 찾는다.

    같은 계정 잠금이거나, 한쪽이 계정 구분 없이 전체 jobs 를 도는 'all' 잠금이면 부딪힌다.
    """
    for other in account_lock_files():
        if _holder_state(other) != "alive":
            continue
        other_key = other.name[len(".runner_"):-len(".lock")]
        if other == path or key == "all" or other_key == "all":
            pid, _ = _read_lock(other)
            return other_key, pid
    return None


def acquire_account_lock(account: str) -> tuple[bool, str]:
    """같은 계정 러너가 이미 돌고 있으면 (False, 이유) 를 돌려준다. 새 프로세스는 이때 바로 종료한다.

    잠금 파일이 남아 있어도 그 PID 가 죽었거나(PID 재사용 포함) 내용이 비어 있으면
    오래된 잠금으로 보고 회수한 뒤 새로 잡는다. --account 없이 돌리는 러너는 'all' 로 잡아
    모든 계정 러너와 서로 배타적으로 동작한다.
    """
    key = (account or "").strip() or "all"
    path = account_lock_path(key)
    started = time.time()
    while True:
        found = _conflicting_runner_lock(key, path)
        if found:
            other_key, pid = found
            if other_key == key:
                why = f"이미 {key} 계정 러너가 실행 중입니다(PID {pid})"
            elif other_key == "all":
                why = f"이미 계정 구분 없이 전체 작업을 도는 러너가 실행 중입니다(PID {pid})"
            else:
                why = f"이미 {other_key} 계정 러너가 실행 중입니다(PID {pid}) — 둘을 같이 돌리면 같은 작업을 두 번 처리합니다"
            return False, why
        if _write_lock_file(path, note=key):
            return True, ""
        if not path.exists():
            # 파일을 아예 만들지 못했습니다(권한·경로 문제). 여기서 계속 돌면 영원히 반복한다.
            return False, f"계정 잠금 파일을 만들지 못했습니다: {path}"
        state = _holder_state(path)
        if state == "alive":
            pid, _ = _read_lock(path)
            return False, f"이미 {key} 러너가 실행 중입니다(PID {pid})"
        if state == "unknown":
            # 다른 프로세스가 파일만 만들고 PID 를 쓰기 전일 수 있다 — 잠깐 기다렸다 다시 본다.
            if time.time() - started < ACCOUNT_LOCK_UNSURE_WAIT_SECONDS:
                time.sleep(0.2)
                continue
            log(f"내용이 빈 계정 잠금 파일을 회수합니다: {path.name}", "WARN")
        else:
            log(f"남은 계정 잠금 파일을 회수합니다(프로세스 없음): {path.name}", "WARN")
        try:
            path.unlink()
        except OSError:
            pass


def release_account_lock(account: str) -> None:
    """내가 잡은 계정 잠금만 지운다."""
    _remove_lock_if_mine(account_lock_path((account or "").strip() or "all"))


# ---------------------------------------------------------------- 전역 쓰기 순차 락

_write_lock_held = False
_write_lock_heartbeat_stop: threading.Event | None = None


def _start_write_heartbeat() -> None:
    """잡고 있는 동안 잠금 파일 mtime 을 갱신해서 '죽은 잠금' 으로 오인되지 않게 한다."""
    global _write_lock_heartbeat_stop
    stop = threading.Event()
    _write_lock_heartbeat_stop = stop

    def beat() -> None:
        while not stop.wait(WRITE_LOCK_HEARTBEAT_SECONDS):
            try:
                os.utime(WRITE_LOCK, None)
            except OSError:
                return

    threading.Thread(target=beat, name="write-lock-heartbeat", daemon=True).start()


def _stop_write_heartbeat() -> None:
    global _write_lock_heartbeat_stop
    if _write_lock_heartbeat_stop is not None:
        _write_lock_heartbeat_stop.set()
        _write_lock_heartbeat_stop = None


def acquire_write_lock(
    wait_s: float = WRITE_LOCK_WAIT_SECONDS,
    poll_s: float = WRITE_LOCK_POLL_SECONDS,
    stale_s: float = WRITE_LOCK_STALE_SECONDS,
) -> bool:
    """노트북 전체에서 한 번에 한 편만 쓰도록 전역 쓰기 잠금을 잡는다.

    다른 러너가 잡고 있으면 (그 프로세스가 살아 있는 한) 끝날 때까지 기다린다.
    주인이 죽었거나 PID 가 재사용된 잠금은 회수한다. wait_s 안에 못 잡으면 False(이번 차례 건너뜀).
    """
    global _write_lock_held
    if _write_lock_held:
        return True   # 이미 내가 잡고 있다
    started = time.time()
    waiting_logged = False
    stuck_logged = False
    while True:
        if _write_lock_file(WRITE_LOCK, note="write"):
            _write_lock_held = True
            _start_write_heartbeat()
            return True
        if not WRITE_LOCK.exists():
            log("쓰기 잠금 파일을 만들지 못해 이번 주기에는 건너뜁니다(권한·경로 확인).", "ERROR")
            return False
        state = _holder_state(WRITE_LOCK)
        if state == "alive":
            pid, _ = _read_lock(WRITE_LOCK)
            try:
                age = time.time() - WRITE_LOCK.stat().st_mtime
            except OSError:
                age = 0.0
            if age > stale_s and not stuck_logged:
                log(
                    f"쓰기 잠금 주인(PID {pid})이 {int(age)}초째 갱신이 없습니다 — 멈춘 것 같지만, "
                    "이중 입력을 막기 위해 계속 기다립니다.",
                    "WARN",
                )
                stuck_logged = True
            if not waiting_logged:
                log(f"다른 계정 러너가 글을 쓰는 중(PID {pid}) — 임시저장이 끝날 때까지 순서를 기다립니다.")
                waiting_logged = True
        elif state == "unknown":
            try:
                age = time.time() - WRITE_LOCK.stat().st_mtime
            except OSError:
                age = 0.0
            if age > max(stale_s, WRITE_LOCK_UNSURE_WAIT_SECONDS):
                log(f"내용이 빈 쓰기 잠금 파일을 회수합니다: {WRITE_LOCK.name}", "WARN")
                try:
                    WRITE_LOCK.unlink()
                except OSError:
                    pass
                continue
            time.sleep(0.2)
            continue
        else:  # stale
            log(f"남은 쓰기 잠금을 회수합니다(프로세스 없음): {WRITE_LOCK.name}", "WARN")
            try:
                WRITE_LOCK.unlink()
            except OSError:
                pass
            continue
        if time.time() - started > wait_s:
            log(
                "쓰기 순서를 기다리다 시간이 다 돼 이번에는 건너뜁니다. "
                "(작업 파일은 jobs/pending/ 에 그대로 있습니다)",
                "ERROR",
            )
            return False
        time.sleep(poll_s)


def release_write_lock() -> None:
    """내가 잡은 전역 쓰기 잠금을 놓는다(다른 프로세스 것이면 그대로 둔다)."""
    global _write_lock_held
    _stop_write_heartbeat()
    _remove_lock_if_mine(WRITE_LOCK)
    _write_lock_held = False


@contextlib.contextmanager
def write_lock(wait_s: float = WRITE_LOCK_WAIT_SECONDS):
    """한 편 작성하는 동안만 잡는 전역 쓰기 잠금."""
    acquired = acquire_write_lock(wait_s=wait_s)
    try:
        yield acquired
    finally:
        if acquired:
            release_write_lock()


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
        elif t in ("link", "url", "affiliate"):
            # 링크(카드) 한 줄. 보통은 제휴 링크 자동 삽입이 만들어 준다.
            blocks.append({"type": "link", "url": str(raw.get("url") or raw.get("text") or "")})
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


# ---------------------------------------------------------------- 쇼핑커넥트 제휴 링크 자동 삽입

def block_texts(block: dict) -> list[str]:
    """블록 하나에 들어 있는 모든 글자 조각(문단·목록 항목·표 칸)."""
    t = (block or {}).get("type")
    if t in ("p", "h", "quote"):
        return [str(block.get("text") or "")]
    if t == "link":
        return [str(block.get("url") or block.get("text") or "")]
    if t == "list":
        return [str(x) for x in (block.get("items") or [])]
    if t == "table":
        return [str(c) for row in (block.get("rows") or []) for c in row]
    return []


def _affiliate_placeholder_re(placeholder: str = ""):
    pat = AFFILIATE_PLACEHOLDER_RE.pattern
    ph = (placeholder or "").strip()
    if ph and ph != AFFILIATE_PLACEHOLDER:
        pat = re.escape(ph) + "|" + pat
    return re.compile(pat)


def find_affiliate_placeholders(blocks: list[dict], placeholder: str = "") -> list[int]:
    """본문 블록 중 제휴 링크 자리 문구가 들어 있는 블록 번호."""
    rx = _affiliate_placeholder_re(placeholder)
    out: list[int] = []
    for i, block in enumerate(blocks or []):
        if any(rx.search(text) for text in block_texts(block)):
            out.append(i)
    return out


def substitute_affiliate_placeholder(
    blocks: list[dict], url: str = "", failed: bool = False, placeholder: str = ""
) -> tuple[list[dict], int]:
    """본문의 자리 문구를 발급받은 링크로 바꾼다. (새 본문, 바꿔 넣은 개수)

    - 블록 전체가 자리 문구 하나뿐인 인용구·문단은 링크 블록으로 바꿔 준다.
      (스마트에디터에서는 URL 단독 줄이 링크 카드가 되므로 인용구 안에 넣지 않는다)
    - 문장 사이에 섞여 있으면 그 자리에 URL 문자열만 끼워 넣는다.
    - failed=True 면 문구를 '(자동 발급 실패 - 수동 삽입 필요)' 형태로 남긴다.
    """
    rx = _affiliate_placeholder_re(placeholder)
    fill = AFFILIATE_PLACEHOLDER_FAILED if failed else (url or "")
    out: list[dict] = []
    replaced = 0
    for raw in blocks or []:
        block = dict(raw)
        t = block.get("type")
        if t in ("p", "h", "quote"):
            text = str(block.get("text") or "")
            hits = rx.findall(text)
            if hits:
                replaced += len(hits)
                if not failed and url and not rx.sub("", text).strip():
                    out.append({"type": "link", "url": url})
                    continue
                block["text"] = rx.sub(fill, text)
        elif t == "link":
            value = str(block.get("url") or block.get("text") or "")
            hits = rx.findall(value)
            if hits:
                replaced += len(hits)
                block.pop("text", None)
                block["url"] = "" if failed else url
        elif t == "list":
            items = []
            for item in block.get("items") or []:
                s = str(item)
                hits = rx.findall(s)
                if hits:
                    replaced += len(hits)
                    s = rx.sub(fill, s)
                items.append(s)
            block["items"] = items
        elif t == "table":
            rows = []
            for row in block.get("rows") or []:
                cells = []
                for cell in row:
                    s = str(cell)
                    hits = rx.findall(s)
                    if hits:
                        replaced += len(hits)
                        s = rx.sub(fill, s)
                    cells.append(s)
                rows.append(cells)
            block["rows"] = rows
        out.append(block)
    return out, replaced


def affiliate_spec(job: dict) -> dict:
    """작업 JSON 의 affiliate_product 를 표준형으로. brand_connect 를 못 쓰면 직접 읽는다."""
    raw = (job or {}).get("affiliate_product")
    if not raw:
        return {}
    try:
        import brand_connect

        return brand_connect.normalize_affiliate_spec(raw)
    except Exception as exc:
        log(f"brand_connect 를 불러오지 못했습니다: {type(exc).__name__}: {exc}", "WARN")
        if isinstance(raw, str):
            return {
                "query": raw.strip(),
                "product_name": "",
                "product_url": "",
                "product_ids": [],
                "tokens": [],
                "placeholder": AFFILIATE_PLACEHOLDER,
            }
        if isinstance(raw, dict):
            return {
                "query": str(raw.get("query") or ""),
                "product_name": str(raw.get("product_name") or ""),
                "product_url": str(raw.get("product_url") or ""),
                "product_ids": [],
                "tokens": [],
                "min_price": raw.get("min_price") or raw.get("expected_price") or None,
                "placeholder": str(raw.get("placeholder") or AFFILIATE_PLACEHOLDER),
            }
        return {}


def resolve_affiliate_target(job: dict) -> tuple[str, str]:
    """링크 발급에 쓸 (발급 계정, 글 계정).

    - 작업 JSON 에 affiliate_account 가 있으면 그 계정을 우선 시도한다.
    - 그 계정이 브랜드 커넥트 미가입(예: gkwlgh20)이면 moonikotin(포트 9222,
      스페이스 1018265485397984)으로 폴백한다.
    """
    post_account = job_account(job)
    wanted = str(job.get("affiliate_account") or "").strip() or post_account
    try:
        import brand_connect

        return brand_connect.resolve_affiliate_account(wanted), post_account
    except Exception:
        pass
    known = {"moonikotin", "gkwlgh0513"}
    if wanted not in known:
        return "moonikotin", post_account
    return wanted, post_account


def prepare_affiliate_link(job: dict, blocks: list[dict], cfg: dict | None = None, writer=None) -> tuple[list[dict], dict]:
    """본문의 제휴 링크 자리를 실제 naver.me 링크로 채운다. (새 본문, 결과 정보)

    발급에 실패해도 예외를 던지지 않는다. 자리 문구만 '(자동 발급 실패 - 수동 삽입 필요)' 로
    바꿔 두고 로그를 남긴 뒤, 임시저장은 그대로 진행한다.
    """
    job = job or {}
    blocks = list(blocks or [])
    info = {"status": "skipped", "url": "", "source": "", "message": "", "replaced": 0}
    spec = affiliate_spec(job)
    placeholder = (spec or {}).get("placeholder") or AFFILIATE_PLACEHOLDER
    hits = find_affiliate_placeholders(blocks, placeholder)
    if not spec:
        if hits:
            log("본문에 쇼핑커넥트 링크 자리 문구가 있지만 affiliate_product 설정이 없어 건너뜁니다.", "WARN")
            info["message"] = "affiliate_product 설정이 없습니다."
        return blocks, info
    if not hits:
        log("affiliate_product 는 있지만 본문에 자리 문구가 없어 링크를 넣지 않습니다.", "WARN")
        info["status"] = "no_placeholder"
        info["message"] = "본문에 쇼핑커넥트 링크 자리 문구가 없습니다."
        return blocks, info

    aff_account, post_account = resolve_affiliate_target(job)
    info["account"] = aff_account
    if aff_account != post_account:
        log(f"[{post_account}] 글 제휴 링크는 브랜드 커넥트 가입 계정 '{aff_account}' 크롬(CDP)으로 발급합니다.")
    # 글 계정과 발급 계정이 같은 크롬이면 그 브라우저의 새 탭을 쓰고, 다르면 그 계정 크롬 CDP 로 직접 붙는다
    page = getattr(writer, "page", None) if aff_account == post_account else None
    # 러너가 이미 쓰는 Playwright 인스턴스를 넘긴다 (같은 스레드에서 새로 start() 하면 asyncio 오류)
    pw = getattr(writer, "pw", None) if aff_account != post_account else None
    try:
        import brand_connect

        result = brand_connect.issue_affiliate_link(aff_account, spec, cfg, page=page, log_fn=log, pw=pw) or {}
    except Exception as exc:
        result = {"status": "failed", "url": "", "message": f"{type(exc).__name__}: {exc}"}
        log(f"[{post_account}] 쇼핑커넥트 링크 발급 중 오류: {type(exc).__name__}: {exc}", "WARN")

    url = str(result.get("url") or "")
    if result.get("status") == "ok" and url:
        new_blocks, n = substitute_affiliate_placeholder(blocks, url=url, placeholder=placeholder)
        info.update(
            status="ok",
            url=url,
            source=result.get("source", ""),
            message=result.get("message", ""),
            replaced=n,
        )
        log(f"쇼핑커넥트 링크를 본문 {n}곳에 넣었습니다: {url}")
        return new_blocks, info

    new_blocks, n = substitute_affiliate_placeholder(blocks, failed=True, placeholder=placeholder)
    msg = result.get("message") or "쇼핑커넥트 링크 자동 발급 실패"
    info.update(status=result.get("status") or "failed", url="", source="", message=msg, replaced=n)
    log(f"쇼핑커넥트 링크 자동 발급 실패 — 자리 문구만 남기고 임시저장을 진행합니다: {msg}", "WARN")
    return new_blocks, info


# ---------------------------------------------------------------- 브라우저

# Playwright Sync API 는 한 스레드에서 sync_playwright().start() 로 연 이벤트 루프를
# stop() 하기 전까지 '실행 중'으로 표시한다. 그래서 같은 스레드에서 stop() 없이
# start() 를 두 번째로 부르면 아래 오류가 난다 (2026-12-15 · 2026-12-24 발생).
#   Error: It looks like you are using Playwright Sync API inside the asyncio loop.
# 원인: keep_browser_open=True 라서 직접 띄운 크롬(owns_browser)을 다음 주기에도 열어 두면
#       이전 주기의 Playwright 인스턴스가 살아 있고, 다음 주기 Browser.open() 이 다시
#       start() 를 부르며 충돌한다. 한 주기에 두 계정을 처리할 때(같은 스레드에서
#       Browser.open() 두 번)도 같다.
# 해결: 프로세스(스레드) 안에서 Playwright 인스턴스는 하나만 만들어 돌려쓴다.
#       직접 띄운 크롬은 다음 주기에도 그대로 다시 쓴다(_kept_browsers).
_pw_lock = threading.RLock()
_shared_pws: dict[int, object] = {}        # 스레드 id → SyncPlaywright (스레드마다 하나)
_kept_browsers: dict[str, "Browser"] = {}  # CDP 주소 → 다음 주기에도 쓸, 내가 띄운 크롬


def shared_playwright():
    """이 스레드에서 쓰는 Playwright Sync 인스턴스. 이미 있으면 새로 start() 하지 않고 재사용한다."""
    tid = threading.get_ident()
    with _pw_lock:
        pw = _shared_pws.get(tid)
        if pw is not None:
            return pw
        from playwright.sync_api import sync_playwright

        try:
            pw = sync_playwright().start()
        except Exception as exc:
            if "Sync API inside the asyncio loop" not in str(exc):
                raise
            # 다른 코드가 stop() 없이 남긴 '실행 중인 이벤트 루프' 표시 때문에 막힌 경우.
            # 그 표시만 지우고 한 번 더 시도한다 (Playwright 내부 greenlet 전환은 각자 처리한다).
            try:
                import asyncio

                asyncio._set_running_loop(None)
            except Exception:
                pass
            pw = sync_playwright().start()
        _shared_pws[tid] = pw
        return pw


def stop_shared_playwright() -> None:
    """이 스레드의 Playwright Sync 인스턴스를 닫는다. 다음에 shared_playwright() 를 부르면 새로 시작한다."""
    tid = threading.get_ident()
    with _pw_lock:
        pw = _shared_pws.pop(tid, None)
    if pw is not None:
        try:
            pw.stop()
        except Exception:
            pass


def _stop_playwright_if_idle() -> None:
    """열어 둔 크롬이 없으면 공유 Playwright 인스턴스를 정리한다 (다음 주기에 깨끗하게 새로 시작)."""
    with _pw_lock:
        idle = not _kept_browsers
    if idle:
        stop_shared_playwright()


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
            from playwright.sync_api import sync_playwright  # noqa: F401 (설치 여부 확인)
        except ImportError:
            raise SystemExit(
                "playwright 가 설치되어 있지 않습니다. 먼저 실행해 주세요:\n"
                "    python -m pip install -r requirements.txt"
            )

        # 프로세스 안에서 하나뿐인 Playwright 인스턴스를 돌려쓴다 (두 번째 start() 금지)
        self._pw = shared_playwright()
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

    def is_alive(self) -> bool:
        """열어 둔 크롬이 아직 살아 있는지 (다음 주기에 그대로 이어서 쓸 수 있는지)."""
        try:
            if self.context is None:
                return False
            pages = [p for p in self.context.pages if not p.is_closed()]
            if not pages:
                return False
            if self.page is None or self.page.is_closed():
                self.page = pages[0]
            return True
        except Exception:
            return False

    def close(self) -> None:
        # 미니 PC의 크롬에 붙은 경우(CDP)에는 그 창을 닫지 않고 연결만 끊는다.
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
        else:
            try:
                if self.browser is not None:
                    self.browser.close()
            except Exception:
                pass
        self.browser = None
        self.context = None
        self.page = None
        self._pw = None
        # Playwright 인스턴스는 공유하므로 여기서 stop() 하지 않는다.
        # 다 쓰고 나면 close_browsers() 가 _stop_playwright_if_idle() 로 정리한다.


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

# 표·인용구 컴포넌트는 항상 '.se-component' 기준 하나로만 센다.
# (.se-table-content 같은 내부 요소까지 같이 세면 표 1개가 2개로 잡힌다)
TABLE_SELECTOR = ".se-component.se-table"
TABLE_FALLBACK_SELECTOR = ".se-table"
QUOTE_SELECTOR = ".se-component.se-quotation"
QUOTE_FALLBACK_SELECTOR = ".se-quotation"
TEXT_SELECTOR = ".se-component.se-text"

# 네이버 스마트에디터 ONE 이 기본으로 넣는 표 크기
DEFAULT_TABLE_ROWS = 3
DEFAULT_TABLE_COLS = 3

# 현재 커서(선택 영역)가 어디에 있는지 읽는다.
# anchorNode 가 없거나(포커스 없음) 본문 문단(.se-component.se-text) 밖이면 inText=False.
CARET_JS = """() => {
    const out = { ok: false, inText: false, inTable: false, inQuote: false, tag: '', text: '' };
    const sel = window.getSelection();
    if (!sel || !sel.anchorNode) return out;
    let node = sel.anchorNode;
    if (node.nodeType === 3) node = node.parentElement;
    if (!node || !node.closest) return out;
    out.ok = true;
    out.tag = node.tagName || '';
    out.text = (node.textContent || '').trim().slice(0, 30);
    out.inTable = !!node.closest('.se-table');
    out.inQuote = !!node.closest('.se-quotation');
    out.inText = !!node.closest('.se-component.se-text');
    return out;
}"""

# 탈출 성공 판정: 선택 영역이 실제로 있고, 표/인용구 밖 본문 문단 안이며,
# (인자가 있으면) 그 컴포넌트보다 문서 뒤쪽일 때만 true.
CARET_FREE_AFTER_JS = """(root) => {
    const sel = window.getSelection();
    if (!sel || !sel.anchorNode) return false;
    let node = sel.anchorNode;
    if (node.nodeType === 3) node = node.parentElement;
    if (!node || !node.closest) return false;
    if (node.closest('.se-table, .se-quotation')) return false;
    const comp = node.closest('.se-component.se-text');
    if (!comp) return false;
    if (!root) return true;
    const base = root.closest ? (root.closest('.se-component') || root) : root;
    if (!base || base === comp) return false;
    return !!(base.compareDocumentPosition(comp) & 4);  // 4 = DOCUMENT_POSITION_FOLLOWING
}"""

# 클릭한 요소 안으로 커서가 실제로 들어갔는지
CARET_IN_JS = """(c) => {
    const sel = window.getSelection();
    if (!sel || !sel.anchorNode) return false;
    let node = sel.anchorNode;
    if (node.nodeType === 3) node = node.parentElement;
    return !!(node && c.contains && c.contains(node));
}"""

# 커서가 들어 있는 표/인용구 컴포넌트를 돌려준다 (없으면 null)
CARET_COMPONENT_JS = """() => {
    const sel = window.getSelection();
    if (!sel || !sel.anchorNode) return null;
    let node = sel.anchorNode;
    if (node.nodeType === 3) node = node.parentElement;
    if (!node || !node.closest) return null;
    return node.closest('.se-component.se-table, .se-component.se-quotation');
}"""

# c 가 b(컴포넌트)보다 문서 뒤쪽인지
AFTER_JS = """(c, b) => {
    const base = b && b.closest ? (b.closest('.se-component') || b) : b;
    return !!(base && base !== c && (base.compareDocumentPosition(c) & 4));
}"""


def table_geometry(rows: list[list[str]]) -> tuple[int, int]:
    """표 블록의 (행 수, 열 수). 열은 가장 긴 행을 기준으로 센다."""
    n_rows = len(rows or [])
    n_cols = max((len(r or []) for r in (rows or [])), default=0)
    return n_rows, n_cols


def table_row_shortfall(rows: list[list[str]], current_rows: int) -> int:
    """지금 표에 있는 행 수로 부족한 행이 몇 개인지."""
    need = table_geometry(rows)[0] - max(0, int(current_rows))
    return need if need > 0 else 0


def table_extra_columns(rows: list[list[str]], n_cols: int) -> int:
    """표 열 수를 넘는 칸(값)이 모두 몇 개인지."""
    total = 0
    for r in rows or []:
        extra = len(r or []) - max(0, int(n_cols))
        if extra > 0:
            total += extra
    return total


class LoginRequired(RuntimeError):
    pass


class ComponentEscapeError(RuntimeError):
    """표·인용구에서 커서를 빼내지 못했을 때. 본문이 칸 안으로 들어가는 것을 막으려고 저장을 중단한다."""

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
        # 2026-12-21: 문단 안에서 24자마다 Enter를 강제로 넣던 wrap_mobile_lines 사용 중단.
        # 네이버 에디터의 자동 줄바꿈과 겹쳐 단어 하나만 다음 줄로 떨어지는 문제가 있어,
        # 원고에 명시된 줄바꿈(\n)에서만 줄을 바꾼다. 문단은 에디터 자동 줄바꿈에 맡긴다.
        lines = str(text).split("\n")
        for i, line in enumerate(lines):
            line = line.strip()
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

    def _caret_info(self, frame) -> dict:
        """현재 커서가 어디에 있는지. anchorNode 가 없으면 ok=False (포커스 없음)."""
        blank = {"ok": False, "inText": False, "inTable": False, "inQuote": False, "tag": "", "text": ""}
        try:
            info = frame.evaluate(CARET_JS) or {}
        except Exception:
            return dict(blank)
        if not isinstance(info, dict):
            return dict(blank)
        out = dict(blank)
        for k in blank:
            out[k] = info.get(k, blank[k])
        return out

    def _caret_free(self, frame) -> bool:
        """커서가 표·인용구 바깥의 실제 본문 문단(.se-component.se-text) 안에 있을 때만 True.

        예전에는 anchorNode 가 null 이면 '표 밖'으로 오판해서 본문이 표 칸으로 들어갔다.
        이제는 선택 영역이 없으면 무조건 False 다.
        """
        info = self._caret_info(frame)
        return bool(info["ok"] and info["inText"] and not info["inTable"] and not info["inQuote"])

    def _caret_free_after(self, frame, el) -> bool:
        """커서가 el(표/인용구)보다 문서 뒤쪽 본문 문단에 있을 때만 True."""
        if el is None:
            return self._caret_free(frame)
        try:
            return bool(el.evaluate(CARET_FREE_AFTER_JS))
        except Exception:
            return False

    def _caret_in(self, el) -> bool:
        """클릭한 요소 안에 커서가 들어갔는지."""
        try:
            return bool(el.evaluate(CARET_IN_JS))
        except Exception:
            return False

    def _click_into(self, el) -> bool:
        """요소 안으로 커서가 실제로 들어갈 때까지 클릭 방법을 바꿔 시도한다."""
        for kind in ("element", "box", "paragraph"):
            try:
                if kind == "element":
                    el.click(timeout=3000)
                elif kind == "box":
                    el.scroll_into_view_if_needed(timeout=2000)
                    sleep_ms(80)
                    box = el.bounding_box()
                    if not box:
                        continue
                    self.page.mouse.click(
                        box["x"] + min(16, max(4, box["width"] / 2)),
                        box["y"] + min(14, max(4, box["height"] / 2)),
                    )
                else:
                    para = el.query_selector(".se-text-paragraph") or el
                    para.click(timeout=3000)
            except Exception:
                continue
            sleep_ms(140)
            if self._caret_in(el):
                return True
        return False

    def _click_text_component(self, comp) -> bool:
        """본문 문단 컴포넌트(.se-component.se-text) 안으로 커서를 넣는다."""
        if comp is None:
            return False
        para = None
        try:
            para = comp.query_selector(".se-text-paragraph") or comp
        except Exception:
            para = comp
        if self._click_into(para) or self._click_into(comp):
            return self._caret_in(comp)
        return False

    def _text_component_after(self, frame, el):
        """el 보다 문서 뒤쪽에 있는 첫 본문 문단 컴포넌트. (el=None 이면 마지막 문단)"""
        try:
            comps = frame.query_selector_all(TEXT_SELECTOR)
        except Exception:
            comps = []
        if not comps:
            return None
        if el is None:
            return comps[-1]
        for comp in comps:
            try:
                if comp.evaluate(AFTER_JS, el):
                    return comp
            except Exception:
                continue
        return None

    def _escape_after_element(self, frame, el) -> bool:
        """표/인용구(el) 바깥, 그 뒤쪽 본문 문단으로 커서를 옮긴다.

        성공 판정은 _caret_free_after (선택 영역이 있고 · 본문 문단 안이고 · el 뒤쪽) 로만 한다.
        표 위쪽 문단으로 올라가지 않도록 el 뒤쪽 문단만 대상으로 삼는다.
        """
        base = el
        try:
            if el is not None:
                base = el.evaluate_handle("e => e.closest('.se-component') || e").as_element() or el
        except Exception:
            base = el
        try:
            self.page.keyboard.press("Escape")
            sleep_ms(150)
        except Exception:
            pass
        if self._caret_free_after(frame, base):
            log("커서가 이미 컴포넌트 바깥 본문 문단에 있습니다.")
            return True

        # 1) 바로 뒤 본문 문단 클릭
        for _ in range(2):
            target = self._text_component_after(frame, base)
            if target is None:
                break
            if self._click_text_component(target) and self._caret_free_after(frame, base):
                log("컴포넌트 뒤 본문 문단으로 커서를 옮겼습니다.")
                return True
            self._wait(150)

        # 2) 컴포넌트 아래 빈 공간 클릭 → 새 문단
        if base is not None:
            try:
                base.scroll_into_view_if_needed(timeout=2000)
                sleep_ms(120)
                box = base.bounding_box()
                if box:
                    self.page.mouse.click(
                        box["x"] + min(60, max(20, box["width"] / 2)),
                        box["y"] + box["height"] + 45,
                    )
                    sleep_ms(300)
                    if self._caret_free_after(frame, base):
                        log("컴포넌트 아래 빈 공간을 클릭해 커서를 빼냈습니다.")
                        return True
                    target = self._text_component_after(frame, base)
                    if target and self._click_text_component(target) and self._caret_free_after(frame, base):
                        log("새로 생긴 문단으로 커서를 옮겼습니다.")
                        return True
            except Exception as exc:
                log(f"컴포넌트 아래 클릭 실패: {type(exc).__name__}: {exc}", "WARN")

        # 3) 키보드 폴백
        for keys in (["Control+End"], ["ArrowDown"], ["ArrowDown", "ArrowDown"]):
            try:
                self.page.keyboard.press("Escape")
                sleep_ms(80)
                for k in keys:
                    self.page.keyboard.press(k)
                    sleep_ms(150)
            except Exception:
                continue
            if self._caret_free_after(frame, base):
                log(f"키보드({'+'.join(keys)})로 커서를 빼냈습니다.")
                return True
            target = self._text_component_after(frame, base)
            if target and self._click_text_component(target) and self._caret_free_after(frame, base):
                return True

        # 4) 에디터 최하단 여백 클릭
        try:
            fbox = frame.frame_element().bounding_box()
            if fbox:
                self.page.mouse.click(
                    fbox["x"] + min(120, max(40, fbox["width"] / 2)),
                    fbox["y"] + fbox["height"] - 40,
                )
                sleep_ms(300)
                if self._caret_free_after(frame, base):
                    log("에디터 하단 여백 클릭으로 커서를 빼냈습니다.")
                    return True
                target = self._text_component_after(frame, base)
                if target and self._click_text_component(target) and self._caret_free_after(frame, base):
                    return True
        except Exception:
            pass

        log(f"표/인용구 탈출 실패 — 현재 커서: {self._caret_info(frame)}", "ERROR")
        return False

    def _ensure_caret_free(self, frame) -> bool:
        """블록을 쓰기 전에 커서가 본문 문단에 있는지 확인하고, 아니면 빼낸다."""
        if self._caret_free(frame):
            return True
        el = None
        try:
            handle = frame.evaluate_handle(CARET_COMPONENT_JS)
            el = handle.as_element() if handle else None
        except Exception:
            el = None
        if el is not None:
            log("커서가 표/인용구 안에 있어 다시 빼냅니다.", "WARN")
            return self._escape_after_element(frame, el)
        log(f"커서가 본문 문단 밖에 있습니다({self._caret_info(frame)}). 마지막 문단으로 옮깁니다.", "WARN")
        return self._caret_after_last_image(frame)

    def _caret_after_last_image(self, frame, el=None) -> bool:
        """마지막 이미지 뒤쪽 본문 문단으로 커서를 옮긴다."""
        base = el
        try:
            self.page.keyboard.press("Escape")
            sleep_ms(140)
            if base is None:
                imgs = frame.query_selector_all(".se-component.se-image, .se-component-image")
                base = imgs[-1] if imgs else None
            target = self._text_component_after(frame, base)
            if target and self._click_text_component(target) and self._caret_free_after(frame, base):
                return True
            if base is not None:
                try:
                    base.scroll_into_view_if_needed(timeout=2000)
                    sleep_ms(100)
                    box = base.bounding_box()
                    if box:
                        self.page.mouse.click(box["x"] + 20, box["y"] + box["height"] + 40)
                        sleep_ms(250)
                        if self._caret_free_after(frame, base):
                            return True
                        target = self._text_component_after(frame, base)
                        if target and self._click_text_component(target) and self._caret_free_after(frame, base):
                            return True
                except Exception:
                    pass
            self.page.keyboard.press("Control+End")
            sleep_ms(200)
            return self._caret_free(frame)
        except Exception:
            return False

    # -- 표 --------------------------------------------------------------
    @staticmethod
    def _cell_text(cell) -> str:
        try:
            return (cell.inner_text() or "").strip()
        except Exception:
            try:
                return (cell.text_content() or "").strip()
            except Exception:
                return ""

    def _components(self, frame, selector: str, fallback: str = "") -> list:
        """표/인용구 컴포넌트 목록. 컴포넌트 단위 선택자를 먼저 쓰고, 없을 때만 내부 요소 선택자로 떨어진다."""
        try:
            found = frame.query_selector_all(selector)
        except Exception:
            found = []
        if found:
            return found
        if fallback:
            try:
                return frame.query_selector_all(fallback)
            except Exception:
                return []
        return []

    def _wait_new_table(self, frame, before: int, timeout_ms: int = 5000):
        """표 버튼을 누른 뒤 새로 생긴 표 컴포넌트를 기다린다."""
        deadline = time.time() + timeout_ms / 1000.0
        while time.time() < deadline:
            tables = self._components(frame, TABLE_SELECTOR, TABLE_FALLBACK_SELECTOR)
            if len(tables) > before:
                sleep_ms(350)
                tables = self._components(frame, TABLE_SELECTOR, TABLE_FALLBACK_SELECTOR)
                return tables[-1] if tables else None
            sleep_ms(200)
        return None

    def _pick_table_grid_size(self, frame, want_rows: int, want_cols: int) -> bool:
        """표 버튼이 크기 선택 그리드를 열었을 때, 원하는 행×열 칸을 고른다.

        그리드 옆에 '5 x 3' 같은 크기 표시가 보이면 그 값을 읽어 원하는 크기일 때만 클릭하고,
        표시를 읽을 수 없으면 계산한 칸 위치(행 want_rows, 열 want_cols)를 클릭한다.
        """
        if want_rows < 1 or want_cols < 1:
            return False
        containers = [
            ".se-popup-table",
            "[class*='table-size']",
            "[class*='tableSize']",
            "[class*='table-grid']",
            "[class*='tableGrid']",
            ".se-table-picker",
        ]
        for sel in containers:
            try:
                boxes = frame.query_selector_all(sel)
            except Exception:
                continue
            for box in boxes:
                try:
                    if not box.is_visible():
                        continue
                    raw = box.query_selector_all("td, button, li, div[class*='cell']")
                except Exception:
                    continue
                rects = []
                for c in raw:
                    try:
                        if not c.is_visible():
                            continue
                        b = c.bounding_box()
                    except Exception:
                        continue
                    if not b or b["width"] < 8 or b["height"] < 8:
                        continue
                    rects.append((b, c))
                if len(rects) < want_rows * want_cols:
                    continue
                # 같은 줄(y)끼리 묶어 그리드로 본다
                rows: list[list] = []
                for b, c in sorted(rects, key=lambda t: (t[0]["y"], t[0]["x"])):
                    if rows and abs(rows[-1][0] - b["y"]) <= 3:
                        rows[-1][1].append((b, c))
                    else:
                        rows.append([b["y"], [(b, c)]])
                if len(rows) < want_rows:
                    continue
                cols_in_row = sorted(rows[want_rows - 1][1], key=lambda t: t[0]["x"])
                if len(cols_in_row) < want_cols:
                    continue
                b, cell = cols_in_row[want_cols - 1]
                try:
                    self.page.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
                    sleep_ms(220)
                    label_text = ""
                    for t in (box.inner_text() or "").split("\n"):
                        if "x" in t.lower() or "×" in t:
                            label_text += t + " "
                    m = re.search(r"(\d+)\s*[x\u00d7]\s*(\d+)", label_text, re.I)
                    if m and (int(m.group(1)), int(m.group(2))) != (want_rows, want_cols):
                        log(
                            f"표 크기 선택: 그리드 위치는 {want_rows}x{want_cols} 인데 표시는 "
                            f"{m.group(1)}x{m.group(2)} 라서 클릭하지 않습니다.",
                            "WARN",
                        )
                        continue
                    cell.click()
                    self._wait(500)
                    return True
                except Exception:
                    continue
        return False

    def _click_table_row_button(self, frame) -> bool:
        """표 툴바의 '행 추가/아래에 행 삽입' 버튼을 찾아 누른다."""
        containers = [
            ".se-table-toolbar",
            "[class*='table-toolbar']",
            "[class*='tableToolbar']",
            "[class*='se-table'] [class*='toolbar']",
        ]
        for sel in containers:
            try:
                boxes = frame.query_selector_all(sel)
            except Exception:
                continue
            for box in boxes:
                try:
                    if not box.is_visible():
                        continue
                except Exception:
                    continue
                try:
                    buttons = box.query_selector_all("button")
                except Exception:
                    continue
                for btn in buttons:
                    try:
                        label = " ".join(
                            filter(
                                None,
                                [
                                    btn.get_attribute("title") or "",
                                    btn.get_attribute("aria-label") or "",
                                    (btn.inner_text() or "").strip(),
                                ],
                            )
                        )
                    except Exception:
                        continue
                    if "행" in label and any(k in label for k in ("추가", "삽입", "아래")):
                        try:
                            btn.click()
                            return True
                        except Exception:
                            continue
        return False

    def _add_table_row(self, frame, tbl) -> bool:
        """표에 행 하나를 추가한다. 마지막 칸에서 Tab 이 안 되면 툴바 버튼을 쓴다."""
        def row_count() -> int:
            try:
                return len(tbl.query_selector_all("tr"))
            except Exception:
                return 0

        before = row_count()
        for _ in range(2):
            try:
                trs = tbl.query_selector_all("tr")
            except Exception:
                return False
            if not trs:
                return False
            cells = trs[-1].query_selector_all("td, th, .se-table-cell")
            if not cells:
                return False
            if not self._click_into(cells[-1]):
                break
            try:
                self.page.keyboard.press("Tab")
            except Exception:
                break
            self._wait(650)
            if row_count() > before:
                log(f"마지막 칸 Tab 으로 표에 행을 추가했습니다. ({before} → {row_count()}행)")
                return True
        if self._click_table_row_button(frame):
            self._wait(700)
            if row_count() > before:
                log(f"표 툴바로 행을 추가했습니다. ({before} → {row_count()}행)")
                return True
        return row_count() > before

    def _fill_table(self, frame, tbl, rows: list[list[str]], warnings: list[str]) -> list[list[str]]:
        """표 칸을 행·열 순서대로 채운다. 채우지 못한 남은 행을 돌려준다."""
        def all_trs():
            try:
                return tbl.query_selector_all("tr")
            except Exception:
                return []

        trs = all_trs()
        if not trs:
            warnings.append("표 행을 찾지 못했습니다.")
            return rows
        first_cells = trs[0].query_selector_all("td, th, .se-table-cell")
        if not first_cells:
            warnings.append("표 칸을 찾지 못했습니다.")
            return rows
        if not self._click_into(first_cells[0]):
            warnings.append("표 첫 칸으로 커서를 옮기지 못했습니다.")
            return rows
        n_cols = len(first_cells)
        log(f"표 칸 입력 시작: {len(rows)}행 × {n_cols}열")
        for r, row in enumerate(rows):
            trs = all_trs()
            if r >= len(trs):
                if not self._add_table_row(frame, tbl):
                    warnings.append(
                        f"표 {r + 1}행을 추가하지 못해 남은 {len(rows) - r}행은 문장으로 대신 넣었습니다."
                    )
                    return list(rows[r:])
                trs = all_trs()
                if r >= len(trs):
                    warnings.append(
                        f"표 {r + 1}행을 추가하지 못해 남은 {len(rows) - r}행은 문장으로 대신 넣었습니다."
                    )
                    return list(rows[r:])
            row_cells = trs[r].query_selector_all("td, th, .se-table-cell")
            if not row_cells:
                warnings.append(f"표 {r + 1}행의 칸을 찾지 못했습니다.")
                return list(rows[r:])
            for c, value in enumerate(row):
                text = str(value)
                tail = c >= len(row_cells)
                target = row_cells[-1] if tail else row_cells[c]
                if tail:
                    warnings.append(
                        f"표가 {n_cols}열이라 {r + 1}행 {c + 1}번째 값 '{text[:12]}'은 마지막 칸 뒤에 붙였습니다."
                    )
                if not self._click_into(target):
                    warnings.append(f"표 {r + 1}행 {c + 1}번째 칸으로 커서를 옮기지 못했습니다.")
                    continue
                try:
                    if tail or self._cell_text(target):
                        self.page.keyboard.press("End")
                        sleep_ms(40)
                    self.page.keyboard.insert_text(text)
                except Exception as exc:
                    warnings.append(f"표 {r + 1}행 {c + 1}번째 칸 입력 실패: {type(exc).__name__}")
                    continue
                sleep_ms(90)
                got = self._cell_text(target)
                if text.replace(" ", "") and text.replace(" ", "") not in got.replace(" ", ""):
                    warnings.append(
                        f"표 {r + 1}행 {c + 1}번째 칸 입력이 확인되지 않았습니다. (기대: {text[:12]} / 실제: {got[:12]})"
                    )
        log("표 칸 입력 완료")
        return []

    def insert_table(self, frame, rows: list[list[str]], warnings: list[str]) -> bool:
        """표를 넣고 칸을 다 채운 뒤 커서를 표 밖 본문 문단으로 빼낸다.

        표를 못 넣으면 False 를 돌려주고(문장 대체는 호출한 쪽이 한다),
        표는 들어갔는데 커서가 칸을 벗어나지 못하면 ComponentEscapeError 를 던져
        본문이 칸 안으로 들어간 임시저장이 생기지 않게 한다.
        """
        if not rows:
            return False
        # 2026-12-21: 실제 네이버 에디터(기본 3x3 표)에서는 4행부터 행 추가가 실패해 남은 행이
        # ' · ' 로 이은 문장으로 풀리는 일이 반복됐다. 원고 표는 3행 이하로 쓰는 게 안전하다.
        _n_rows, _n_cols = table_geometry(rows)
        if _n_rows > DEFAULT_TABLE_ROWS or _n_cols > DEFAULT_TABLE_COLS:
            log(
                f"표가 {_n_rows}행 x {_n_cols}열입니다. 네이버 기본 표는 {DEFAULT_TABLE_ROWS}x{DEFAULT_TABLE_COLS}라"
                f" 3x3을 넘는 부분은 행 추가에 실패하면 문장으로 대체됩니다. (원고 표는 3행 이하 권장)",
                "WARN",
            )
        before = len(self._components(frame, TABLE_SELECTOR, TABLE_FALLBACK_SELECTOR))
        # 표 아래에 빈 본문 문단을 미리 남긴다: Enter 2번 → ArrowUp 1번
        try:
            self.page.keyboard.press("Enter")
            sleep_ms(90)
            self.page.keyboard.press("Enter")
            sleep_ms(90)
            self.page.keyboard.press("ArrowUp")
            sleep_ms(90)
        except Exception:
            pass
        if not self._press_button(frame, TABLE_BUTTON_SELECTORS, "표", js_click=True):
            return False
        self._wait(700)
        confirm = self._first_visible(
            frame,
            [
                ".se-popup-table button[type='submit']",
                ".se-table-popup button[type='submit']",
                ".se-popup-table .se-popup-button-confirm",
            ],
        )
        if confirm:
            try:
                confirm.click()
                self._wait(400)
            except Exception:
                pass
        tbl = self._wait_new_table(frame, before, timeout_ms=1600)
        if tbl is None:
            # 크기 선택 그리드가 뜬 경우에만 원하는 크기 칸을 고른다
            if self._pick_table_grid_size(frame, len(rows), max(table_geometry(rows)[1], 1)):
                tbl = self._wait_new_table(frame, before, timeout_ms=4000)
        if tbl is None:
            try:
                self.page.keyboard.press("Escape")
            except Exception:
                pass
            return False
        try:
            log(f"표가 들어갔습니다. 기본 {len(tbl.query_selector_all('tr'))}행")
        except Exception:
            pass

        leftover = self._fill_table(frame, tbl, rows, warnings)
        if leftover:
            if not self._escape_after_element(frame, tbl):
                raise ComponentEscapeError(
                    "표에서 커서가 빠져나오지 않아 본문 작성을 멈췄습니다. "
                    "본문이 표 칸으로 들어가는 것을 막으려고 임시저장하지 않습니다."
                )
            for row in leftover:
                self.type_lines(" · ".join(str(c) for c in row))
                self.page.keyboard.press("Enter")
            return True
        if not self._escape_after_element(frame, tbl):
            raise ComponentEscapeError(
                "표 칸을 다 채운 뒤 커서가 표 밖으로 빠져나오지 않아 본문 작성을 멈췄습니다. "
                "본문이 표 칸으로 들어가는 것을 막으려고 임시저장하지 않습니다."
            )
        log("표 뒤 본문 문단으로 커서를 옮겼습니다.")
        try:
            final_rows = len(tbl.query_selector_all("tr"))
            if final_rows > len(rows):
                warnings.append(
                    f"표가 {final_rows}행으로 들어가고 원고는 {len(rows)}행이라 아래 {final_rows - len(rows)}행이 비어 있습니다. "
                    "화면에서 빈 행을 지워 주세요."
                )
        except Exception:
            pass
        return True

    # -- blocks ----------------------------------------------------------
    def write_blocks(self, frame, blocks: list[dict]) -> list[str]:
        warnings: list[str] = []
        self._focus_body(frame)
        for idx, block in enumerate(blocks):
            t = block["type"]
            # 앞 블록(표·인용구)에서 커서를 빼내지 못했다면 여기서 다시 시도하고,
            # 그래도 안 되면 본문이 칸 안으로 들어가지 않도록 작성을 중단한다.
            if idx > 0 and not self._ensure_caret_free(frame):
                raise ComponentEscapeError(
                    f"{idx + 1}번째 블록({t}) 앞에서 커서가 표·인용구 안에 남아 있어 본문 작성을 중단했습니다. "
                    "잘못된 임시저장을 만들지 않으려고 저장하지 않습니다."
                )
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
                before_quotes = len(self._components(frame, QUOTE_SELECTOR, QUOTE_FALLBACK_SELECTOR))
                ok = self._press_button(frame, QUOTE_BUTTON_SELECTORS, "인용구", js_click=True)
                if ok:
                    self._wait(400)
                    quotes = self._components(frame, QUOTE_SELECTOR, QUOTE_FALLBACK_SELECTOR)
                    quote_el = quotes[-1] if len(quotes) > before_quotes else None
                    if quote_el is None:
                        warnings.append("인용구 컴포넌트를 찾지 못해 굵은 문단으로 대체했습니다.")
                        self._bold()
                        self.type_lines(block.get("text", ""))
                        self._bold()
                        self.page.keyboard.press("Enter")
                    else:
                        q_text = str(block.get("text", ""))
                        q_cell = quote_el.query_selector(".se-quote, .se-text-paragraph") or quote_el
                        if not self._click_into(q_cell):
                            warnings.append("인용구 안으로 커서를 옮기지 못했습니다.")
                        q_lines = q_text.split("\n")
                        for qi, ql in enumerate(q_lines):
                            if ql:
                                self.page.keyboard.insert_text(ql)
                            if qi < len(q_lines) - 1:
                                self.page.keyboard.press("Enter")
                        self._wait(250)
                        got_q = self._cell_text(quote_el)
                        if not got_q:
                            warnings.append("인용구 내용이 비어 있을 수 있습니다.")
                        elif q_text.replace(" ", "")[:20] not in got_q.replace(" ", ""):
                            warnings.append("인용구 글자가 일부만 들어갔을 수 있습니다. 화면을 확인해 주세요.")
                        if not self._escape_after_element(frame, quote_el):
                            raise ComponentEscapeError(
                                "인용구에서 커서가 빠져나오지 않아 본문 작성을 멈췄습니다. "
                                "본문이 인용구 안으로 들어가는 것을 막으려고 임시저장하지 않습니다."
                            )
                else:
                    warnings.append("인용구 컴포넌트를 찾지 못해 굵은 문단으로 대체했습니다.")
                    self._bold()
                    self.type_lines(block.get("text", ""))
                    self._bold()
                    self.page.keyboard.press("Enter")
            elif t == "list":
                for li, item in enumerate(block.get("items", []), start=1):
                    self.page.keyboard.insert_text(f"{li}) {item}")
                    self.page.keyboard.press("Enter")
                self.page.keyboard.press("Enter")
            elif t == "link":
                # 쇼핑커넥트 제휴 링크: URL 단독 줄을 입력하고 Enter — 스마트에디터가 링크(카드)로 바꿔 준다
                url = str(block.get("url") or block.get("text") or "").strip()
                if not url:
                    warnings.append("링크 주소가 비어 있어 건너뛰었습니다.")
                else:
                    self.page.keyboard.type(url, delay=max(20, int(self.typed * 1000)))
                    self._wait(450)
                    self.page.keyboard.press("Enter")
                    self._wait(700)
                    self.page.keyboard.press("Enter")
                    log(f"제휴 링크 입력: {url}")
                    try:
                        recognized = frame.evaluate(
                            """(u) => {
                                const key = u.replace(/^https?:\\/\\//, '');
                                for (const a of document.querySelectorAll('a[href]')) {
                                    if ((a.href || '').includes(key)) return true;
                                }
                                return false;
                            }""",
                            url,
                        )
                    except Exception:
                        recognized = True
                    if not recognized:
                        warnings.append(f"링크가 카드로 바뀌지 않았을 수 있습니다. 화면을 확인해 주세요: {url}")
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
                        pick = max(0, min(int(block.get("index", 0)), len(items) - 1))
                        try:
                            items[pick].scroll_into_view_if_needed()
                            items[pick].click()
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
                rows = [[str(c) for c in r] for r in (block.get("rows") or [])]
                if not rows:
                    warnings.append("표에 넣을 행이 없어 건너뛰었습니다.")
                else:
                    n_rows, n_cols = table_geometry(rows)
                    log(
                        f"표 삽입: {n_rows}행 × {n_cols}열 "
                        f"(네이버 기본 {DEFAULT_TABLE_ROWS}행×{DEFAULT_TABLE_COLS}열)"
                    )
                    extra = table_extra_columns(rows, DEFAULT_TABLE_COLS)
                    if extra:
                        warnings.append(
                            f"표에 {DEFAULT_TABLE_COLS}열을 넘는 칸이 {extra}개 있어 마지막 칸 뒤에 붙입니다. "
                            "열을 더 쓰려면 표를 직접 넣어 주세요."
                        )
                    if not self.insert_table(frame, rows, warnings):
                        warnings.append("표를 넣지 못해 항목별 문장으로 대체했습니다.")
                        for row in rows:
                            self.type_lines(" · ".join(row))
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

    if mode == "clear_drafts":
        frame = writer.open_write_page(blog_id)
        deleted, warns = writer.clear_drafts(frame)
        result["warnings"] += warns
        result["deletedDrafts"] = deleted
        result["status"] = "cleared_drafts"
        result["finishedAt"] = now_iso()
        return result

    # 임시저장·발행 직전: 쇼핑커넥트 제휴 링크 자동 발급·치환 (실패해도 임시저장은 계속)
    blocks, aff = prepare_affiliate_link(job, blocks, getattr(writer, "cfg", None), writer)
    if aff.get("status") not in ("skipped", "no_placeholder"):
        result["affiliate"] = aff
    if aff.get("status") not in ("skipped", "ok", "no_placeholder"):
        result["warnings"].append(f"쇼핑커넥트 링크 자동 발급 실패: {aff.get('message', '')}")

    frame = writer.open_write_page(blog_id)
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
    """이번 실행에서 연 크롬들을 정리한다. CDP 로 붙은 남의 크롬 창은 닫지 않는다.

    내가 띄운 크롬(owns_browser)을 keep_browser_open=True 로 열어 둘 때는 다음 주기에 그대로
    다시 쓰도록 보관한다(_kept_browsers). Playwright 를 stop() 하면 그 크롬도 닫히고,
    같은 스레드에서 다시 start() 하면 asyncio loop 오류가 나기 때문이다.
    """
    for url, browser in list(browsers.items()):
        try:
            if browser.owns_browser and cfg.get("keep_browser_open", True) and browser.is_alive():
                with _pw_lock:
                    _kept_browsers[url] = browser
                continue
            browser.close()
        except Exception:
            pass
    _stop_playwright_if_idle()


def _take_kept_browser(url: str) -> "Browser | None":
    """앞 주기에서 열어 둔(내가 띄운) 크롬이 아직 살아 있으면 다시 쓰려고 꺼낸다. 죽었으면 정리하고 None."""
    with _pw_lock:
        browser = _kept_browsers.pop(url, None)
    if browser is None:
        return None
    if browser.is_alive():
        return browser
    try:
        browser.close()
    except Exception:
        pass
    _stop_playwright_if_idle()
    return None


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
            browser = _take_kept_browser(url)
            if browser is None:
                browser = Browser(cfg).open(
                    debug_url=url, profile_dir=account_profile_dir(who, cfg)
                )
            browsers[url] = browser
            writers[url] = NaverWriter(browsers[url].page, cfg)
            # 같은 Playwright 인스턴스를 제휴 링크 발급(다른 계정 크롬 CDP)에도 쓸 수 있게 넘긴다
            try:
                writers[url].pw = browsers[url]._pw
            except Exception:
                pass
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

            # 노트북 전체에서 한 번에 한 편만: 다른 계정 러너가 쓰는 중이면 그 글이 끝날 때까지 기다린다.
            # (에디터 작성 + 쇼핑커넥트 링크 발급이 모두 이 잠금 안에서 이뤄진다)
            if not acquire_write_lock():
                log(f"쓰기 순서를 못 잡아 이번 주기에는 건너뜁니다: {p.name}", "WARN")
                continue
            try:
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
            finally:
                # 임시저장/발행이 완전히 끝났으니 다음 계정이 이어서 쓸 수 있게 잠금을 놓는다.
                release_write_lock()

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

            if p is not jobs[-1]:
                # 한 편 쓰고 바로 다음 것을 잡으면 다른 계정이 계속 밀린다 — 잠깐 비켜 준다.
                sleep_ms(int(float(cfg.get("write_lock_yield_seconds", WRITE_LOCK_YIELD_SECONDS)) * 1000))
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

    # 같은 계정 러너(또는 전체를 도는 러너)가 이미 돌고 있으면 여기서 바로 종료한다.
    # 같은 크롬 CDP 포트에 두 프로세스가 붙어 이중 타이핑하는 사고를 막는 첫 번째 방어선.
    if not args.dry_run:
        lock_key = LOG_TAG
        if not lock_key and args.check:
            lock_key = (args.blog or cfg.get("default_blog_id") or "").strip()
        lock_key = lock_key or "all"
        locked, why = acquire_account_lock(lock_key)
        if not locked:
            log(f"중복 실행 차단: {why}", "ERROR")
            print("")
            print(f"⚠️  {why}.")
            print("   같은 계정에서 두 번 입력되는 사고를 막기 위해 이 창은 바로 종료합니다.")
            print("   이미 떠 있는 러너 창을 그대로 두고 쓰시면 됩니다.")
            print("")
            return ACCOUNT_LOCK_EXIT_CODE
        atexit.register(release_account_lock, lock_key)
        log(f"계정 잠금 획득: {account_lock_path(lock_key).relative_to(ROOT)}")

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
                    # 재시작하는 .bat 이 바로 다음 프로세스를 띄우므로, 잠금을 먼저 놓는다
                    # (종료 직전까지 잠금 파일이 남아 새 프로세스가 '이미 실행 중' 으로 막히는 일 방지)
                    release_account_lock(LOG_TAG or "all")
                    log("runner.py 가 업데이트되어 자동 재시작합니다.")
                    return 42
            code = run_once(cfg, dry_run=False, use_git=use_git, only=args.only, account=args.account)
            if code == 2:
                log("로그인이 필요해 감시를 멈춥니다. 로그인 후 다시 실행해 주세요.", "ERROR")
                release_account_lock(LOG_TAG or "all")
                return 2
        except KeyboardInterrupt:
            log("사용자가 중단했습니다.")
            return 0
        except Exception as exc:
            log(f"반복 중 오류: {type(exc).__name__}: {exc}", "ERROR")
        time.sleep(int(cfg.get("poll_seconds", 60)))


if __name__ == "__main__":
    sys.exit(main())
