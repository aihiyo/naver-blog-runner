#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""브라우저 없이 확인할 수 있는 부분만 점검합니다.  (python selftest.py)"""

import json
import sys
import tempfile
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

print(f"\n통과 {ok} / 실패 {fail}")
sys.exit(1 if fail else 0)
