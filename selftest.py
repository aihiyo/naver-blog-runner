#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""브라우저 없이 확인할 수 있는 부분만 점검합니다.  (python selftest.py)"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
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


print("블록 정규화")
blocks = runner.normalize_blocks(
    {
        "body": [
            "그냥 문자열",
            {"type": "p", "text": "문단"},
            {"type": "h", "text": "소제목"},
            {"type": "quote", "text": "인용"},
            {"type": "list", "items": ["a", "b"]},
            {"type": "table", "rows": [["x", "y"]]},
            {"type": "image", "file": "jobs/assets/a.jpg"},
            {"type": "??", "text": "알 수 없는 타입"},
        ]
    }
)
types = [b["type"] for b in blocks]
check("블록 8개", len(blocks) == 8, types)
check("문자열→문단", types[0] == "p")
check("image 단수 file 지원", blocks[6]["files"] == ["jobs/assets/a.jpg"])
check("알 수 없는 타입→문단", types[7] == "p")

print("본문 타이핑 줄바꿈 (문장 중간 24자 강제 줄바꿈 금지)")


class _FakeKeyboard:
    def __init__(self):
        self.texts = []
        self.keys = []

    def insert_text(self, t):
        self.texts.append(t)

    def press(self, k):
        self.keys.append(k)


class _FakePage:
    def __init__(self):
        self.keyboard = _FakeKeyboard()


def _bare_writer():
    w = object.__new__(runner.NaverWriter)
    w.page = _FakePage()
    w.gap = 0
    return w


_w = _bare_writer()
_long = "문장 중간에 강제 줄바꿈을 넣지 않고 한 문단을 한 줄로 이어서 입력하는지 확인하는 아주 긴 문장입니다. 마침표 뒤에서만 줄을 바꿉니다."
_w.type_lines(_long)
check("긴 한 문단은 Enter 없이 한 번에 입력", _w.page.keyboard.keys == [] and _w.page.keyboard.texts == [_long],
      (_w.page.keyboard.keys, _w.page.keyboard.texts))
_w = _bare_writer()
_w.type_lines("첫 문장입니다.\n둘째 문장입니다.")
check("명시적 줄바꿈에서만 Enter", _w.page.keyboard.keys == ["Enter"] and
      _w.page.keyboard.texts == ["첫 문장입니다.", "둘째 문장입니다."],
      (_w.page.keyboard.keys, _w.page.keyboard.texts))

print("작업 파일 검증")
with tempfile.TemporaryDirectory() as td:
    p = Path(td) / "j.json"
    p.write_text(json.dumps({"title": "t", "account": "moonikotin", "mode": "publish"}), encoding="utf-8")
    job = runner.read_job(p)
    check("기본값 id", job["id"] == "j")
    check("mode publish 유지", job["mode"] == "publish")
    check("tags 기본값", job["tags"] == [])

    p.write_text(json.dumps({"title": "t", "mode": "무단발행"}), encoding="utf-8")
    try:
        runner.read_job(p)
        check("잘못된 mode 차 단", False)
    except ValueError:
        check("잘못된 mode 차단", True)

print("표 크기·행 추가 계산")
check("5행×3열", runner.table_geometry([["a", "b", "c"]] * 5) == (5, 3))
check("열이 다른 행이 섞여도 가장 긴 열 기준", runner.table_geometry([["a"], ["a", "b", "c"]]) == (2, 3))
check("빈 표는 0행 0열", runner.table_geometry([]) == (0, 0))
check("기본 3행 표에 5행을 넣으려면 2행 추가", runner.table_row_shortfall([["a"]] * 5, 3) == 2)
check("3행짜리 표는 추가 필요 없음", runner.table_row_shortfall([["a"]] * 3, 3) == 0)
check("이미 6행이면 추가 행 없음", runner.table_row_shortfall([["a"]] * 5, 6) == 0)
check("3열을 넘는 칸 수 계산", runner.table_extra_columns([["a", "b", "c", "d"]], 3) == 1)
check("수도계량기 표는 넘치는 열 없음", runner.table_extra_columns(
    [["단계", "일 최저기온", "그때 할 일"], ["관심", "영하 5도보다 높음", "보온재 점검"]], 3
) == 0)

print("커서 위치 판정 (표 탈출 확인)")
check("커서 판정 JS는 anchorNode 없음을 실패로 본다", "anchorNode" in runner.CARET_JS and "inText" in runner.CARET_JS)
check("커서 판정 JS는 표·인용구 안을 구분", "se-table" in runner.CARET_JS and "se-quotation" in runner.CARET_JS)
check(
    "탈출 확인 JS는 본문 문단만 성공으로 본다",
    "se-component.se-text" in runner.CARET_FREE_AFTER_JS and "se-table, .se-quotation" in runner.CARET_FREE_AFTER_JS,
)
check("탈출 확인 JS는 표보다 앞 문단을 실패로 본다", "compareDocumentPosition" in runner.CARET_FREE_AFTER_JS and "& 4" in runner.CARET_FREE_AFTER_JS)
check("표/인용구 선택자는 컴포넌트 기준 하나", runner.TABLE_SELECTOR == ".se-component.se-table")
check("표 탈출 실패 예외 존재", issubclass(runner.ComponentEscapeError, RuntimeError))
check(
    "표 입력·탈출 메서드가 러너에 있음",
    all(hasattr(runner.NaverWriter, n) for n in ("insert_table", "_fill_table", "_add_table_row", "_escape_after_element")),
)

print("에셋 경로")
sample = runner.JOBS / "assets" / "selftest.jpg"
sample.parent.mkdir(parents=True, exist_ok=True)
sample.write_bytes(b"x")
check("jobs/assets 상대경로 해석", runner.resolve_asset("jobs/assets/selftest.jpg").exists())
check("assets 기준 상대경로 해석", runner.resolve_asset("assets/selftest.jpg").exists())
sample.unlink()

print("설정")
cfg = runner.load_config()
check("chrome_debug_url 있음", cfg["chrome_debug_url"].startswith("http"))
check("profile_dir 자동 지정", bool(cfg["profile_dir"]))
check("타이핑 지연 숫자", isinstance(cfg["typing_delay_ms"], int))

print("계정별 포트 매핑 (--account 동시 실행)")
ports = {"moonikotin": 9222, "pksrh": 9223, "gkwlgh20": 9224}
base = {"account_ports": ports, "chrome_debug_url": "http://127.0.0.1:9999"}
check("moonikotin → 9222", runner.account_debug_url("moonikotin", base) == "http://127.0.0.1:9222")
check("pksrh → 9223", runner.account_debug_url("pksrh", base) == "http://127.0.0.1:9223")
check("gkwlgh20 → 9224", runner.account_debug_url("gkwlgh20", base) == "http://127.0.0.1:9224")
check("모르는 계정 → chrome_debug_url", runner.account_debug_url("nobody", base) == "http://127.0.0.1:9999")
check("계정 없음 → chrome_debug_url", runner.account_debug_url("", base) == "http://127.0.0.1:9999")
check("account_ports 없어도 동작", runner.account_debug_url("gkwlgh20", {"chrome_debug_url": "http://127.0.0.1:9222"}) == "http://127.0.0.1:9222")
check("config.json moonikotin:9222", cfg.get("account_ports", {}).get("moonikotin") == 9222)
check("config.json gkwlgh20:9224", cfg.get("account_ports", {}).get("gkwlgh20") == 9224)
check("config.json pksrh:9223", cfg.get("account_ports", {}).get("pksrh") == 9223)

print("계정별 크롬 프로필")
check("지정 없으면 기본 profile_dir", runner.account_profile_dir("x", {"profile_dir": "/tmp/p"}) == "/tmp/p")
check("변수 미확장이면 기본 profile_dir", runner.account_profile_dir(
    "gkwlgh20", {"profile_dir": "/tmp/p", "account_profiles": {"gkwlgh20": "%NO_SUCH_VAR%\\p2"}}
) == "/tmp/p")
check("gkwlgh20 프로필 따로 있음", bool(cfg.get("account_profiles", {}).get("gkwlgh20")))
check("moonikotin 프로필 = 기본", runner.account_profile_dir("moonikotin", cfg) == cfg["profile_dir"])

print("계정 작업 필터 (--account 는 자기 계정 작업만)")
with tempfile.TemporaryDirectory() as td:
    d = Path(td)
    a = d / "2026-12-15-moonikotin-humidifier-v1.json"
    b = d / "2026-12-15-gkwlgh20-watermeter-freeze-v1.json"
    c = d / "2026-12-15-blog-id-only.json"
    a.write_text(json.dumps({"id": "a", "account": "moonikotin"}), encoding="utf-8")
    b.write_text(json.dumps({"id": "b", "account": "gkwlgh20"}), encoding="utf-8")
    c.write_text(json.dumps({"id": "c", "blog_id": "gkwlgh20"}), encoding="utf-8")
    files = [a, b, c]
    check("필터 없으면 전체", runner.filter_jobs_by_account(files, "") == files)
    got = [p.name for p in runner.filter_jobs_by_account(files, "gkwlgh20")]
    check("gkwlgh20 작업만 고름 (account·blog_id 둘 다)", got == [b.name, c.name], got)
    got2 = [p.name for p in runner.filter_jobs_by_account(files, "moonikotin")]
    check("moonikotin 작업만 고름", got2 == [a.name], got2)
    check("작업 없는 계정은 빈 목록", runner.filter_jobs_by_account(files, "pksrh") == [])
    check("job_account: account 우선", runner.job_account({"account": "gkwlgh20", "blog_id": "moonikotin"}) == "gkwlgh20")
    check("job_account: blog_id 폴백", runner.job_account({"blog_id": "moonikotin"}) == "moonikotin")
    check("job_account: 없으면 빈 문자열", runner.job_account({}) == "")
    broken = d / "2026-12-15-gkwlgh20-broken.json"
    broken.write_text("{broken json", encoding="utf-8")
    check("깨진 파일도 이름으로 계정 판별", [p.name for p in runner.filter_jobs_by_account([broken], "gkwlgh20")] == [broken.name])
    check("깨진 파일은 다른 계정이 안 가져감", runner.filter_jobs_by_account([broken], "moonikotin") == [])

print("git lock (러너 2개 동시 실행 보호)")
lock_path = runner.GIT_LOCK
try:
    with runner.git_lock(wait_s=2, stale_s=60) as acquired:
        check("잠금 획득", acquired is True)
        check("잠금 파일 생김", lock_path.exists())
    check("잠금 해제됨", not lock_path.exists())
    lock_path.write_text("999999 stale", encoding="utf-8")
    old = time.time() - (runner.GIT_LOCK_STALE_SECONDS + 60)
    os.utime(lock_path, (old, old))
    with runner.git_lock(wait_s=2, stale_s=runner.GIT_LOCK_STALE_SECONDS) as acquired2:
        check("오래된 잠금 회수 후 획득", acquired2 is True)
    check("회수한 잠금도 해제", not lock_path.exists())
finally:
    if lock_path.exists():
        lock_path.unlink()

print("쇼핑커넥트 제휴 링크 자리 문구 치환")
blocks = [
    {"type": "p", "text": "본문"},
    {"type": "quote", "text": "[여기에 쇼핑커넥트 상품 링크 삽입]"},
    {"type": "p", "text": "링크는 여기 [여기에 쇼핑커넥트 상품 링크 삽입] 여기요"},
    {"type": "list", "items": ["a [여기에 쇼핑커넥트 상품 링크 삽입]"]},
    {"type": "table", "rows": [["x", "[여기에 쇼핑커넥트 상품 링크 삽입]"]]},
    {"type": "link", "url": "[여기에 쇼핑커넥트 상품 링크 삽입]"},
]
idx = runner.find_affiliate_placeholders(blocks)
check("자리 문구 있는 블록 5곳", idx == [1, 2, 3, 4, 5], idx)
ok_blocks, n = runner.substitute_affiliate_placeholder(blocks, url="https://naver.me/AbCd1234")
check("치환 개수 5", n == 5, n)
check("인용구 통째 → link 블록", ok_blocks[1] == {"type": "link", "url": "https://naver.me/AbCd1234"}, ok_blocks[1])
check("문장 속 자리 → URL 문자열", ok_blocks[2]["text"] == "링크는 여기 https://naver.me/AbCd1234 여기요", ok_blocks[2])
check("목록 치환", ok_blocks[3]["items"][0] == "a https://naver.me/AbCd1234", ok_blocks[3])
check("표 치환", ok_blocks[4]["rows"][0][1] == "https://naver.me/AbCd1234", ok_blocks[4])
check("link 블록 치환", ok_blocks[5]["url"] == "https://naver.me/AbCd1234", ok_blocks[5])
check("원본 블록은 그대로", blocks[1]["text"] == "[여기에 쇼핑커넥트 상품 링크 삽입]")
fail_blocks, n2 = runner.substitute_affiliate_placeholder(blocks, failed=True)
check("실패 시 안내 문구로", n2 == 5 and fail_blocks[1]["type"] == "quote" and "자동 발급 실패" in fail_blocks[1]["text"], fail_blocks[1])
custom_blocks, n3 = runner.substitute_affiliate_placeholder(
    [{"type": "p", "text": "<<LINK>>"}], url="https://naver.me/Custom1", placeholder="<<LINK>>"
)
check("사용자 placeholder 치환", n3 == 1 and custom_blocks[0] == {"type": "link", "url": "https://naver.me/Custom1"}, custom_blocks)

print("제휴 링크 준비 (prepare_affiliate_link)")
import brand_connect as bc_mod  # noqa: E402

job = {
    "id": "t",
    "account": "gkwlgh20",
    "mode": "draft",
    "affiliate_product": {
        "query": "다이슨 빅 콰이엇 공기청정기",
        "product_name": "다이슨 빅+콰이엇",
        "product_url": "https://brand.naver.com/dyson/products/8643456432",
    },
    "body": [{"type": "quote", "text": "[여기에 쇼핑커넥트 상품 링크 삽입]"}],
}
blocks0 = runner.normalize_blocks(job)
calls = []
orig_issue = bc_mod.issue_affiliate_link


def _fake_issue(account, spec, cfg=None, page=None, log_fn=None, pw=None):
    calls.append({"account": account, "page": page, "pw": pw, "query": spec.get("query")})
    return {"status": "ok", "url": "https://naver.me/Robo123", "source": "issued", "message": "ok"}


class _DummyWriter:
    def __init__(self):
        self.page = object()
        self.pw = object()
        self.cfg = {"account_ports": {"moonikotin": 9222, "gkwlgh20": 9224}}


bc_mod.issue_affiliate_link = _fake_issue
try:
    w = _DummyWriter()
    new_blocks, info = runner.prepare_affiliate_link(job, blocks0, w.cfg, w)
    check("gkwlgh20 글 → moonikotin 계정으로 발급", bool(calls) and calls[0]["account"] == "moonikotin", calls)
    check("다른 계정이면 글 크롬 탭을 안 씀(page=None)", bool(calls) and calls[0]["page"] is None, calls)
    check("다른 계정이면 같은 Playwright 인스턴스(pw)를 넘김", bool(calls) and calls[0]["pw"] is w.pw, calls)
    check("발급 링크로 치환", info["status"] == "ok" and new_blocks[0] == {"type": "link", "url": "https://naver.me/Robo123"}, (info, new_blocks))
    check("발급 계정 정보 기록", info.get("account") == "moonikotin", info)

    job_m = dict(job, account="moonikotin")
    calls.clear()
    w2 = _DummyWriter()
    nb2, info2 = runner.prepare_affiliate_link(job_m, blocks0, w2.cfg, w2)
    check("moonikotin 글은 자기 크롬 탭을 씀", bool(calls) and calls[0]["account"] == "moonikotin" and calls[0]["page"] is w2.page, calls)
    check("resolve_affiliate_target: gkwlgh20 → moonikotin", runner.resolve_affiliate_target(job)[0] == "moonikotin")
    check("resolve_affiliate_target: moonikotin 유지", runner.resolve_affiliate_target({"account": "moonikotin"})[0] == "moonikotin")
    check("affiliate_account 명시해도 미가입이면 moonikotin", runner.resolve_affiliate_target({"account": "gkwlgh20", "affiliate_account": "gkwlgh20"})[0] == "moonikotin")
finally:
    bc_mod.issue_affiliate_link = orig_issue


def _fake_fail(account, spec, cfg=None, page=None, log_fn=None, pw=None):
    return {"status": "failed", "url": "", "message": "로그인 필요"}


bc_mod.issue_affiliate_link = _fake_fail
try:
    nb3, info3 = runner.prepare_affiliate_link(job, blocks0, _DummyWriter().cfg, _DummyWriter())
    check("발급 실패해도 예외 없이 실패 문구로 치환", info3["status"] == "failed" and "자동 발급 실패" in nb3[0]["text"], (info3, nb3))
    nb4, info4 = runner.prepare_affiliate_link(
        {"account": "moonikotin", "body": [{"type": "p", "text": "[여기에 쇼핑커넥트 상품 링크 삽입]"}]}, blocks0, _DummyWriter().cfg, _DummyWriter()
    )
    check("affiliate_product 없으면 skipped", info4["status"] == "skipped", info4)
    _no_ph_job = dict(job, body=[{"type": "p", "text": "자리 문구 없음"}])
    nb5, info5 = runner.prepare_affiliate_link(
        _no_ph_job, runner.normalize_blocks(_no_ph_job), _DummyWriter().cfg, _DummyWriter()
    )
    check("자리 문구 없으면 no_placeholder", info5["status"] == "no_placeholder", info5)
finally:
    bc_mod.issue_affiliate_link = orig_issue

print("계정별 단일 인스턴스 락 (logs/.runner_{account}.lock)")
acct = "selftest-acct"
acct_path = runner.account_lock_path(acct)
check("잠금 경로는 logs/.runner_{account}.lock", acct_path == runner.LOGS / ".runner_selftest-acct.lock", acct_path)
check("계정 이름이 비면 all 잠금", runner.account_lock_path("") == runner.LOGS / ".runner_all.lock")
check("윈도우 금지 문자는 안전하게 치환", runner.account_lock_path("a/b:c") == runner.LOGS / ".runner_a_b_c.lock")
check("계정 잠금은 git·쓰기 잠금과 섞이지 않음",
      all(p.name not in (".runner_git.lock", ".runner_write.lock") for p in runner.account_lock_files()))


def _drop(path):
    try:
        path.unlink()
    except OSError:
        pass


for _p in (acct_path, runner.account_lock_path("moonikotin-selftest"), runner.account_lock_path("")):
    _drop(_p)
try:
    ok1, why1 = runner.acquire_account_lock(acct)
    check("첫 실행은 계정 잠금 획득", ok1 is True, why1)
    check("잠금 파일 생김", acct_path.exists())
    pid1, token1 = runner._read_lock(acct_path)
    check("잠금 파일에 내 PID 기록", pid1 == os.getpid(), pid1)
    check("잠금 파일에 시작 지문 기록", bool(token1), token1)

    ok2, why2 = runner.acquire_account_lock(acct)
    check("같은 계정 두 번째 실행은 거부", ok2 is False and "실행 중" in why2, why2)

    code = (
        "import runner, sys; ok, why = runner.acquire_account_lock(%r); print(why); "
        "sys.exit(0 if ok else 3)" % acct
    )
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=str(runner.ROOT), capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    check(
        "다른 프로세스에서도 거부(종료 코드 3)",
        proc.returncode == 3 and "실행 중" in (proc.stdout + proc.stderr),
        (proc.returncode, proc.stdout[-200:], proc.stderr[-200:]),
    )

    proc2 = subprocess.run(
        [sys.executable, "runner.py", "--watch", "--account", acct, "--no-git"],
        cwd=str(runner.ROOT), capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    check("main() 은 중복 실행이면 ACCOUNT_LOCK_EXIT_CODE 로 종료", proc2.returncode == runner.ACCOUNT_LOCK_EXIT_CODE,
          (proc2.returncode, proc2.stdout[-300:]))
    check("중복 실행 안내 문구 출력", "이미" in proc2.stdout and "종료" in proc2.stdout, proc2.stdout[-300:])

    runner.release_account_lock(acct)
    check("해제하면 잠금 파일 삭제", not acct_path.exists())

    acct_path.write_text("999999 posix:0 2026-01-01T00:00:00 selftest\n", encoding="utf-8")
    ok3, why3 = runner.acquire_account_lock(acct)
    check("죽은 PID 가 남긴 잠금은 회수하고 획득", ok3 is True, why3)
    runner.release_account_lock(acct)
    check("회수한 잠금도 정리됨", not acct_path.exists())

    acct_path.write_text(f"{os.getpid()} posix:999999999 2026-01-01T00:00:00 selftest\n", encoding="utf-8")
    ok4, why4 = runner.acquire_account_lock(acct)
    check("PID 가 재사용된 잠금(시작 지문 다름)도 회수", ok4 is True, why4)
    runner.release_account_lock(acct)

    ok_all, why_all = runner.acquire_account_lock("")
    check("전체(all) 러너 잠금 획득", ok_all is True, why_all)
    ok_acc, why_acc = runner.acquire_account_lock("moonikotin-selftest")
    check("전체 러너가 도는 중엔 계정 러너 거부", ok_acc is False and "전체" in why_acc, why_acc)
    runner.release_account_lock("")
    ok_acc2, _ = runner.acquire_account_lock("moonikotin-selftest")
    check("전체 잠금 해제 뒤엔 계정 러너 가능", ok_acc2 is True)
    ok_all2, why_all2 = runner.acquire_account_lock("")
    check("계정 러너가 도는 중엔 전체 러너도 거부", ok_all2 is False, why_all2)
    runner.release_account_lock("moonikotin-selftest")
finally:
    for _p in (acct_path, runner.account_lock_path("moonikotin-selftest"), runner.account_lock_path("")):
        _drop(_p)

print("전역 쓰기 순차 락 (logs/.runner_write.lock)")
wlock = runner.WRITE_LOCK
check("쓰기 락 경로", wlock == runner.LOGS / ".runner_write.lock")

if wlock.exists() and runner._holder_state(wlock) == "alive" and runner._read_lock(wlock)[0] != os.getpid():
    print("  ⏭️  다른 러너가 쓰기 잠금을 잡고 있어 이 묶음은 건너뜁니다 (실제 러너를 방해하지 않으려고)")
else:
    try:
        okw = runner.acquire_write_lock(wait_s=5, poll_s=0.2)
        check("쓰기 잠금 획득", okw is True)
        check("쓰기 잠금 파일 생김", wlock.exists())
        check("쓰기 잠금에 내 PID", runner._read_lock(wlock)[0] == os.getpid())
        check("이미 잡고 있으면 재진입은 그대로 True", runner.acquire_write_lock(wait_s=1, poll_s=0.1) is True)

        code = (
            "import runner, sys; ok = runner.acquire_write_lock(wait_s=2, poll_s=0.2); "
            "print('acquired' if ok else 'blocked'); sys.exit(0 if ok else 1)"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code], cwd=str(runner.ROOT), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        check(
            "다른 프로세스는 쓰기 잠금 없이 진행하지 못함",
            proc.returncode == 1 and "blocked" in proc.stdout,
            (proc.returncode, proc.stdout[-200:], proc.stderr[-200:]),
        )

        runner.release_write_lock()
        check("해제하면 쓰기 잠금 파일 삭제", not wlock.exists())

        wlock.write_text("999999 posix:0 2026-01-01T00:00:00 write\n", encoding="utf-8")
        okw2 = runner.acquire_write_lock(wait_s=5, poll_s=0.2)
        check("죽은 PID 남은 쓰기 잠금은 회수하고 획득", okw2 is True)
        runner.release_write_lock()
        check("회수한 쓰기 잠금도 정리됨", not wlock.exists())

        wlock.write_text(f"{os.getpid()} posix:999999999 2026-01-01T00:00:00 write\n", encoding="utf-8")
        okw3 = runner.acquire_write_lock(wait_s=5, poll_s=0.2)
        check("PID 재사용된 쓰기 잠금도 회수", okw3 is True)
        runner.release_write_lock()

        # 살아 있는 주인이 있으면 회수하지 않고 기다리기만 한다
        wlock.write_text(f"{os.getpid()} {runner._process_start_token(os.getpid())} 2026-01-01T00:00:00 write\n", encoding="utf-8")
        old = time.time() - (runner.WRITE_LOCK_STALE_SECONDS + 600)
        os.utime(wlock, (old, old))
        okw4 = runner.acquire_write_lock(wait_s=1.5, poll_s=0.2, stale_s=runner.WRITE_LOCK_STALE_SECONDS)
        check("살아 있는 주인의 잠금은 시간이 지나도 빼앗지 않고 대기", okw4 is False and wlock.exists(), okw4)
        _drop(wlock)

        # 두 프로세스가 동시에 노려도 작성 구간이 겹치지 않는다 (한 편 끝나고 다음 편)
        with tempfile.TemporaryDirectory() as td:
            marker = Path(td) / "order.txt"
            script = (
                "import sys, time\n"
                f"sys.path.insert(0, {str(runner.ROOT)!r})\n"
                "import runner\n"
                "ok = runner.acquire_write_lock(wait_s=40, poll_s=0.05)\n"
                "if not ok:\n"
                "    sys.exit(1)\n"
                "try:\n"
                f"    with open({str(marker)!r}, 'a', encoding='utf-8') as f:\n"
                "        f.write('start %.6f\\n' % time.time()); f.flush()\n"
                "    time.sleep(0.6)\n"
                f"    with open({str(marker)!r}, 'a', encoding='utf-8') as f:\n"
                "        f.write('end %.6f\\n' % time.time())\n"
                "finally:\n"
                "    runner.release_write_lock()\n"
            )
            script_path = Path(td) / "writer_child.py"
            script_path.write_text(script, encoding="utf-8")
            procs = [
                subprocess.Popen([sys.executable, str(script_path)], cwd=str(runner.ROOT),
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, encoding="utf-8", errors="replace")
                for _ in range(2)
            ]
            outs = [pr.communicate(timeout=120) for pr in procs]
            codes = [pr.returncode for pr in procs]
            check("두 프로세스 모두 쓰기 잠금을 차례로 획득", codes == [0, 0], (codes, outs))
            lines = [ln.split() for ln in marker.read_text(encoding="utf-8").splitlines() if ln.strip()]
            check("작성 구간이 start/end 2쌍으로 기록됨", len(lines) == 4, lines)
            if len(lines) == 4:
                spans = [(float(lines[0][1]), float(lines[1][1])), (float(lines[2][1]), float(lines[3][1]))]
                check("첫 번째 작성이 완전히 끝난 뒤 두 번째가 시작", spans[1][0] >= spans[0][1], spans)
                check("각 작성 구간이 실제로 이어짐", all(b > a for a, b in spans), spans)
        check("테스트 뒤 쓰기 잠금 파일이 남아 있지 않음", not wlock.exists())

        # 잠금 파일을 만들 수 없는 경로(권한·경로 문제)에서 무한 루프에 빠지지 않는다
        with tempfile.TemporaryDirectory() as td:
            blocker = Path(td) / "blocker"
            blocker.write_text("x", encoding="utf-8")
            bad = blocker / "sub" / ".runner_write.lock"
            _real_wlock = runner.WRITE_LOCK
            runner.WRITE_LOCK = bad
            try:
                start = time.time()
                okw5 = runner.acquire_write_lock(wait_s=60, poll_s=0.1)
                spent = time.time() - start
            finally:
                runner.WRITE_LOCK = _real_wlock
                runner.release_write_lock()
            check("쓰기 잠금 파일을 못 만들면 무한 루프 없이 건너뜀", okw5 is False and spent < 5, (okw5, spent))

            _orig_path = runner.account_lock_path
            runner.account_lock_path = lambda _a: bad
            try:
                start = time.time()
                ok5, why5 = runner.acquire_account_lock("bad-path")
                spent = time.time() - start
            finally:
                runner.account_lock_path = _orig_path
            check("계정 잠금 파일을 못 만들면 무한 루프 없이 거부", ok5 is False and spent < 5 and "만들지 못했" in why5,
                  (ok5, why5, spent))
    finally:
        runner.release_write_lock()
        _owner, _ = runner._read_lock(wlock)
        if _owner in (0, os.getpid()):
            _drop(wlock)

print("작업 한 편은 쓰기 잠금 안에서만 처리 (run_once)")


class _DummyBrowser:
    def __init__(self, cfg):
        self.page = object()
        self._pw = None
        self.owns_browser = False

    def open(self, debug_url=None, profile_dir=None):
        return self

    def close(self):
        pass


class _DummyPageWriter:
    def __init__(self, page, cfg):
        self.page = page
        self.cfg = cfg


_orig = (runner.PENDING, runner.DONE, runner.FAILED, runner.RESULTS, runner.Browser, runner.NaverWriter, runner.process_job)
import shutil  # noqa: E402
root = Path(tempfile.mkdtemp(prefix=".selftest-", dir=str(runner.ROOT)))
if True:
    pending_dir = root / "pending"
    pending_dir.mkdir()
    runner.PENDING = pending_dir
    runner.DONE = root / "done"
    runner.FAILED = root / "failed"
    runner.RESULTS = root / "results"
    runner.Browser = _DummyBrowser
    runner.NaverWriter = _DummyPageWriter
    seen = []

    def _fake_process(writer, job, path):
        seen.append((job["id"], runner.WRITE_LOCK.exists()))
        return {
            "id": job["id"],
            "account": job.get("account"),
            "mode": job.get("mode"),
            "status": "drafted",
            "startedAt": runner.now_iso(),
            "finishedAt": runner.now_iso(),
            "warnings": [],
        }

    runner.process_job = _fake_process
    try:
        for _id, _acc in (("t1", "moonikotin"), ("t2", "gkwlgh20")):
            (pending_dir / f"{_id}.json").write_text(
                json.dumps({"id": _id, "account": _acc, "mode": "draft", "title": "t"}), encoding="utf-8"
            )
        code = runner.run_once(runner.load_config(), dry_run=False, use_git=False)
        check("두 계정 작업 모두 처리", code == 0 and len(seen) == 2, (code, seen))
        check("처리하는 동안 항상 쓰기 잠금이 잡혀 있음", all(flag for _, flag in seen), seen)
        check("처리가 끝나면 쓰기 잠금은 풀려 있음", not runner.WRITE_LOCK.exists())
        check("끝난 작업은 done 으로 이동", sorted(p.name for p in runner.DONE.glob("*.json")) == ["t1.json", "t2.json"])

        # 다른 러너가 쓰기 잠금을 잡고 있으면 이번 주기는 손대지 않는다
        (pending_dir / "t3.json").write_text(
            json.dumps({"id": "t3", "account": "moonikotin", "mode": "draft", "title": "t"}), encoding="utf-8"
        )
        seen.clear()
        _real_acquire = runner.acquire_write_lock
        runner.acquire_write_lock = lambda *a, **k: False
        try:
            code = runner.run_once(runner.load_config(), dry_run=False, use_git=False)
        finally:
            runner.acquire_write_lock = _real_acquire
        check("쓰기 순서를 못 잡으면 작업을 시작하지 않음", seen == [], seen)
        check("그 작업은 pending 에 그대로 남음", (pending_dir / "t3.json").exists())
    finally:
        (
            runner.PENDING, runner.DONE, runner.FAILED, runner.RESULTS,
            runner.Browser, runner.NaverWriter, runner.process_job,
        ) = _orig
        shutil.rmtree(root, ignore_errors=True)

print("대기 중인 12/16 쇼핑커넥트 원고에 affiliate_product")
for _name in ("2026-12-16-moonikotin-roborock-s10maxv-v1.json", "2026-12-16-gkwlgh20-dyson-bigquiet-v1.json"):
    _p = runner.PENDING / _name
    if _p.exists():
        _j = runner.read_job(_p)
        _ap = _j.get("affiliate_product") or {}
        check(f"{_name}: affiliate_product 있음", bool(_ap.get("query")) and bool(_ap.get("product_url")), _ap)
        check(f"{_name}: 본문에 자리 문구 있음", bool(runner.find_affiliate_placeholders(runner.normalize_blocks(_j))))
        if _j["account"] == "gkwlgh20":
            check(f"{_name}: gkwlgh20 은 moonikotin 발급", runner.resolve_affiliate_target(_j)[0] == "moonikotin", _j.get("affiliate_account"))

print(f"\n통과 {ok} / 실패 {fail}")
sys.exit(1 if fail else 0)
