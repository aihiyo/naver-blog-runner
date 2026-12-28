#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
네이버 브랜드 커넥트(쇼핑 커넥트) 키워드 상품 검색 — 노트북 크롬 CDP 연결용

- 노트북에서 이미 로그인된 크롬(moonikotin · 디버깅 포트 9222)에 Playwright CDP 로 붙어
  브랜드 커넥트 '상품 찾기' 페이지
      https://brandconnect.naver.com/{space_id}/affiliate/products/search?query={키워드}
  에서 지정한 키워드마다 상위 limit 개 상품을 읽어
  reports/brand_connect_search.json 에 저장하고 git commit · push 를 시도합니다.

- 보통은 GUI(start_gui.bat)의 🛍️ 브랜드 커넥트 탭에서 [🔍 키워드 검색] 버튼으로 실행합니다.
  CLI 로도 그대로 재사용할 수 있습니다.

사용법
    python search_bc.py                                   # 기본 키워드(채칼가위 · 5중날 채칼가위 · 해피콜 채칼가위)
    python search_bc.py --queries "채칼가위,해피콜 채칼가위"   # 쉼표로 여러 키워드
    python search_bc.py --query "채칼가위" --query "파채가위"  # 키워드 여러 번 지정
    python search_bc.py --limit 15 --account moonikotin --wait-cdp 60 --lock-wait 300
    python search_bc.py --no-git                          # git 커밋·푸시 없이 JSON 저장만

전제
    - start_all.bat (또는 start_chrome_moonikotin.bat / GUI 의 [크롬 열기])으로 띄운
      moonikotin 크롬(9222)이 떠 있고 네이버 로그인이 살아 있어야 합니다.
    - 러너(runner.py) · brand_connect.py 와 같은 크롬 창을 함께 씁니다.
      같은 전역 쓰기 잠금(logs/.runner_write.lock)을 존중해 작성이 끝난 뒤에 검색합니다.
      --lock-wait 안에 못 잡으면 검색을 건너뛰고 종료 코드 3 으로 끝납니다(러너는 영향 없음).

결과
    reports/brand_connect_search.json
    → GUI 의 🛍️ 브랜드 커넥트 탭에서 키워드별 상품(상품명 · 스토어 · 가격 · 수수료율 ·
      예상 수익)을 바로 봅니다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import brand_connect as bc  # noqa: E402  (CDP 연결 · 표/카드 파서 · 잠금 · git 유틸 재사용)

REPORT_PATH = ROOT / "reports" / "brand_connect_search.json"
LOG_PATH = ROOT / "logs" / "brand_connect_search.log"
SCREENSHOT_DIR = ROOT / "logs" / "screenshots"

SCHEMA_VERSION = 1
SOURCE = "naver-blog-runner/search_bc.py"

DEFAULT_QUERIES = ["채칼가위", "5중날 채칼가위", "해피콜 채칼가위"]
DEFAULT_LIMIT = 15
DEFAULT_ACCOUNT = bc.DEFAULT_ACCOUNT  # "moonikotin"
DEFAULT_WAIT_CDP = 60
DEFAULT_LOCK_WAIT = bc.LOCK_WAIT_SECONDS  # 300

# 종료 코드 (GUI · start_all.bat 자동 실행이 구분해서 안내한다) — brand_connect.py 와 같은 값
EXIT_OK = bc.EXIT_OK          # 0 — 키워드 하나 이상 ok
EXIT_FAILED = bc.EXIT_FAILED  # 1 — 미로그인 · CDP 오류 · 검색 결과 없음 등
EXIT_BUSY = bc.EXIT_BUSY      # 3 — 다른 러너가 원고를 쓰는 중이라 쓰기 잠금을 못 잡아 건너뜀

COMMIT_MESSAGE = "chore: 브랜드 커넥트 키워드 검색 결과 갱신"
LOGIN_MESSAGE = "네이버 로그인이 풀려 있어요. moonikotin 크롬 창(9222)에서 로그인한 뒤 다시 검색해 주세요."

# 알려진 스페이스 번호 (brand_connect.py ACCOUNTS 와 같은 값)
KNOWN_SPACES = {str(a.get("account")): str(a.get("space_id") or "") for a in bc.ACCOUNTS}


# ---------------------------------------------------------------- 로그 / 유틸


def log(msg: str, level: str = "INFO") -> None:
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {level:<7} {msg}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        print(line.encode("ascii", "replace").decode("ascii"), flush=True)
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as fp:
            fp.write(f"{datetime.now().isoformat(timespec='seconds')} {level} {msg}\n")
    except OSError:
        pass


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def now_label() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- 키워드 / URL (브라우저 없이 시험 가능)


def split_queries(text: str) -> list[str]:
    """'채칼가위, 5중날 채칼가위' → ['채칼가위', '5중날 채칼가위'] (공백 정리 · 중복 제거 · 순서 유지)."""
    out: list[str] = []
    for raw in re.split(r"[,\n\r，]+", str(text or "")):
        token = bc.norm_ws(raw)
        if token and token not in out:
            out.append(token)
    return out


def resolve_queries(args) -> list[str]:
    """CLI 인자에서 검색 키워드 목록을 만든다. 하나도 없으면 DEFAULT_QUERIES."""
    out: list[str] = []
    for q in (getattr(args, "query", None) or []):
        token = bc.norm_ws(q)
        if token and token not in out:
            out.append(token)
    for raw in (getattr(args, "queries", None) or []):
        for token in split_queries(raw):
            if token not in out:
                out.append(token)
    return out or list(DEFAULT_QUERIES)


def build_search_url(space_id: str, query: str) -> str:
    """브랜드 커넥트 상품 찾기 검색 주소. 키워드는 URL 인코딩(UTF-8)한다."""
    space = str(space_id or "").strip()
    base = f"{bc.BRAND_BASE}/{space}" if space else bc.BRAND_BASE
    return f"{base}{bc.SEARCH_PATH}?query={quote(str(query or ''), safe='')}&tab=product"


# ---------------------------------------------------------------- 결과 조립 (브라우저 없이 시험 가능)


def guess_name_from_text(text: str) -> str:
    """클래스 선택자가 깨졌을 때 카드 전체 텍스트에서 상품명 앞부분만 대충 뽑는다."""
    t = bc.norm_ws(text)
    if not t:
        return ""
    head = re.split(r"(?:수수료|할인가|판매가|\d+(?:\.\d+)?\s*%|\d[\d,]*\s*원)", t, maxsplit=1)[0]
    return head.strip()[:80]


def card_to_item(card: dict, query: str, rank: int) -> dict | None:
    """상품 찾기 카드(JS 원본) → 저장용 상품 dict. 읽을 수 없으면 None."""
    if not isinstance(card, dict):
        return None
    item = bc.parse_product_card(card)
    if not item.get("name"):
        # 클래스 선택자가 깨진 경우: 카드 텍스트에서 최소한의 값을 읽어 보완
        fb = bc._parse_card_text(card.get("text") or "")
        if fb.get("commission_text") or fb.get("price_text"):
            fb["href"] = card.get("href") or card.get("product_url") or ""
            item = bc.parse_product_card(fb)
        if not item.get("name"):
            item["name"] = guess_name_from_text(card.get("text") or "")
        if not item.get("product_url"):
            item["product_url"] = str(card.get("href") or card.get("product_url") or "")
    if not item.get("name"):
        return None
    item["query"] = query
    item["rank"] = int(rank)
    return item


def _empty_result(query: str, space_id: str, status: str, error: str = "") -> dict:
    return {
        "query": query,
        "status": status,
        "count": 0,
        "items": [],
        "search_url": build_search_url(space_id, query),
        "error": error,
        "searched_at": now_iso(),
    }


def build_report(
    account: str,
    space_id: str,
    queries: list[str],
    limit: int,
    results: dict,
    status: str = "",
    message: str = "",
) -> dict:
    """저장용 보고서 JSON (schema_version · updated_at · account · space_id · queries · results)."""
    ordered = {}
    for q in queries:
        if q in results:
            ordered[q] = results[q]
    for q, r in (results or {}).items():
        if q not in ordered:
            ordered[q] = r
    if not status:
        statuses = [r.get("status") for r in ordered.values() if isinstance(r, dict)]
        status = "ok" if "ok" in statuses else ("login_required" if "login_required" in statuses else "error")
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": now_iso(),
        "updated_at_label": now_label(),
        "source": SOURCE,
        "account": account,
        "space_id": str(space_id or ""),
        "limit": int(limit),
        "status": status,
        "message": message,
        "queries": list(queries),
        "results": ordered,
    }


def write_report(out_path: Path, report: dict) -> Path:
    """원자적 저장(tmp → replace)."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out_path)
    return out_path


def summary_lines(report: dict) -> list[str]:
    """콘솔에 찍는 한국어 요약."""
    lines = ["", "=" * 60, " 브랜드 커넥트 키워드 검색 결과", "=" * 60]
    lines.append(
        f" 계정: {report.get('account')} · 스페이스: {report.get('space_id') or '-'} · 시각: {report.get('updated_at_label')}"
    )
    results = report.get("results") or {}
    for q in report.get("queries") or list(results.keys()):
        r = results.get(q) or {}
        if r.get("status") == "ok":
            lines.append(f" [{q}] {r.get('count', 0)}개")
            for idx, it in enumerate(r.get("items") or [], 1):
                price = f"{it['price']:,}원" if it.get("price") is not None else "-"
                rate = f"{float(it['commission_rate']):g}%" if it.get("commission_rate") is not None else "-"
                extra = str(it.get("commission_extra") or "").strip()
                if extra:
                    rate += f"({extra})"
                exp = f"{it['expected_revenue']:,}원" if it.get("expected_revenue") is not None else "-"
                name = str(it.get("name") or "")[:46]
                lines.append(f"   {idx:>2}. {name} · {it.get('store') or '-'} · {price} · 수수료 {rate} · 예상 {exp}")
        else:
            lines.append(f" [{q}] {r.get('status') or 'error'} — {r.get('error') or ''}")
    if report.get("message"):
        lines.append(f" 안내: {report['message']}")
    lines.append("=" * 60)
    return lines


# ---------------------------------------------------------------- 브라우저 (CDP)


def _save_screenshot(page, account: str, index: int) -> str:
    """실패·빈 결과 화면을 logs/screenshots/ 에 남긴다 (실패해도 검색은 계속)."""
    try:
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        path = SCREENSHOT_DIR / f"search_bc_{account}_{index}_{datetime.now().strftime('%H%M%S')}.png"
        page.screenshot(path=str(path), full_page=False)
        try:
            return path.relative_to(ROOT).as_posix()
        except ValueError:
            return str(path)
    except Exception:
        return ""


def _collect_cards(page) -> list[dict]:
    """상품 카드가 렌더링될 때까지 짧게 재시도하며 긁는다."""
    cards: list[dict] = []
    for attempt in range(3):
        cards = bc._extract_product_cards(page)
        if cards:
            break
        if attempt < 2:
            try:
                page.wait_for_timeout(900)
            except Exception:
                pass
    return cards or []


def search_one(page, account: str, space_id: str, query: str, limit: int, index: int) -> dict:
    """키워드 하나 검색 → 결과 dict (status · count · items · search_url · error)."""
    url = build_search_url(space_id, query)
    entry = _empty_result(query, space_id, "error")
    entry["search_url"] = url
    try:
        if not bc._safe_goto(page, url):
            entry["error"] = "검색 페이지를 열지 못했습니다."
            entry["screenshot"] = _save_screenshot(page, account, index)
            return entry
        bc._settle(page, 1.3)
        if bc._is_login_page(page):
            entry["status"] = "login_required"
            entry["error"] = LOGIN_MESSAGE
            return entry
        cards = _collect_cards(page)
        items: list[dict] = []
        for card in cards:
            item = card_to_item(card, query, len(items) + 1)
            if item is None:
                continue
            item["search_url"] = url
            items.append(item)
            if len(items) >= limit:
                break
        if not items:
            body = bc._body_text(page)
            if "결과가 없습니다" in body or "검색 결과가 없" in body:
                note = "검색 결과가 없습니다."
            else:
                note = "검색 결과 카드를 읽지 못했습니다. (페이지 구조가 바뀌었을 수 있음)"
            entry["status"] = "empty"
            entry["error"] = note
            entry["screenshot"] = _save_screenshot(page, account, index)
            return entry
        entry["items"] = items
        entry["count"] = len(items)
        entry["status"] = "ok"
        return entry
    except Exception as exc:
        entry["status"] = "error"
        entry["error"] = f"검색 중 오류: {type(exc).__name__}: {exc}"
        entry["screenshot"] = _save_screenshot(page, account, index)
        return entry


def search_account(account: str, queries: list[str], limit: int, cfg: dict, headed: bool = False) -> dict:
    """한 계정 크롬(CDP)으로 키워드들을 순서대로 검색해 보고서 dict 를 만든다."""
    account = str(account or DEFAULT_ACCOUNT).strip() or DEFAULT_ACCOUNT
    space_hint = KNOWN_SPACES.get(account, "")
    cdp_url = bc.account_cdp_url(account, cfg)

    def failed_all(status: str, error: str) -> dict:
        results = {q: _empty_result(q, space_hint, status, error) for q in queries}
        return build_report(account, space_hint, queries, limit, results, status, error)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        msg = "playwright 가 없습니다. python -m pip install -r requirements.txt 를 먼저 실행해 주세요."
        log(msg, "WARN")
        return failed_all("no_playwright", msg)

    if bc.probe_cdp(cdp_url) is None:
        chrome_bat = f"start_chrome_{account}.bat"
        msg = (
            f"크롬 CDP 연결 실패 ({cdp_url}) — 크롬 디버그 포트가 열려 있지 않습니다. "
            f"start_all.bat(또는 {chrome_bat}) 또는 GUI [크롬 열기]로 이 계정 크롬 창을 먼저 연 뒤 다시 실행하세요."
        )
        log(msg, "WARN")
        return failed_all("cdp_error", msg)

    pw = None
    browser = None
    page = None
    try:
        pw = sync_playwright().start()
        try:
            browser = pw.chromium.connect_over_cdp(cdp_url, timeout=15000)
        except Exception as exc:
            msg = (
                f"크롬 CDP 연결 실패 ({cdp_url}) — 디버그 포트는 열려 있지만 연결하지 못했습니다. "
                f"크롬 창을 닫았다가 start_all.bat(또는 start_chrome_{account}.bat)으로 다시 연 뒤 실행하세요. "
                f"({type(exc).__name__})"
            )
            log(msg, "WARN")
            return failed_all("cdp_error", msg)

        context = browser.contexts[0] if browser.contexts else browser.new_context()
        page = context.new_page()
        try:
            page.set_default_timeout(10000)
        except Exception:
            pass
        if headed:
            try:
                page.bring_to_front()
            except Exception:
                pass

        log(f"[{account}] 브랜드 커넥트 여는 중… ({cdp_url})")
        if not bc._safe_goto(page, bc.BRAND_BASE):
            msg = "brandconnect.naver.com 을 열지 못했습니다."
            log(msg, "WARN")
            return failed_all("error", msg)
        bc._settle(page, 2.0)

        if bc._is_login_page(page):
            log(LOGIN_MESSAGE, "WARN")
            return failed_all("login_required", LOGIN_MESSAGE)

        space = bc._discover_space(page, space_hint)
        if bc._is_login_page(page):
            log(LOGIN_MESSAGE, "WARN")
            return failed_all("login_required", LOGIN_MESSAGE)
        if not space:
            diag = bc._log_space_not_found(account, page)
            msg = (
                "이 계정에서 브랜드 커넥트 스페이스를 찾지 못했습니다. "
                f"(URL: {diag.get('url', '')[:120]} · 제목: {diag.get('title', '')[:60]}) "
                "— logs/brand_connect.log 에 주요 링크를 남겼습니다."
            )
            log(msg, "WARN")
            return failed_all("space_not_found", msg)

        log(f"[{account}] 스페이스 {space} — 키워드 {len(queries)}개 검색 시작")

        results: dict = {}
        login_hit = False
        for idx, q in enumerate(queries, 1):
            entry = search_one(page, account, space, q, limit, idx)
            results[q] = entry
            if entry.get("status") == "ok":
                log(f"  · '{q}' → {entry.get('count', 0)}개")
            else:
                log(f"  · '{q}' → {entry.get('status')}: {entry.get('error')}", "WARN")
            if entry.get("status") == "login_required":
                login_hit = True
                # 로그인이 풀린 뒤에는 나머지 키워드도 같은 상태로 표시하고 중단한다
                for q2 in queries[idx:]:
                    results[q2] = _empty_result(q2, space, "login_required", LOGIN_MESSAGE)
                break

        any_ok = any(r.get("status") == "ok" for r in results.values())
        if any_ok:
            status = "ok"
            message = LOGIN_MESSAGE if login_hit else ""
            if login_hit:
                log(LOGIN_MESSAGE, "WARN")
        elif login_hit:
            status, message = "login_required", LOGIN_MESSAGE
        else:
            status = "error"
            message = "검색 결과를 읽지 못했습니다. (로그인 상태·페이지 구조 확인 필요)"
        return build_report(account, space, queries, limit, results, status, message)
    except Exception as exc:
        msg = f"검색 중 오류: {type(exc).__name__}: {exc}"
        log(msg, "WARN")
        results = {q: _empty_result(q, space_hint, "error", msg) for q in queries}
        return build_report(account, space_hint, queries, limit, results, "error", msg)
    finally:
        try:
            if page is not None:
                page.close()
        except Exception:
            pass
        try:
            if browser is not None:
                browser.close()
        except Exception:
            pass
        try:
            if pw is not None:
                pw.stop()
        except Exception:
            pass


# ---------------------------------------------------------------- git


def git_pull_safe() -> None:
    """brand_connect.py 와 같은 안전한 git pull (runner.git_pull 우선)."""
    bc.git_pull_safe()


def git_commit_push(report_rel: str) -> bool:
    """검색 결과 JSON 만 커밋해 push. brand_connect.py 와 같은 잠금·재시도 규칙을 쓴다."""
    import contextlib

    with contextlib.ExitStack() as stack:
        try:
            import runner
            stack.enter_context(runner.git_lock(wait_s=20))
        except Exception as exc:
            log(f"git lock 없이 진행합니다: {type(exc).__name__}: {exc}", "WARN")
        bc._git(["add", report_rel])
        code, text = bc._git(["commit", "-m", COMMIT_MESSAGE])
        if code != 0 and "nothing to commit" in text:
            log("보고서 변경 없음 — 커밋 생략")
        elif code != 0:
            log(f"git commit 실패: {text.splitlines()[-1] if text else code}", "WARN")
            return False
        code, text = bc._git(["push"])
        low = text.lower()
        if code != 0 and any(k in low for k in ("rejected", "non-fast-forward", "fetch first")):
            log("원격에 새 커밋이 있어 pull 후 한 번 더 push 합니다...", "WARN")
            p_code, p_text = bc._git(["pull", "--rebase", "--autostash"])
            if p_code == 0:
                code, text = bc._git(["push"])
            else:
                log(f"git pull 실패: {p_text.splitlines()[-1] if p_text else p_code}", "WARN")
        if code == 0:
            log(f"✅ git push 완료 — {report_rel}")
            return True
        tail = text.splitlines()[-1] if text else str(code)
        log(f"❌ git push 실패: {tail}", "WARN")
        print("")
        if "rejected" in low or "non-fast-forward" in low or "fetch first" in low:
            print("  원격에 새 커밋이 있어 push가 거부됐습니다. 잠시 후 다시 검색하세요.")
            print("  (실행할 때마다 git pull 을 먼저 하도록 되어 있습니다.)")
        else:
            print("  GitHub 인증이 필요해 보입니다. 노트북 터미널에서 한 번 실행하세요:")
            print("      gh auth login")
            print("      gh auth setup-git")
            print("  (그 뒤 GUI 에서 [🔍 키워드 검색]을 다시 실행하면 결과가 그대로 올라갑니다.)")
        return False


# ---------------------------------------------------------------- main


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="네이버 브랜드 커넥트 키워드 상품 검색 (노트북 크롬 CDP)")
    ap.add_argument("--query", action="append", default=[], help="검색 키워드 (여러 번 지정 가능)")
    ap.add_argument("--queries", action="append", default=[], help='쉼표로 구분한 키워드 목록: "키워드1,키워드2"')
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help=f"키워드당 최대 수집 건수 (기본 {DEFAULT_LIMIT})")
    ap.add_argument("--account", default=DEFAULT_ACCOUNT, help=f"검색에 쓸 크롬 CDP 계정 (기본 {DEFAULT_ACCOUNT} · 포트 9222)")
    ap.add_argument("--wait-cdp", type=float, default=float(DEFAULT_WAIT_CDP), help=f"크롬 CDP 대기 최대 초 (기본 {DEFAULT_WAIT_CDP})")
    ap.add_argument("--lock-wait", type=float, default=float(DEFAULT_LOCK_WAIT), help=f"러너 쓰기 잠금 대기 최대 초 (기본 {int(DEFAULT_LOCK_WAIT)})")
    ap.add_argument("--no-lock", action="store_true", help="러너 쓰기 잠금 없이 검색 (테스트용)")
    ap.add_argument("--no-git", action="store_true", help="git pull·commit·push 없이 JSON 저장만")
    ap.add_argument("--out", default=str(REPORT_PATH), help="보고서 JSON 경로 (기본 reports/brand_connect_search.json)")
    ap.add_argument("--headed", action="store_true", help="(안내용) 검색 탭을 앞으로 올려 동작을 눈으로 확인")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    except Exception:
        pass
    args = parse_args(argv)
    cfg = bc.load_config()
    use_git = not args.no_git and bool(cfg.get("git_enabled", True))
    queries = resolve_queries(args)
    account = str(args.account or DEFAULT_ACCOUNT).strip() or DEFAULT_ACCOUNT
    limit = max(1, int(args.limit or DEFAULT_LIMIT))

    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path

    if use_git:
        git_pull_safe()

    cdp_url = bc.account_cdp_url(account, cfg)
    wait_cdp_s = max(0.0, float(args.wait_cdp or 0.0))
    if wait_cdp_s > 0:
        log(f"[{account}] 크롬 CDP 응답 대기 중… (최대 {int(wait_cdp_s)}초, {cdp_url})")
        if bc.wait_cdp_ready(cdp_url, wait_cdp_s):
            log(f"[{account}] 크롬 CDP 응답 확인 ({cdp_url})")
        else:
            log(
                f"[{account}] 크롬 CDP 가 {int(wait_cdp_s)}초 안에 열리지 않았습니다 ({cdp_url}). "
                f"start_all.bat(또는 start_chrome_{account}.bat) · GUI [크롬 열기]로 크롬 창을 연 뒤 다시 실행해 주세요.",
                "WARN",
            )

    log(f"브랜드 커넥트 키워드 검색 시작 — {', '.join(queries)} (키워드당 최대 {limit}개 · 계정 {account})")

    lock_held = False
    if not args.no_lock:
        ok_lock, why = bc.acquire_runner_write_lock(args.lock_wait)
        if not ok_lock:
            log(f"키워드 검색을 건너뜁니다 — {why}", "WARN")
            print("  (블로그 러너는 그대로 계속 동작합니다. 잠시 후 다시 실행해 주세요.)", flush=True)
            return EXIT_BUSY
        lock_held = True

    try:
        report = search_account(account, queries, limit, cfg, headed=bool(args.headed))
    finally:
        if lock_held:
            bc.release_runner_write_lock()

    write_report(out_path, report)
    try:
        shown = out_path.relative_to(ROOT).as_posix()
    except ValueError:
        shown = str(out_path)
    log(f"보고서 저장: {out_path}")

    for line in summary_lines(report):
        try:
            print(line, flush=True)
        except UnicodeEncodeError:
            print(line.encode("ascii", "replace").decode("ascii"), flush=True)

    if use_git:
        git_commit_push(shown)

    any_ok = any((r or {}).get("status") == "ok" for r in (report.get("results") or {}).values())
    return EXIT_OK if any_ok else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
