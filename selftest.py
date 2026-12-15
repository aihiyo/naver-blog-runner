#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""브라우저 없이 확인할 수 있는 부분만 점검합니다.  (python selftest.py)"""

import json
import os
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

print(f"\n통과 {ok} / 실패 {fail}")
sys.exit(1 if fail else 0)
