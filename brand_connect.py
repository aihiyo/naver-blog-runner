#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
네이버 브랜드 커넥트(쇼핑 커넥트) 실적·상품 조회 — 노트북 크롬 CDP 연결용

- 노트북에서 이미 로그인된 크롬(디버깅 포트 9222 / 9224)에 Playwright CDP 로 붙어
  brandconnect.naver.com 의 스페이스를 자동으로 찾고,
  1) '판매 실적' 탭: 최근 30일 / 전체 누적 클릭·주문·전환율·판매 개수·판매 금액·예상 수익,
     판매 상품 내역
  2) '상품 찾기' 탭: 예상 수익(또는 수수료) 높은 순 상품 10~20개
     (상품명, 스토어/판매처, 할인가·판매가, 수수료율, 예상 수익, 상품 URL)
  3) '발급 링크 관리' 탭: 최근 발급한 링크 20개
  를 읽어 reports/brand_connect.json 에 저장하고 git commit · push 를 시도합니다.

사용법
    python brand_connect.py                 # 브랜드 커넥트 가입 계정(config.json brand_connect_accounts) 조회
    python brand_connect.py --account moonikotin   # 한 계정만 (나머지 계정 결과는 유지)
    python brand_connect.py --no-git        # git 커밋·푸시 없이 JSON 저장만
    python brand_connect.py --headed        # 크롬 창을 앞으로 올려 동작을 눈으로 확인
    python brand_connect.py --wait-cdp 20 --lock-wait 300  # 자동 실행(start_all.bat · GUI 전체 시작)용

전제
    - start_all.bat (또는 start_chrome_moonikotin.bat / start_chrome_gkwlgh20.bat)으로
      띄운 크롬 창 두 개가 떠 있어야 합니다. (9222 · 9224)
    - 각 크롬 창에 해당 네이버 계정으로 로그인이 살아 있어야 합니다.
      로그인이 풀렸으면 그 크롬 창에서 로그인한 뒤 다시 실행하세요.
    - 러너(runner.py)와 같은 크롬 창을 함께 씁니다. 러너가 에디터에 글을 쓰는 동안에는
      같은 전역 쓰기 잠금(logs/.runner_write.lock)을 존중해 작성이 끝난 뒤에 조회합니다.
      --lock-wait 안에 못 잡으면 조회를 건너뛰고 종료 코드 3 으로 끝납니다(러너는 영향 없음).

결과
    reports/brand_connect.json
    → 폰의 피클 앱 > 📌 피클 컨트롤 보드 > 🛍️ 브랜드 커넥트 탭에서 그대로 보입니다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPORT_PATH = ROOT / "reports" / "brand_connect.json"
LOG_PATH = ROOT / "logs" / "brand_connect.log"

BRAND_BASE = "https://brandconnect.naver.com"
SCHEMA_VERSION = 1

# 종료 코드 (GUI · start_all.bat 자동 실행이 구분해서 안내한다)
EXIT_OK = 0
EXIT_FAILED = 1        # 조회 대상 계정이 하나도 ok 가 아님 (미로그인·CDP 오류 등)
EXIT_BUSY = 3          # 다른 러너가 원고를 쓰는 중이라 쓰기 잠금을 못 잡아 건너뜀

# 러너 전역 쓰기 잠금(logs/.runner_write.lock) 대기 기본 시간(초)
LOCK_WAIT_SECONDS = 300

# 계정 정의: 크롬 CDP 포트(config.json account_ports 우선) + 알려진 스페이스(없으면 자동 감지)
ACCOUNTS = [
    {"account": "moonikotin", "naver_id": "gkwlgh0513", "space_id": "1018265485397984", "brand_connect": True},
    {"account": "gkwlgh20", "naver_id": "gkwlgh20", "space_id": "", "brand_connect": False},
]
DEFAULT_PORTS = {"moonikotin": 9222, "gkwlgh20": 9224}
# 실제 브랜드 커넥트(쇼핑 커넥트)에 가입된 계정 — 스페이스를 가진 계정은 moonikotin 하나뿐
BRAND_CONNECT_ACCOUNTS = ["moonikotin"]
# 기본 조회 계정 (config.json brand_connect_accounts 가 있으면 그걸 쓴다)
DEFAULT_ACCOUNT = "moonikotin"
# 다른 계정(예: gkwlgh20) 글에 넣을 제휴 링크를 발급할 때 빌려 쓰는 스페이스 계정
DEFAULT_AFFILIATE_ACCOUNT = "moonikotin"

# 상품명으로 IT·가전 여부를 느슨하게 태깅할 때 쓰는 키워드
IT_KEYWORDS = [
    "노트북", "데스크탑", "데스크톱", "모니터", "TV", "텔레비전", "프로젝터", "빔프로젝터",
    "태블릿", "스마트폰", "갤럭시", "아이폰", "워치", "스마트워치", "이어폰", "헤드폰",
    "이어버드", "헤드셋", "스피커", "사운드바", "키보드", "마우스", "공유기", "SSD",
    "외장하드", "충전기", "보조배터리", "케이블", "웹캠", "프린터", "스캐너", "모니터암",
    "냉장고", "김치냉장고", "세탁기", "건조기", "에어컨", "공기청정기", "청소기",
    "로봇청소기", "정수기", "가습기", "제습기", "전자레인지", "에어프라이어", "인덕션",
    "전기밥솥", "커피머신", "믹서기", "블렌더", "토스터", "다리미", "스팀다리미",
    "드라이어", "헤어드라이어", "비데", "안마의자", "마사지기", "식기세척기", "오븐",
    "AI콤보", "스타일러", "제습", "가전", "충전", "노이즈캔슬링",
]

# 발급 링크 관리 표에서 시도해 볼 정렬 이름(정확히 일치하는 요소만 클릭)
SORT_LABELS = ["예상 수익 높은 순", "수수료 높은 순"]

# 상품 찾기 검색(/affiliate/products/search?query=)에 넣을 IT·가전 키워드
DEFAULT_IT_QUERIES = [
    "노트북", "모니터", "TV", "공기청정기",
    "로봇청소기", "가습기", "냉장고", "세탁기",
]
SEARCH_PATH = "/affiliate/products/search"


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


def norm_ws(text: str) -> str:
    """줄바꿈·연속 공백을 한 칸으로 접는다."""
    return re.sub(r"\s+", " ", str(text or "").replace("\u00a0", " ")).strip()


def _to_int(value) -> int | None:
    try:
        digits = re.sub(r"[^\d]", "", str(value))
        return int(digits) if digits else None
    except Exception:
        return None


def _to_float(value) -> float | None:
    try:
        return float(str(value).replace(",", ""))
    except Exception:
        return None


def now_label() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- 파서 (브라우저 없이도 시험 가능)

_NUM = r"([\d,]+)"


def parse_latest_update(text: str) -> str:
    """'최근 업데이트 : 2026. 12. 01' → '2026.12.01'"""
    m = re.search(r"최근\s*업데이트\s*[:：]?\s*(\d{4}\s*\.\s*\d{1,2}\s*\.\s*\d{1,2})", norm_ws(text))
    if not m:
        return ""
    return re.sub(r"\s+", "", m.group(1))


def parse_sales_summary(text: str) -> dict:
    """판매 실적 '실적 요약' 영역의 숫자 6개를 읽는다. 못 찾은 값은 None."""
    t = norm_ws(text)

    def num(pattern: str):
        m = re.search(pattern, t)
        return _to_int(m.group(1)) if m else None

    clicks = num(r"클릭\s*수\s*" + _NUM + r"\s*회")
    orders = num(r"(?:상품\s*)?주문\s*건수\s*" + _NUM + r"\s*건")
    sold_count = num(r"판매\s*개수\s*" + _NUM + r"\s*개")
    sales_amount = num(r"판매\s*금액\s*" + _NUM + r"\s*원")
    expected = num(r"예상\s*수익\s*" + _NUM + r"\s*원")
    conv = None
    m = re.search(r"전환율\s*([\d.]+)\s*%", t)
    if m:
        conv = _to_float(m.group(1))
    return {
        "clicks": clicks,
        "orders": orders,
        "conversion_rate": conv,
        "sold_count": sold_count,
        "sales_amount": sales_amount,
        "expected_revenue": expected,
    }


def _header_index(headers: list[str], *keywords: str):
    for kw in keywords:
        for i, h in enumerate(headers):
            if kw and kw in (h or ""):
                return i
    return None


def _looks_like_header(cells: list[str]) -> bool:
    joined = " ".join(cells or [])
    return any(k in joined for k in ("상품명", "상품", "스토어", "수수료", "예상 수익", "판매 금액", "수량"))


def _looks_like_product_header(headers: list[str]) -> bool:
    joined = " ".join(headers or [])
    if "상품" not in joined:
        return False
    return any(k in joined for k in ("수수료", "예상 수익", "예상수익", "할인가", "판매가", "스토어", "URL"))


def _prepare_table(table: dict):
    """(headers, rows) 로 정리. 머리글 행이 tbody 첫 줄에 있으면 머리글로 옮긴다."""
    headers = [str(h or "").strip() for h in (table.get("headers") or [])]
    rows = list(table.get("rows") or [])
    if not headers and rows and _looks_like_header(rows[0].get("cells") or []):
        headers = [str(c or "").strip() for c in rows[0].get("cells") or []]
        rows = rows[1:]
    return headers, rows


def parse_price_cell(cell: str):
    """'19,900원 39,900원' → (19900, 39900). 첫 값은 할인가(판매가), 둘째는 정가."""
    amounts = [int(x.replace(",", "")) for x in re.findall(r"([\d,]+)\s*원", str(cell or ""))]
    if not amounts:
        return None, None
    return amounts[0], (amounts[1] if len(amounts) > 1 else None)


def parse_rate_cell(cell: str):
    """'8%' → (8.0, ''), '48% 추가 3%' → (48.0, '추가 3%')"""
    s = str(cell or "")
    m = re.search(r"([\d.]+)\s*%", s)
    rate = float(m.group(1)) if m else None
    extra = ""
    m2 = re.search(r"추가\s*([\d.]+)\s*%", s)
    if m2:
        extra = f"추가 {m2.group(1)}%"
    return rate, extra


def _pick_product_link(links: list[str], url_cell: str) -> tuple[str, str]:
    """(affiliate_url, product_url) — 발급 링크(URL 셀/naver.me)와 상품 상세 링크를 고른다."""
    affiliate = ""
    product_url = ""
    cell_urls = re.findall(r"https?://[^\s\"'<>]+", str(url_cell or ""))
    if cell_urls:
        affiliate = cell_urls[0]
    for href in links or []:
        if not href:
            continue
        if "naver.me/" in href and not affiliate:
            affiliate = href
        if ("/affiliate/products/" in href or "/affiliates/" in href) and not product_url:
            product_url = href
    if not product_url:
        for href in links or []:
            if href.startswith("http") and "brandconnect.naver.com" in href:
                product_url = href
                break
    if not product_url and not affiliate:
        for href in links or []:
            if href.startswith("http"):
                product_url = href
                break
    return affiliate, product_url


def parse_product_items(tables: list[dict], with_issue_info: bool = False) -> list[dict]:
    """상품 찾기 / 발급 링크 관리 표를 상품 목록으로 바꾼다.

    표 머리글: 상품명 | 스토어 | 할인가(판매가) | 수수료 | 예상 수익 | 진행 상태 | 링크 발급일 | URL
    머리글이 없으면 이 순서(위치)로 읽는다.
    """
    items: list[dict] = []
    for table in tables or []:
        headers, rows = _prepare_table(table)
        joined = " ".join(headers)
        prod_table = _looks_like_product_header(headers)
        if headers and not prod_table:
            # 상품 표가 아닌 다른 표(필터·합계 등)는 건너뛴다.
            continue
        has_header = bool(headers)
        if has_header:
            idx = {
                "name": _header_index(headers, "상품명", "상품"),
                "store": _header_index(headers, "스토어", "판매처", "브랜드"),
                "price": _header_index(headers, "할인가", "판매가", "가격"),
                "rate": _header_index(headers, "수수료"),
                "expected": _header_index(headers, "예상 수익", "예상수익"),
                "status": _header_index(headers, "진행 상태", "진행", "상태"),
                "issued_at": _header_index(headers, "발급일", "등록일", "날짜"),
                "url": _header_index(headers, "URL", "링크"),
            }
        else:
            idx = None
        for row in rows:
            cells = [str(c or "").strip() for c in (row.get("cells") or [])]
            if not cells or len(cells) < 3:
                continue
            if has_header and len(cells) < 4:
                continue
            link_set = list(row.get("links") or [])
            if idx is None:
                # 머리글 없는 표: 위치로 읽되 가격/수수료가 있는 행만 상품으로 본다.
                m = {
                    "name": 0, "store": 1, "price": 2, "rate": 3, "expected": 4,
                    "status": 5, "issued_at": 6, "url": 7,
                }
                get = lambda key: cells[m[key]] if m.get(key) is not None and m[key] < len(cells) else ""
            else:
                get = lambda key: cells[idx[key]] if idx.get(key) is not None and idx[key] < len(cells) else ""

            name = norm_ws(get("name"))
            price_cell = get("price")
            rate_cell = get("rate")
            price, original = parse_price_cell(price_cell)
            rate, extra = parse_rate_cell(rate_cell)
            expected = _to_int(get("expected"))
            if not name:
                continue
            if idx is None and price is None and rate is None:
                continue
            affiliate, product_url = _pick_product_link(link_set, get("url"))
            item = {
                "name": name,
                "store": norm_ws(get("store")),
                "price": price,
                "original_price": original,
                "commission_rate": rate,
                "commission_extra": extra,
                "expected_revenue": expected,
                "status": norm_ws(get("status")),
                "issued_at": norm_ws(get("issued_at")),
                "affiliate_url": affiliate,
                "product_url": product_url,
            }
            if with_issue_info is False and not item["issued_at"]:
                item.pop("issued_at", None)
            items.append(item)
    return items


def parse_sales_products(tables: list[dict]) -> list[dict]:
    """판매 실적 페이지의 '판매 상품' 표를 읽는다."""
    out: list[dict] = []
    for table in tables or []:
        headers, rows = _prepare_table(table)
        if not headers:
            continue
        joined = " ".join(headers)
        if "상품" not in joined:
            continue
        if not any(k in joined for k in ("수량", "금액", "수익", "판매")):
            continue
        idx_name = _header_index(headers, "상품명", "상품")
        idx_qty = _header_index(headers, "수량", "판매 개수", "개수")
        idx_amount = _header_index(headers, "판매 금액", "결제 금액", "금액")
        idx_rev = _header_index(headers, "예상 수익", "수익", "수수료")
        if idx_name is None:
            continue
        for row in rows:
            cells = [str(c or "").strip() for c in (row.get("cells") or [])]
            if idx_name >= len(cells):
                continue
            name = norm_ws(cells[idx_name])
            if not name:
                continue
            qty = _to_int(cells[idx_qty]) if idx_qty is not None and idx_qty < len(cells) else None
            amount = _to_int(cells[idx_amount]) if idx_amount is not None and idx_amount < len(cells) else None
            rev = _to_int(cells[idx_rev]) if idx_rev is not None and idx_rev < len(cells) else None
            out.append({
                "name": name,
                "quantity": qty,
                "sales_amount": amount,
                "expected_revenue": rev,
            })
    return out


def parse_product_card(card: dict) -> dict:
    """상품 찾기 검색 결과의 ProductItem 카드(JS가 긁어온 필드)를 상품 dict 로 바꾼다.

    카드에는 '수수료 8%' 와 할인가·판매가만 있으므로 예상 수익은
    '할인가 × 수수료율' 로 계산해 expected_revenue_estimated=True 로 표시한다.
    """
    name = norm_ws(card.get("name"))
    store = norm_ws(card.get("store"))
    comm_text = str(card.get("commission_text") or "")
    rate_m = re.search(r"([\d.]+)\s*%", comm_text)
    rate = float(rate_m.group(1)) if rate_m else None
    extra = ""
    add_text = str(card.get("commission_extra") or "")
    extra_m = re.search(r"추가\s*([\d.]+)\s*%", add_text or comm_text)
    if extra_m:
        extra = f"추가 {extra_m.group(1)}%"

    sale_text = str(card.get("sale_text") or "")
    orig_text = str(card.get("original_text") or "")
    price_text = str(card.get("price_text") or "")

    sale_amounts = [int(x.replace(",", "")) for x in re.findall(r"([\d,]+)\s*원", sale_text or price_text)]
    orig_amounts = [int(x.replace(",", "")) for x in re.findall(r"([\d,]+)\s*원", orig_text)]
    if sale_amounts:
        price = sale_amounts[-1]
    else:
        price = None
    original = orig_amounts[0] if orig_amounts else None
    if original is None and len(sale_amounts) > 1:
        # 할인 표시(del)를 못 읽고 가격 문구에 '판매가 N원 할인가 M원' 이 같이 있을 때
        original, price = sale_amounts[0], sale_amounts[-1]
    disc = None
    dm = re.search(r"([\d.]+)\s*%", sale_text)
    if dm:
        disc = _to_float(dm.group(1))

    review_text = str(card.get("review_text") or "")
    rating = None
    rm = re.match(r"\s*(\d(?:\.\d+)?)", review_text)
    if rm:
        rating = _to_float(rm.group(1))
    review_count = None
    rcm = re.search(r"리뷰\s*([\d,]+)", review_text)
    if rcm:
        review_count = _to_int(rcm.group(1))

    expected = None
    if price is not None and rate is not None:
        expected = int(round(price * rate / 100.0))

    href = str(card.get("href") or card.get("product_url") or "")
    return {
        "name": name,
        "store": store,
        "price": price,
        "original_price": original,
        "discount_rate": disc,
        "commission_rate": rate,
        "commission_extra": extra,
        "expected_revenue": expected,
        "expected_revenue_estimated": expected is not None,
        "rating": rating,
        "review_count": review_count,
        "status": "ON",
        "product_url": href,
        "affiliate_url": "",
    }


def dedupe_products(items: list[dict]) -> list[dict]:
    """product_url(없으면 이름) 기준으로 중복 제거. 먼저 나온 것을 남긴다."""
    seen = set()
    out = []
    for it in items or []:
        key = (it.get("product_url") or "").strip() or (it.get("name") or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def is_it_product(name: str) -> bool:
    n = str(name or "")
    low = n.lower()
    for kw in IT_KEYWORDS:
        if kw.lower() in low:
            return True
    return False


def build_recommendations(items: list[dict], category_clicked: str = "") -> dict:
    """추천 상품 목록: 예상 수익 내림차순 정렬 후 IT·가전 태깅."""
    ordered = sorted(
        items or [],
        key=lambda x: (x.get("expected_revenue") or 0, x.get("commission_rate") or 0),
        reverse=True,
    )
    top = ordered[:20]
    it_items = [it for it in top if is_it_product(it.get("name"))]
    if category_clicked and not it_items:
        # 카테고리로 이미 IT·가전만 골라낸 경우
        it_items = list(top)
    if not it_items:
        # 이름으로 못 걸러도 고단가·고수익 상위를 그대로 추천 후보로 보여 준다
        it_items = list(top[:10])
    for it in top:
        it["is_it"] = is_it_product(it.get("name"))
    return {"items": top, "it_items": it_items}


# ---------------------------------------------------------------- 제휴 링크 발급 (쇼핑 커넥트)

# 원고 본문에서 링크가 들어갈 자리를 표시하는 문구 (runner.py 와 같은 값)
AFFILIATE_PLACEHOLDER = "[여기에 쇼핑커넥트 상품 링크 삽입]"
AFFILIATE_PLACEHOLDER_FAILED = "[여기에 쇼핑커넥트 상품 링크 삽입 (자동 발급 실패 - 수동 삽입 필요)]"

# 발급된 링크 주소 모양
NAVER_ME_RE = re.compile(r"https?://naver\.me/[A-Za-z0-9_-]+")

# 발급 버튼 이름 (상품 카드·상세·모달에서 이 글자가 든 버튼을 누른다)
ISSUE_BUTTON_RE = re.compile(r"링크\s*발급|발급하기|^발급$")

# 발급 링크 관리 표에서 '이미 발급된 링크'로 인정할 최소 점수
MATCH_THRESHOLD = 60
# 상품 찾기 검색 카드에서 '같은 상품'으로 인정할 최소 점수
CARD_MATCH_THRESHOLD = 40
# product_url 의 상품번호가 카드 링크에 그대로 있으면 무조건 이 상품 (다른 점수보다 우선)
EXACT_ID_SCORE = 1000
# 검색 카드 제목에 있으면 '다른 상품(소모품·액세서리)'으로 보는 키워드.
# 원고 product_name 에 같은 단어가 있으면(필터 상품 등) 허용한다.
ACCESSORY_KEYWORDS = (
    "소모품", "호환", "패드", "필터", "더스트백", "물걸레", "브러시",
    "케이스", "파우치", "거치대", "액세서리", "부품", "교체용",
)


def _unique(items) -> list:
    out = []
    for it in items or []:
        if it and it not in out:
            out.append(it)
    return out


def product_ids_from_url(url: str) -> list[str]:
    """상품 URL 에서 상품번호(6자리 이상 숫자)를 뽑는다.

    https://brand.naver.com/roborock/products/13069025259 → ['13069025259']
    https://brandconnect.naver.com/1018…/affiliate/products/881650733796001 → ['881650733796001']
    """
    s = str(url or "")
    ids = re.findall(r"/(?:products?|catalog)/(\d{6,})", s)
    ids += re.findall(r"[?&](?:productId|product_no|no)=(\d{6,})", s)
    ids += re.findall(r"^\s*(\d{6,})\s*$", s)
    return _unique(ids)


def flat_text(text: str) -> str:
    """비교용으로 공백·기호·대소문자를 없앤 문자열."""
    return re.sub(r"[^0-9a-z가-힣]", "", str(text or "").lower())


def name_tokens(text: str) -> list[str]:
    """상품명을 비교용 토큰으로 나눈다. (한두 글자 조각은 뺀다)"""
    raw = re.findall(r"[0-9A-Za-z가-힣]+", str(text or ""))
    return _unique([t for t in raw if len(flat_text(t)) >= 2])


def resolve_affiliate_account(account: str) -> str:
    """제휴 링크 발급에 쓸 계정. 브랜드 커넥트 미가입 계정이면 기본 가입 계정으로 바꾼다.

    예: gkwlgh20 글에 넣을 링크는 gkwlgh20 에 브랜드 커넥트가 없으므로
    moonikotin(포트 9222, 스페이스 1018265485397984)의 크롬으로 발급한다.
    """
    acc = (account or "").strip()
    if BRAND_CONNECT_ACCOUNTS and acc in BRAND_CONNECT_ACCOUNTS:
        return acc
    return DEFAULT_AFFILIATE_ACCOUNT or (BRAND_CONNECT_ACCOUNTS[0] if BRAND_CONNECT_ACCOUNTS else acc)


def normalize_affiliate_spec(raw) -> dict:
    """작업 JSON 의 affiliate_product 설정을 표준형으로 바꾼다. 쓸 값이 없으면 빈 dict.

    지원 필드
      query        검색어 (없으면 product_name 으로 검색)
      product_url  원본 브랜드스토어 URL 또는 상품번호
      product_name 상품명 (매칭 보조)
      placeholder  본문에서 링크 자리를 표시하는 문구
      min_price    판매가 하한(원). expected_price 도 같은 뜻. 이보다 싼 카드는 소모품으로 보고 탈락
    """
    if isinstance(raw, str):
        raw = {"query": raw}
    if not isinstance(raw, dict):
        return {}
    query = norm_ws(raw.get("query") or raw.get("keyword") or "")
    product_url = str(raw.get("product_url") or raw.get("url") or raw.get("product_no") or "").strip()
    product_name = norm_ws(raw.get("product_name") or raw.get("name") or "")
    placeholder = str(raw.get("placeholder") or "").strip() or AFFILIATE_PLACEHOLDER
    if not query and not product_name and not product_url:
        return {}
    ids = product_ids_from_url(product_url) + [str(x).strip() for x in (raw.get("product_ids") or [])]
    tokens = name_tokens(product_name) or name_tokens(query)
    min_price_raw = raw.get("min_price")
    if min_price_raw in (None, ""):
        min_price_raw = raw.get("expected_price")
    min_price = _to_int(min_price_raw) if min_price_raw not in (None, "") else None
    if min_price is not None and min_price <= 0:
        min_price = None
    return {
        "query": query or product_name,
        "product_url": product_url,
        "product_name": product_name,
        "placeholder": placeholder,
        "product_ids": [i for i in _unique(ids) if i],
        "tokens": tokens,
        "min_price": min_price,
    }


def search_queries(spec: dict) -> list[str]:
    """상품 찾기에서 검색할 검색어 목록. product_url(URL)은 검색어로 쓰지 않는다."""
    out: list[str] = []
    for raw in ((spec or {}).get("query"), (spec or {}).get("product_name"), (spec or {}).get("product_url")):
        q = norm_ws(raw)
        if not q or q in out:
            continue
        if re.match(r"^(?:https?://|www\.)", q, re.I) or "/" in q:
            continue
        out.append(q)
    return out


def _item_price(item: dict) -> int | None:
    """상품 dict(발급 링크 표)나 검색 카드 dict 에서 현재 판매가(원)를 읽는다."""
    if not item:
        return None
    for key in ("price", "sale_price"):
        val = item.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return int(val)
        if isinstance(val, str) and val.strip():
            got = _to_int(val)
            if got:
                return got
    for key in ("sale_text", "price_text"):
        txt = str(item.get(key) or "")
        amounts = [int(x.replace(",", "")) for x in re.findall(r"([\d,]+)\s*원", txt)]
        if amounts:
            return amounts[-1]
    return None


def _accessory_mismatch(name: str, spec: dict) -> str:
    """카드 제목에 소모품·액세서리 키워드가 있는데 원고 product_name 에는 없으면 그 키워드."""
    if not name or not spec:
        return ""
    pn = str(spec.get("product_name") or "")
    flat_pn = flat_text(pn)
    for kw in ACCESSORY_KEYWORDS:
        if kw in name and kw not in pn and kw not in flat_pn:
            return kw
    return ""


def hard_reject_reason(item: dict, spec: dict) -> str:
    """가격 하한·소모품 키워드로 '다른 상품'이 확실한 경우 그 이유. 아니면 ''."""
    if not item or not spec:
        return ""
    min_price = spec.get("min_price")
    price = _item_price(item)
    if min_price and price is not None and price < min_price:
        return f"가격 {price:,}원이 하한 {int(min_price):,}원보다 낮음"
    kw = _accessory_mismatch(str(item.get("name") or ""), spec)
    if kw:
        return f"소모품·액세서리 키워드 '{kw}'"
    return ""


def match_score(item: dict, spec: dict) -> int:
    """상품 하나가 spec 과 얼마나 같은 상품인지. 0 이면 다른 상품, 1000 이면 상품번호 확정."""
    if not item or not spec:
        return 0
    name = str(item.get("name") or "")
    urls = " ".join(str(item.get(k) or "") for k in ("product_url", "affiliate_url"))
    want_ids = set(spec.get("product_ids") or [])
    if want_ids and (set(product_ids_from_url(urls)) & want_ids or any(i in urls for i in want_ids)):
        return EXACT_ID_SCORE
    # 가격 하한보다 싼 카드(소모품)와 원고 상품명에 없는 액세서리 키워드 카드는 즉시 탈락
    if hard_reject_reason(item, spec):
        return 0

    pn = flat_text(spec.get("product_name") or "")
    fn = flat_text(name)
    if pn and fn:
        if pn == fn:
            return 95
        if pn in fn or fn in pn:
            return 85

    tokens = [t for t in (spec.get("tokens") or []) if t]
    if tokens and fn:
        hit = [t for t in tokens if flat_text(t) in fn]
        missing = [t for t in tokens if t not in hit]
        # S10·MaxV·Ultra 같은 영문·숫자 모델 토큰이 빠지면 다른 상품으로 본다
        if any(re.search(r"[A-Za-z0-9]", t) for t in missing):
            return 0
        ratio = len(hit) / len(tokens)
        if ratio >= 0.6 and len(hit) >= 2:
            return int(45 + 30 * ratio)
    return 0


def match_existing_link(items: list[dict], spec: dict) -> dict | None:
    """발급 링크 관리 표에서 같은 상품의 이미 발급된 링크 줄을 찾는다."""
    best = None
    best_score = 0
    for item in items or []:
        score = match_score(item, spec)
        if score > best_score:
            best, best_score = item, score
    return best if best_score >= MATCH_THRESHOLD else None


def _card_match_item(card: dict) -> dict:
    """검색 카드(JS 원본)를 match_score 가 읽는 상품 dict 로 바꾼다 (가격 포함)."""
    item = {
        "name": card.get("name"),
        "product_url": card.get("href") or card.get("product_url") or "",
    }
    price = _item_price(card)
    if price is not None:
        item["price"] = price
    return item


def pick_search_card(cards: list[dict], spec: dict) -> dict | None:
    """상품 찾기 검색 결과 카드 중 같은 상품을 고른다. 확실한 후보가 없으면 None."""
    best = None
    best_score = 0
    for card in cards or []:
        score = match_score(_card_match_item(card), spec)
        if score > best_score:
            best, best_score = card, score
    return best if best_score >= CARD_MATCH_THRESHOLD else None


def extract_naver_me(*values) -> str:
    """여러 문자열·목록에서 첫 naver.me 제휴 링크를 뽑는다."""
    for value in values:
        if isinstance(value, (list, tuple, set)):
            got = extract_naver_me(*value)
            if got:
                return got
            continue
        m = NAVER_ME_RE.search(str(value or ""))
        if m:
            return m.group(0)
    return ""


# ---------------------------------------------------------------- 브라우저 (CDP)

_JS_EXTRACT_TABLES = r"""
() => {
  const norm = (s) => (s || '').replace(/\u00a0/g, ' ').replace(/\s*\n\s*/g, ' ').replace(/\s{2,}/g, ' ').trim();
  const out = [];
  for (const t of document.querySelectorAll('table')) {
    const headers = Array.from(t.querySelectorAll('thead th, thead td')).map(e => norm(e.innerText)).filter(Boolean);
    let trs = Array.from(t.querySelectorAll('tbody tr'));
    if (!trs.length) {
      const all = Array.from(t.querySelectorAll('tr'));
      trs = headers.length ? all.slice(1) : all;
    }
    const rows = [];
    for (const tr of trs) {
      const cells = Array.from(tr.querySelectorAll('th, td')).map(td => norm(td.innerText));
      if (!cells.length) continue;
      const links = Array.from(tr.querySelectorAll('a[href]')).map(a => a.href).filter(Boolean);
      rows.push({cells, links});
    }
    if (rows.length) out.push({headers, rows});
  }
  return out;
}
"""

_JS_EXTRACT_ROLE_ROWS = r"""
() => {
  const norm = (s) => (s || '').replace(/\u00a0/g, ' ').replace(/\s*\n\s*/g, ' ').replace(/\s{2,}/g, ' ').trim();
  const rows = [];
  for (const r of document.querySelectorAll('[role="row"]')) {
    const cells = Array.from(r.querySelectorAll('[role="cell"],[role="gridcell"],[role="columnheader"],[role="rowheader"]')).map(c => norm(c.innerText));
    if (!cells.length) continue;
    const links = Array.from(r.querySelectorAll('a[href]')).map(a => a.href).filter(Boolean);
    rows.push({cells, links});
  }
  return rows;
}
"""

_JS_EXTRACT_LEAF_ROWS = r"""
() => {
  const norm = (s) => (s || '').replace(/\u00a0/g, ' ').replace(/\s*\n\s*/g, ' ').replace(/\s{2,}/g, ' ').trim();
  const all = Array.from(document.querySelectorAll('div, li'));
  const rows = [];
  for (const e of all) {
    const txt = norm(e.innerText);
    if (!txt || txt.length > 500) continue;
    if (!/원/.test(txt) || !/%/.test(txt)) continue;
    const kids = Array.from(e.children);
    if (kids.length < 4) continue;
    const childHasRow = kids.some(k => /원/.test(k.innerText || '') && /%/.test(k.innerText || ''));
    if (childHasRow) continue;
    const cells = kids.map(k => norm(k.innerText));
    const links = Array.from(e.querySelectorAll('a[href]')).map(a => a.href).filter(Boolean);
    rows.push({cells, links});
  }
  return rows;
}
"""

_JS_SPACE_LINKS = r"""
() => {
  const out = [];
  for (const a of document.querySelectorAll('a[href]')) {
    const m = (a.href || '').match(/brandconnect\.naver\.com\/(?:space\/)?(\d{10,})/);
    if (m) out.push({space: m[1], href: a.href, text: (a.innerText || '').trim().slice(0, 80)});
  }
  return out;
}
"""

# 상품 찾기 검색 결과의 ProductItem 카드 (Next.js CSS 모듈 클래스 접두사 ProductItem_ 는 고정)
_JS_EXTRACT_PRODUCT_CARDS = r"""
() => {
  const norm = (s) => (s || '').replace(/\u00a0/g, ' ').replace(/\s*\n\s*/g, ' ').replace(/\s{2,}/g, ' ').trim();
  const out = [];
  const cards = document.querySelectorAll('[class*="ProductItem_root"]');
  for (const c of cards) {
    const link = c.querySelector('a[href*="/affiliate/products/"]') || c.querySelector('a[href]');
    const pick = (sel) => { const e = c.querySelector(sel); return e ? norm(e.innerText) : ''; };
    const priceEl = c.querySelector('[class*="ProductItem_price_wrap"]');
    const del = priceEl ? priceEl.querySelector('del') : null;
    const ins = priceEl ? priceEl.querySelector('ins') : null;
    out.push({
      name: pick('[class*="ProductItem_title"]'),
      store: pick('[class*="ProductItem_brand_name"]'),
      commission_text: pick('[class*="ProductItem_commission__"]'),
      commission_extra: pick('[class*="ProductItem_commission_add"]'),
      price_text: priceEl ? norm(priceEl.innerText) : '',
      original_text: del ? norm(del.innerText) : '',
      sale_text: ins ? norm(ins.innerText) : '',
      review_text: pick('[class*="ProductItem_review_wrap"]'),
      href: link ? link.href : '',
      text: norm(c.innerText)
    });
  }
  if (out.length) return out;
  // 클래스 이름이 바뀌었을 때의 대비: 상품 상세 링크가 든 li 를 카드로 본다
  for (const a of document.querySelectorAll('a[href*="/affiliate/products/"]')) {
    const txt = norm(a.innerText);
    if (!txt || txt.indexOf('수수료') < 0) continue;
    const li = a.closest('li') || a;
    out.push({name: '', store: '', commission_text: '', commission_extra: '', price_text: '',
              original_text: '', sale_text: '', review_text: '', href: a.href, text: norm(li.innerText)});
  }
  return out;
}
"""


# 발급된 naver.me 주소를 페이지에서 긁어온다 (링크·입력값·data 속성·본문 텍스트)
_JS_HARVEST_NAVER_ME = r"""
() => {
  const out = new Set();
  const rx = /https?:\/\/naver\.me\/[A-Za-z0-9_-]+/g;
  const add = (v) => {
    if (!v) return;
    const s = String(v);
    rx.lastIndex = 0;
    let m;
    while ((m = rx.exec(s)) !== null) out.add(m[0]);
  };
  for (const a of document.querySelectorAll('a[href]')) add(a.href);
  for (const i of document.querySelectorAll('input, textarea')) { add(i.value); add(i.getAttribute('value')); }
  for (const e of document.querySelectorAll('[data-url], [data-clipboard-text], [data-copy], [data-href]')) {
    add(e.getAttribute('data-url'));
    add(e.getAttribute('data-clipboard-text'));
    add(e.getAttribute('data-copy'));
    add(e.getAttribute('data-href'));
  }
  try { add(document.body.innerText); } catch (e) {}
  return Array.from(out);
}
"""

# 상품 카드(또는 페이지)에서 '링크 발급 / 발급하기' 버튼을 눌러 준다
_JS_CLICK_ISSUE_IN_CARD = r"""
(href) => {
  const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const pick = (root) => {
    if (!root || !root.querySelectorAll) return null;
    for (const b of root.querySelectorAll('button, a[role="button"], a')) {
      const t = norm(b.innerText || b.textContent);
      if (!t || t.length > 20) continue;
      if (/링크\s*발급|발급하기|^발급$/.test(t)) return b;
    }
    return null;
  };
  let btn = null;
  const link = href ? Array.from(document.querySelectorAll('a[href]')).find(a => a.href === href) : null;
  if (!link) {
    btn = pick(document);
  } else {
    let node = link;
    btn = pick(link.closest('[class*="ProductItem_root"]'));
    for (let i = 0; !btn && node && i < 6; i++) { node = node.parentElement; btn = pick(node); }
  }
  if (!btn) return {ok: false, reason: 'button_not_found'};
  try { btn.scrollIntoView({block: 'center'}); } catch (e) {}
  const label = norm(btn.innerText || btn.textContent);
  btn.click();
  return {ok: true, label: label};
}
"""

# 클립보드 읽기 ('복사' 버튼을 누른 뒤 링크를 받아 오는 용도, 권한이 없으면 빈 문자열)
_JS_READ_CLIPBOARD = r"""
async () => {
  try {
    if (navigator.clipboard && navigator.clipboard.readText) return await navigator.clipboard.readText();
  } catch (e) {}
  return '';
}
"""


def _settle(page, seconds: float = 1.0) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=int(max(2.0, seconds + 3.0) * 1000))
    except Exception:
        pass
    try:
        page.wait_for_timeout(int(seconds * 1000))
    except Exception:
        pass


def _body_text(page) -> str:
    try:
        return str(page.evaluate("() => document.body ? document.body.innerText : ''") or "")
    except Exception:
        return ""


def _wait_text(page, text: str, timeout_ms: int = 10000) -> bool:
    try:
        page.wait_for_selector(f"text={text}", timeout=timeout_ms)
        return True
    except Exception:
        return False


def _is_login_page(page) -> bool:
    try:
        url = page.url or ""
    except Exception:
        url = ""
    if "nid.naver.com/nidlogin" in url or "nidlogin.naver.com" in url:
        return True
    try:
        title = page.title() or ""
    except Exception:
        title = ""
    return "NAVER 로그인" in title


def _click_text(page, text: str, exact: bool = True, timeout: int = 3000, nth_max: int = 5) -> bool:
    try:
        loc = page.get_by_text(text, exact=exact)
        count = loc.count()
    except Exception:
        return False
    for i in range(min(count, nth_max)):
        try:
            el = loc.nth(i)
            if not el.is_visible():
                continue
            el.click(timeout=timeout)
            return True
        except Exception:
            continue
    return False


def _extract_product_cards(page) -> list[dict]:
    try:
        return page.evaluate(_JS_EXTRACT_PRODUCT_CARDS) or []
    except Exception:
        return []


def _parse_card_text(text: str) -> dict:
    """클래스 선택자가 깨졌을 때 카드 전체 텍스트에서 최소한의 값을 읽는다."""
    t = norm_ws(text)
    comm = re.search(r"수수료\s*([\d.]+)\s*%", t)
    sale = re.search(r"할인가\s*([\d,]+)\s*원", t)
    orig = re.search(r"판매가\s*([\d,]+)\s*원", t)
    amounts = re.findall(r"([\d,]+)\s*원", t)
    price = _to_int(sale.group(1)) if sale else (_to_int(amounts[-1]) if amounts else None)
    original = _to_int(orig.group(1)) if orig else (None if len(amounts) < 2 else _to_int(amounts[0]))
    return {
        "name": "",
        "store": "",
        "commission_text": ("수수료 " + comm.group(1) + "%") if comm else "",
        "commission_extra": "",
        "price_text": f"{price}원" if price is not None else "",
        "original_text": f"{original}원" if original is not None else "",
        "sale_text": ("할인가 " + sale.group(0)) if sale else "",
        "review_text": "",
        "href": "",
        "text": t,
    }


def _extract_tables(page) -> list[dict]:
    """<table> → [role=row] → 리프 div 행 순서로 시도해 표를 읽는다."""
    try:
        tables = page.evaluate(_JS_EXTRACT_TABLES) or []
    except Exception:
        tables = []
    if tables:
        return tables
    try:
        role_rows = page.evaluate(_JS_EXTRACT_ROLE_ROWS) or []
    except Exception:
        role_rows = []
    if role_rows:
        return [{"headers": [], "rows": role_rows}]
    try:
        leaf_rows = page.evaluate(_JS_EXTRACT_LEAF_ROWS) or []
    except Exception:
        leaf_rows = []
    if leaf_rows:
        return [{"headers": [], "rows": leaf_rows}]
    return []


# 스페이스 번호(10자리 이상 숫자)를 찾는 정규식들 — 근거가 확실한 순서
_SPACE_TEXT_PATTERNS = [
    re.compile(r'"(?:spaceId|spaceID|space_id|spaceNo|space_no|spaceSeq|spaceSeqNo)"\s*:\s*"?(\d{10,})"?'),
    re.compile(r"brandconnect\.naver\.com/(?:space/)?(\d{10,})"),
    re.compile(r"/space/(\d{10,})"),
    re.compile(r"(?:스페이스|space)\s*(?:번호|ID|아이디|no|id)?\s*[:：#]?\s*(\d{10,})", re.I),
]

# 화면의 주요 링크(주소와 글자)를 모은다 — 스페이스를 못 찾았을 때 로그에 남길 진단용
_JS_PAGE_LINKS = r"""
(limit) => {
  const out = [];
  const seen = new Set();
  for (const a of document.querySelectorAll('a[href]')) {
    const href = a.href || '';
    if (!href || href.startsWith('javascript:')) continue;
    const text = (a.innerText || a.getAttribute('aria-label') || a.getAttribute('title') || '')
      .replace(/\s+/g, ' ').trim().slice(0, 60);
    const key = href + '|' + text;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({text: text, href: href.slice(0, 200)});
    if (out.length >= (limit || 30)) break;
  }
  return out;
}
"""

# 주소·링크·스크립트(__NEXT_DATA__ 포함)·본문에서 스페이스 번호 단서를 모은다
_JS_SPACE_HINTS = r"""
() => {
  const out = {url: '', title: '', linked: [], scripts: [], body: ''};
  try { out.url = location.href || ''; } catch (e) {}
  try { out.title = document.title || ''; } catch (e) {}
  const rxUrl = /brandconnect\.naver\.com\/(?:space\/)?(\d{10,})/g;
  const add = (arr, v) => { if (v && arr.indexOf(v) < 0) arr.push(v); };
  try {
    for (const a of document.querySelectorAll('a[href]')) {
      const href = a.href || '';
      let m;
      rxUrl.lastIndex = 0;
      while ((m = rxUrl.exec(href)) !== null) add(out.linked, m[1]);
    }
  } catch (e) {}
  try {
    const rxId = /"(?:spaceId|spaceID|space_id|spaceNo|space_no|spaceSeq|spaceSeqNo)"\s*:\s*"?(\d{10,})"?/g;
    const rxPath = /brandconnect\.naver\.com\/(?:space\/)?(\d{10,})/g;
    const rxSpace = /\/space\/(\d{10,})/g;
    const scan = (t) => {
      if (!t) return;
      let m;
      rxId.lastIndex = 0;
      while ((m = rxId.exec(t)) !== null) add(out.scripts, m[1]);
      rxPath.lastIndex = 0;
      while ((m = rxPath.exec(t)) !== null) add(out.scripts, m[1]);
      rxSpace.lastIndex = 0;
      while ((m = rxSpace.exec(t)) !== null) add(out.scripts, m[1]);
    };
    const nd = document.getElementById('__NEXT_DATA__');
    if (nd) scan(nd.textContent || '');
    for (const s of document.querySelectorAll('script')) scan(s.textContent || '');
  } catch (e) {}
  try {
    out.body = ((document.body ? document.body.innerText : '') || '').slice(0, 8000);
  } catch (e) {}
  return out;
}
"""


def space_id_from_url(url: str) -> str:
    """주소에서 스페이스 번호를 읽는다."""
    s = str(url or "")
    for pat in (
        r"brandconnect\.naver\.com/(?:space/)?(\d{10,})",
        r"[?&](?:spaceId|spaceNo|space_id|space_no)=(\d{10,})",
        r"/space/(\d{10,})",
    ):
        m = re.search(pat, s)
        if m:
            return m.group(1)
    return ""


def space_ids_from_text(text: str) -> list[str]:
    """글·스크립트에서 스페이스 번호 후보를 뽑는다 (근거가 확실한 순서)."""
    out: list[str] = []
    s = str(text or "")
    for rx in _SPACE_TEXT_PATTERNS:
        for m in rx.finditer(s):
            v = m.group(1)
            if v not in out:
                out.append(v)
    return out


def _space_hints(page) -> dict:
    try:
        data = page.evaluate(_JS_SPACE_HINTS) or {}
    except Exception:
        data = {}
    return data if isinstance(data, dict) else {}


def _space_from_context_pages(page) -> str:
    """클릭으로 새 탭이 열렸을 수 있으니 같은 크롬의 다른 탭 주소도 본다."""
    try:
        pages = list(page.context.pages)
    except Exception:
        return ""
    for p in pages:
        try:
            if p is page:
                continue
            got = space_id_from_url(p.url or "")
            if got:
                return got
            if "brandconnect.naver.com" in (p.url or ""):
                got = _detect_space(p, "")
                if got:
                    return got
        except Exception:
            continue
    return ""


def _detect_space(page, hint: str = "") -> str:
    """현재 페이지에서 브랜드 커넥트 스페이스 번호(10자리 이상 숫자)를 찾는다.

    1) 주소창 URL
    2) 스페이스 주소 링크(a[href]) 중 가장 많은 번호
    3) 스크립트·__NEXT_DATA__ 안의 spaceId / 스페이스 URL
    4) 본문의 '스페이스 번호 …' 표기
    5) 마지막으로 전달받은 hint (알고 있는 계정만)
    """
    try:
        url = page.url or ""
    except Exception:
        url = ""
    got = space_id_from_url(url)
    if got:
        return got
    try:
        links = page.evaluate(_JS_SPACE_LINKS) or []
    except Exception:
        links = []
    counts: dict[str, int] = {}
    for l in links:
        sid = str((l or {}).get("space") or "")
        if sid:
            counts[sid] = counts.get(sid, 0) + 1
    if counts:
        best = max(counts.items(), key=lambda kv: kv[1])[0]
        return best
    hints = _space_hints(page)
    for key in ("url", "linked", "scripts", "body"):
        val = hints.get(key)
        if isinstance(val, (list, tuple)):
            for item in val:
                s = str(item or "")
                if re.fullmatch(r"\d{10,}", s):
                    return s
                ids = space_ids_from_text(s)
                if ids:
                    return ids[0]
        elif isinstance(val, str):
            ids = space_ids_from_text(val)
            if ids:
                return ids[0]
    return hint or ""


def _page_link_list(page, limit: int = 30) -> list[dict]:
    try:
        links = page.evaluate(_JS_PAGE_LINKS, limit) or []
    except Exception:
        links = []
    return [l for l in links if isinstance(l, dict)]


def _space_diagnostics(page) -> dict:
    """스페이스를 못 찾았을 때 로그에 남길 현재 화면 정보."""
    hints = _space_hints(page)
    try:
        url = page.url or ""
    except Exception:
        url = ""
    url = url or str(hints.get("url") or "")
    try:
        title = page.title() or ""
    except Exception:
        title = ""
    title = title or str(hints.get("title") or "")
    try:
        body = _body_text(page)
    except Exception:
        body = str(hints.get("body") or "")
    return {
        "url": str(url),
        "title": norm_ws(title),
        "links": _page_link_list(page, 25),
        "body_scripts": [str(s) for s in (hints.get("scripts") or [])][:10],
        "text": norm_ws(body)[:300],
    }


def _log_space_not_found(account: str, page) -> dict:
    """스페이스를 못 찾았을 때 현재 URL·제목·주요 링크를 logs/brand_connect.log 에 남긴다."""
    diag = _space_diagnostics(page)
    log(f"[{account}] 스페이스 ID를 찾지 못했습니다 — URL: {diag.get('url', '')} · 제목: {diag.get('title', '')}", "WARN")
    links = diag.get("links") or []
    if links:
        parts = []
        for l in links[:15]:
            t = norm_ws(l.get("text") or "")[:30] or "(텍스트없음)"
            h = str(l.get("href") or "")[:120]
            parts.append(f"{t} → {h}")
        log(f"[{account}] 주요 링크 {len(links)}개: " + " | ".join(parts), "WARN")
    else:
        log(f"[{account}] 페이지에 링크(a[href])가 없습니다.", "WARN")
    if diag.get("body_scripts"):
        log(f"[{account}] 스크립트 안 스페이스 후보: {', '.join(diag['body_scripts'])}", "WARN")
    log(f"[{account}] 본문 앞부분: {diag.get('text', '')[:250]}", "WARN")
    return diag


SPACE_MENU_LABELS = ["쇼핑 커넥트", "쇼핑커넥트", "마이페이지", "내 스페이스", "스페이스"]
SPACE_FALLBACK_PATHS = ["/mypage", "/affiliate", "/affiliate/sales-dashboard"]


def _discover_space(page, hint: str = "") -> str:
    """스페이스 번호를 찾는다. 첫 화면에서 못 찾으면 메뉴 클릭·새 탭·리다이렉트 경로까지 시도한다."""
    space = _detect_space(page, hint)
    if space:
        return space
    # 1) 화면의 메뉴(쇼핑 커넥트·마이페이지 등)를 눌러 이동된 주소에서 찾는다
    for label in SPACE_MENU_LABELS:
        clicked = False
        for exact in (True, False):
            if not _click_text(page, label, exact=exact, timeout=2000, nth_max=3):
                continue
            clicked = True
            _settle(page, 1.8)
            if _is_login_page(page):
                return ""
            space = _detect_space(page, "") or _space_from_context_pages(page)
            if space:
                return space
            break
        if clicked:
            space = _space_from_context_pages(page)
            if space:
                return space
    # 2) 스페이스가 있으면 /{space}/... 로 넘겨 주는 경로들을 직접 열어 본다
    for path in SPACE_FALLBACK_PATHS:
        if not _safe_goto(page, BRAND_BASE + path):
            continue
        _settle(page, 1.8)
        if _is_login_page(page):
            return ""
        space = _detect_space(page, "") or _space_from_context_pages(page)
        if space:
            return space
    return ""


def _safe_goto(page, url: str, timeout: int = 30000) -> bool:
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout)
        return True
    except Exception as exc:
        log(f"페이지 이동 실패 {url}: {type(exc).__name__}", "WARN")
        return False


def _collect_sales(page, base: str) -> dict:
    """판매 실적 페이지: 최근 30일 / 전체 누적 요약 + 판매 상품."""
    result = {
        "latest_update": "",
        "recent_30d": {},
        "all_time": {},
        "sold_products": [],
        "note": "",
    }
    if not _safe_goto(page, f"{base}/affiliate/sales-dashboard"):
        result["note"] = "판매 실적 페이지를 열지 못했습니다."
        return result
    _settle(page, 2.0)
    if _is_login_page(page):
        result["note"] = "login"
        return result
    _wait_text(page, "실적 요약", 8000)

    initial = _body_text(page)
    result["latest_update"] = parse_latest_update(initial)

    # 1) 최근 30일
    clicked_recent = _click_text(page, "최근 30일", exact=True)
    if clicked_recent:
        _click_text(page, "조회하기", exact=True)
        _settle(page, 1.5)
    recent_text = _body_text(page)
    result["recent_30d"] = parse_sales_summary(recent_text)

    # 2) 전체 누적
    clicked_all = _click_text(page, "전체 누적", exact=True)
    if clicked_all:
        _click_text(page, "조회하기", exact=True)
        _settle(page, 1.8)
    all_text = _body_text(page)
    result["all_time"] = parse_sales_summary(all_text)
    result["latest_update"] = parse_latest_update(all_text) or result["latest_update"]

    tables_all = _extract_tables(page)
    sold = parse_sales_products(tables_all)
    if not sold and clicked_recent:
        # 전체 누적 표가 비어 있으면 최근 30일 표라도 남겨 둔다
        _click_text(page, "최근 30일", exact=True)
        _click_text(page, "조회하기", exact=True)
        _settle(page, 1.2)
        sold = parse_sales_products(_extract_tables(page))
    result["sold_products"] = sold

    # 요약을 하나도 못 읽었으면 초기 화면 텍스트로 재시도
    if not any(v is not None for v in result["recent_30d"].values()) and initial:
        result["recent_30d"] = parse_sales_summary(initial)
    if not any(v is not None for v in result["all_time"].values()):
        result["all_time"] = dict(result["recent_30d"]) if result["recent_30d"].get("clicks") is not None else {}

    if not any(v is not None for v in result["all_time"].values()) and not any(
        v is not None for v in result["recent_30d"].values()
    ):
        result["note"] = "실적 숫자를 읽지 못했습니다. (페이지 구조가 바뀌었을 수 있음)"
    return result


def _collect_products(page, base: str, queries: list[str] | None = None) -> dict:
    """상품 찾기(IT·가전 검색 → 고수익 상위 20개) + 발급 링크 관리(표)."""
    from urllib.parse import quote

    result = {
        "category": "",
        "sort": "",
        "sort_applied": False,
        "queries": [],
        "items": [],
        "it_items": [],
        "issued_links": [],
        "note": "",
    }

    # 1) 발급 링크 관리 — 실제 표(상품명, 스토어, 할인가/판매가, 수수료, 예상 수익, 진행 상태, 링크 발급일, URL)
    if _safe_goto(page, f"{base}/affiliate/products-link"):
        _settle(page, 2.0)
        if _is_login_page(page):
            result["note"] = "login"
            return result
        # '예상 수익 높은 순' 으로 정렬해 두면 상위가 고수익이 된다
        for label in SORT_LABELS:
            if _click_text(page, label, exact=True, timeout=2000, nth_max=2):
                result["sort"] = label
                result["sort_applied"] = True
                _settle(page, 1.2)
                break
        issued = parse_product_items(_extract_tables(page), with_issue_info=True)
        result["issued_links"] = issued[:20]

    # 2) 상품 찾기 검색 — IT·가전 키워드로 검색 결과 카드(ProductItem)를 모은다
    found: list[dict] = []
    for kw in (queries or DEFAULT_IT_QUERIES):
        url = f"{base}{SEARCH_PATH}?query={quote(kw)}&tab=product"
        if not _safe_goto(page, url):
            continue
        _settle(page, 1.3)
        if _is_login_page(page):
            result["note"] = "login"
            return result
        cards = _extract_product_cards(page)
        got = 0
        for card in cards:
            item = parse_product_card(card)
            if not item.get("name"):
                # 클래스 선택자가 깨진 경우: 카드 텍스트에서 최소한의 값만 읽어 보완
                fb = _parse_card_text(card.get("text") or "")
                if fb.get("commission_text"):
                    item = parse_product_card(fb)
                    item["product_url"] = card.get("href") or ""
                else:
                    continue
            item["query"] = kw
            found.append(item)
            got += 1
        if got:
            result["queries"].append(kw)
            log(f"  · 상품 검색 '{kw}' → {got}개")

    found = dedupe_products(found)
    top = sorted(
        found,
        key=lambda x: (x.get("expected_revenue") or 0, x.get("commission_rate") or 0),
        reverse=True,
    )[:20]

    if top:
        result["items"] = top
        result["it_items"] = top  # 검색어 자체가 IT·가전이라 결과 전부를 추천으로 쓴다
        result["category"] = "IT·가전 검색어: " + ", ".join(result["queries"])
    else:
        # 검색 결과를 못 건졌으면 발급 링크 관리 표의 고수익 상품을 대신 추천으로
        rec = build_recommendations(issued, "")
        result["items"] = rec["items"]
        result["it_items"] = rec["it_items"] if rec["it_items"] else rec["items"][:10]
        result["category"] = "발급 링크 관리"
        if not issued:
            result["note"] = "상품 목록을 읽지 못했습니다. (로그인 상태·페이지 구조 확인 필요)"
    return result


# ---------------------------------------------------------------- 링크 발급 (러너가 부름)

def _harvest_naver_me(page) -> str:
    """지금 페이지에서 naver.me 주소를 긁어온다."""
    try:
        vals = page.evaluate(_JS_HARVEST_NAVER_ME) or []
    except Exception:
        vals = []
    return extract_naver_me(list(vals) + [_body_text(page)])


def _read_clipboard(page) -> str:
    """클립보드에서 naver.me 주소를 읽는다 (권한이 없으면 빈 문자열)."""
    try:
        page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=BRAND_BASE)
    except Exception:
        pass
    try:
        text = page.evaluate(_JS_READ_CLIPBOARD)
    except Exception:
        text = ""
    return extract_naver_me(text)


def _click_copy_and_read(page) -> str:
    """'복사' 버튼을 눌러 클립보드로 발급 링크를 받는다."""
    for label in ("복사", "링크 복사", "URL 복사"):
        if _click_text(page, label, exact=False, timeout=1500, nth_max=3):
            _settle(page, 0.6)
            got = _read_clipboard(page)
            if got:
                return got
    return ""


# 행 하나(상품명 일치) 안에서만 naver.me 주소를 긁는다 — 다른 행 링크를 잘못 가져오지 않게
_JS_NAVER_ME_IN_ROW = r"""
(name) => {
  const rx = /https?:\/\/naver\.me\/[A-Za-z0-9_-]+/g;
  const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const key = norm(name).slice(0, 18);
  const out = [];
  const add = (v) => {
    if (!v) return;
    const s = String(v);
    rx.lastIndex = 0;
    let m;
    while ((m = rx.exec(s)) !== null) { if (out.indexOf(m[0]) < 0) out.push(m[0]); }
  };
  if (!key) return out;
  const rows = document.querySelectorAll('tr, [role="row"], li');
  for (const r of rows) {
    const t = norm(r.innerText);
    if (!t || t.indexOf(key) < 0) continue;
    for (const a of r.querySelectorAll('a[href]')) add(a.href);
    for (const i of r.querySelectorAll('input, textarea')) { add(i.value); add(i.getAttribute('value')); }
    for (const e of r.querySelectorAll('[data-url], [data-clipboard-text], [data-copy], [data-href]')) {
      add(e.getAttribute('data-url'));
      add(e.getAttribute('data-clipboard-text'));
      add(e.getAttribute('data-copy'));
      add(e.getAttribute('data-href'));
    }
    add(t);
  }
  return out;
}
"""

# 그 행 안의 '복사' 버튼을 누른다
_JS_CLICK_COPY_IN_ROW = r"""
(name) => {
  const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const key = norm(name).slice(0, 18);
  if (!key) return false;
  const rows = document.querySelectorAll('tr, [role="row"], li');
  for (const r of rows) {
    const t = norm(r.innerText);
    if (!t || t.indexOf(key) < 0) continue;
    for (const b of r.querySelectorAll('button, a, [role="button"]')) {
      const bt = norm(b.innerText || b.textContent || b.getAttribute('aria-label'));
      if (bt && bt.length <= 20 && /복사/.test(bt)) { try { b.click(); return true; } catch (e) {} }
    }
  }
  return false;
}
"""


def _harvest_naver_me_in_row(page, name: str) -> str:
    try:
        vals = page.evaluate(_JS_NAVER_ME_IN_ROW, name or "") or []
    except Exception:
        vals = []
    return extract_naver_me(list(vals))


def _click_copy_in_row(page, name: str) -> bool:
    try:
        return bool(page.evaluate(_JS_CLICK_COPY_IN_ROW, name or ""))
    except Exception:
        return False


def _read_issued_row_link(page, item: dict) -> str:
    """발급 링크 관리 표의 한 줄에서 링크를 읽는다 (URL 셀 → 그 행 안 링크/복사 → 화면 전체 링크 → 복사 버튼)."""
    got = extract_naver_me(item.get("affiliate_url"), item.get("product_url"))
    if got:
        return got
    name = str(item.get("name") or "")
    got = _harvest_naver_me_in_row(page, name)
    if got:
        return got
    if name and _click_copy_in_row(page, name):
        _settle(page, 0.6)
        got = _read_clipboard(page)
        if got:
            return got
    got = _harvest_naver_me(page)
    if got:
        return got
    return _click_copy_and_read(page)


def _click_issue_button(page, href: str) -> str:
    """상품 카드의 '링크 발급' 버튼을 누른다. 'ok:버튼이름' / 'no:이유' 로 결과를 알려 준다."""
    try:
        res = page.evaluate(_JS_CLICK_ISSUE_IN_CARD, href or "") or {}
    except Exception as exc:
        return f"error:{type(exc).__name__}"
    if res.get("ok"):
        return "ok:" + str(res.get("label") or "")
    return "no:" + str(res.get("reason") or "")


def _issue_in_tab(page, account: str, spec: dict, logf) -> dict:
    """열어 둔 탭 하나로 링크 발급을 시도한다. 실패해도 예외 없이 결과 dict 로 돌려준다."""
    from urllib.parse import quote

    out = {
        "status": "failed",
        "url": "",
        "source": "",
        "space_id": "",
        "account": account,
        "query": spec.get("query", ""),
        "product_name": spec.get("product_name", ""),
        "message": "",
        "steps": [],
    }
    hint = ""
    for known in ACCOUNTS:
        if known["account"] == account:
            hint = known.get("space_id") or ""
            break
    try:
        page.set_default_timeout(10000)
    except Exception:
        pass

    if not _safe_goto(page, BRAND_BASE):
        out["message"] = "brandconnect.naver.com 을 열지 못했습니다."
        return out
    _settle(page, 1.6)
    if _is_login_page(page):
        out["status"] = "login_required"
        out["message"] = "네이버 로그인이 풀렸어요. 이 계정 크롬 창에서 로그인한 뒤 다시 실행해 주세요."
        return out

    space = _discover_space(page, hint)
    if _is_login_page(page):
        out["status"] = "login_required"
        out["message"] = "네이버 로그인이 풀렸어요. 이 계정 크롬 창에서 로그인한 뒤 다시 실행해 주세요."
        return out
    if not space:
        diag = _log_space_not_found(account, page)
        out["status"] = "space_not_found"
        out["message"] = (
            "브랜드 커넥트 스페이스를 찾지 못했습니다. "
            f"(URL: {diag.get('url', '')[:120]} · 제목: {diag.get('title', '')[:60]})"
        )
        return out
    out["space_id"] = space
    base = f"{BRAND_BASE}/{space}"

    # 1) 이미 발급된 링크가 있으면 그 주소를 그대로 쓴다
    if _safe_goto(page, f"{base}/affiliate/products-link"):
        _settle(page, 2.0)
        if _is_login_page(page):
            out["status"] = "login_required"
            out["message"] = "발급 링크 관리 페이지에서 로그인이 풀렸어요."
            return out
        issued = parse_product_items(_extract_tables(page), with_issue_info=True)
        out["steps"].append(f"발급 링크 관리 {len(issued)}건 확인")
        hit = match_existing_link(issued, spec)
        if hit:
            url = _read_issued_row_link(page, hit)
            if url:
                out.update(
                    status="ok",
                    url=url,
                    source="existing",
                    message=f"이미 발급된 링크를 그대로 넣었습니다. ({norm_ws(hit.get('name'))[:40]})",
                )
                logf(f"[{account}] 기존 발급 링크 재사용: {url}")
                return out
            out["steps"].append("같은 상품의 발급 기록은 있지만 주소를 읽지 못해 새로 발급을 시도합니다.")
            logf(f"[{account}] 기존 발급 기록은 있지만 주소를 읽지 못했습니다. 새 발급을 시도합니다.", "WARN")

    # 2) 상품 찾기에서 검색해 링크 발급
    queries: list[str] = search_queries(spec)
    last_note = ""
    for q in queries:
        url = f"{base}{SEARCH_PATH}?query={quote(q)}&tab=product"
        if not _safe_goto(page, url):
            continue
        _settle(page, 1.7)
        if _is_login_page(page):
            out["status"] = "login_required"
            out["message"] = "상품 찾기 페이지에서 로그인이 풀렸어요."
            return out
        cards = _extract_product_cards(page)
        out["steps"].append(f"상품 검색 '{q}' → 카드 {len(cards)}개")
        if not cards:
            last_note = f"검색어 '{q}' 결과가 없습니다."
            continue
        card = pick_search_card(cards, spec)
        note = ""
        if card is None:
            if len(cards) == 1 and not hard_reject_reason(_card_match_item(cards[0]), spec):
                card = cards[0]
                note = "이름이 정확히 맞는 카드가 없어 검색 결과 1건으로 진행했습니다. "
            else:
                names = ", ".join(norm_ws(c.get("name"))[:24] for c in cards[:3])
                last_note = f"검색어 '{q}' 결과에서 같은 상품을 고르지 못했습니다. (후보: {names})"
                out["steps"].append(last_note)
                continue
        label = _click_issue_button(page, str(card.get("href") or ""))
        out["steps"].append(f"링크 발급 버튼: {label}")
        if not label.startswith("ok"):
            last_note = f"'{norm_ws(card.get('name'))[:30]}' 카드에서 링크 발급 버튼을 찾지 못했습니다."
            continue
        _settle(page, 1.8)

        got = _harvest_naver_me(page)
        if not got:
            got = _click_copy_and_read(page)
        if not got and _safe_goto(page, f"{base}/affiliate/products-link"):
            # 방금 발급한 링크가 관리 표 맨 위에 생긴다
            _settle(page, 1.8)
            again = parse_product_items(_extract_tables(page), with_issue_info=True)
            hit2 = match_existing_link(again, spec)
            if hit2:
                got = _read_issued_row_link(page, hit2)
        if got:
            out.update(
                status="ok",
                url=got,
                source="issued",
                message=(note + "새로 발급한 링크를 넣었습니다.").strip(),
            )
            logf(f"[{account}] 쇼핑커넥트 링크 발급 완료: {got}")
            return out
        last_note = "발급 버튼은 눌렀지만 naver.me 주소를 읽지 못했습니다."

    out["message"] = last_note or "제휴 대상 상품을 찾지 못했습니다. 브랜드 커넥트에서 직접 발급해 주세요."
    return out


def issue_affiliate_link(account: str, spec, cfg: dict | None = None, page=None, log_fn=None, pw=None) -> dict:
    """한 계정에서 제휴(쇼핑 커넥트) 링크를 발급해 naver.me 주소를 돌려준다.

    page 를 주면 그 브라우저의 새 탭에서 발급하고 탭을 닫는다(블로그 에디터 탭은 건드리지 않는다).
    page 가 없으면 그 계정의 크롬 CDP(config.json account_ports)에 직접 붙어서 한다.
    pw 를 주면 그 Playwright 인스턴스로 CDP 에 붙는다 — 러너가 이미 sync_playwright 를 돌리고 있는
    같은 스레드에서 새로 start() 하면 'Playwright Sync API inside the asyncio loop' 오류가 나므로.
    어떤 실패에도 예외를 던지지 않고 status·url·source·message 가 든 dict 를 돌려준다.
    """
    logf = log_fn or log
    spec = normalize_affiliate_spec(spec)
    requested = (account or "").strip()
    account = resolve_affiliate_account(requested)
    if requested and account != requested:
        logf(f"[{requested}] 브랜드 커넥트 미가입 계정이라 '{account}' 스페이스로 링크를 발급합니다.")
    out = {
        "status": "failed",
        "url": "",
        "source": "",
        "space_id": "",
        "account": account,
        "query": spec.get("query", "") if spec else "",
        "product_name": spec.get("product_name", "") if spec else "",
        "message": "",
        "steps": [],
    }
    if not spec:
        out["message"] = "affiliate_product 에 query·product_name·product_url 이 모두 없습니다."
        return out

    own_pw = None
    browser = None
    tab = None
    try:
        if page is not None:
            tab = page.context.new_page()
        else:
            cfg = cfg or load_config()
            try:
                import runner as _runner  # 같은 폴더의 runner.py — 계정 포트 계산 재사용

                cdp_url = _runner.account_debug_url(account, cfg)
            except Exception:
                port = (cfg.get("account_ports") or {}).get(account) or DEFAULT_PORTS.get(account, 9222)
                cdp_url = f"http://127.0.0.1:{int(port)}"
            pw_obj = pw
            if pw_obj is None:
                # 러너가 같은 스레드에서 Playwright 를 이미 쓰고 있으면 그 인스턴스를 빌려 쓴다.
                # (같은 스레드에서 stop() 없이 sync_playwright().start() 를 또 하면
                #  'Playwright Sync API inside the asyncio loop' 오류가 난다)
                try:
                    import runner as _runner2

                    borrow = getattr(_runner2, "shared_playwright", None)
                    if callable(borrow):
                        pw_obj = borrow()
                except Exception:
                    pw_obj = None
                if pw_obj is None:
                    from playwright.sync_api import sync_playwright

                    pw_obj = sync_playwright().start()
                    own_pw = pw_obj
            browser = pw_obj.chromium.connect_over_cdp(cdp_url, timeout=15000)
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            tab = context.new_page()
        return _issue_in_tab(tab, account, spec, logf)
    except Exception as exc:
        out["message"] = f"링크 발급 중 오류: {type(exc).__name__}: {exc}"
        logf(f"[{account}] {out['message']}", "WARN")
        return out
    finally:
        try:
            if tab is not None:
                tab.close()
        except Exception:
            pass
        try:
            if browser is not None:
                browser.close()
        except Exception:
            pass
        try:
            if own_pw is not None:
                own_pw.stop()
        except Exception:
            pass
        if page is not None:
            # 발급용 탭을 닫았으니 원래 화면(에디터)을 다시 앞으로
            try:
                page.bring_to_front()
            except Exception:
                pass


def collect_account(acct: dict, cfg: dict) -> dict:
    """한 계정의 브랜드 커넥트 자료를 모은다."""
    account = acct["account"]
    out = {
        "account": account,
        "naver_id": acct.get("naver_id") or account,
        "status": "error",
        "message": "",
        "space_id": acct.get("space_id") or "",
        "space_url": "",
        "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "sales": {"latest_update": "", "recent_30d": {}, "all_time": {}, "sold_products": [], "note": ""},
        "products": {"category": "", "sort": "", "sort_applied": False, "items": [], "it_items": [], "issued_links": [], "note": ""},
    }

    cdp_url = account_cdp_url(account, cfg)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        out["status"] = "no_playwright"
        out["message"] = "playwright 가 없습니다. python -m pip install -r requirements.txt 를 먼저 실행해 주세요."
        return out

    pw = None
    browser = None
    page = None
    try:
        pw = sync_playwright().start()
        try:
            browser = pw.chromium.connect_over_cdp(cdp_url, timeout=15000)
        except Exception as exc:
            out["status"] = "cdp_error"
            chrome_bat = f"start_chrome_{account}.bat"
            if probe_cdp(cdp_url) is None:
                out["message"] = (
                    f"크롬 CDP 연결 실패 ({cdp_url}) — 크롬 디버그 포트가 열려 있지 않습니다. "
                    f"start_all.bat(또는 {chrome_bat})으로 이 계정 크롬 창을 먼저 연 뒤 다시 실행하세요. "
                    f"({type(exc).__name__})"
                )
            else:
                out["message"] = (
                    f"크롬 CDP 연결 실패 ({cdp_url}) — 디버그 포트는 열려 있지만 연결하지 못했습니다. "
                    f"크롬 창을 닫았다가 start_all.bat(또는 {chrome_bat})으로 다시 연 뒤 실행하세요. "
                    f"({type(exc).__name__}: {exc})"
                )
            log(f"[{account}] {out['message']}", "WARN")
            return out
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        page = context.new_page()
        try:
            page.set_default_timeout(10000)
        except Exception:
            pass

        log(f"[{account}] 브랜드 커넥트 여는 중… ({cdp_url})")
        if not _safe_goto(page, BRAND_BASE):
            out["status"] = "error"
            out["message"] = "brandconnect.naver.com 을 열지 못했습니다."
            return out
        _settle(page, 2.0)

        if _is_login_page(page):
            out["status"] = "login_required"
            out["message"] = "네이버 로그인이 풀려 있어요. 이 계정 크롬 창에서 로그인한 뒤 다시 실행해 주세요."
            return out

        space = _discover_space(page, out["space_id"])
        if _is_login_page(page):
            out["status"] = "login_required"
            out["message"] = "네이버 로그인이 풀려 있어요. 이 계정 크롬 창에서 로그인한 뒤 다시 실행해 주세요."
            return out
        if not space:
            diag = _log_space_not_found(account, page)
            out["space_not_found"] = {
                "url": diag.get("url", ""),
                "title": diag.get("title", ""),
                "links": (diag.get("links") or [])[:10],
            }
            if not acct.get("brand_connect", True) or account not in BRAND_CONNECT_ACCOUNTS:
                out["status"] = "not_registered"
                out["message"] = (
                    "브랜드 커넥트 미가입 계정(건너뜀) — "
                    f"(URL: {diag.get('url', '')[:120]} · 제목: {diag.get('title', '')[:60]})"
                )
            else:
                out["status"] = "space_not_found"
                out["message"] = (
                    "이 계정에서 브랜드 커넥트 스페이스를 찾지 못했습니다. "
                    f"(URL: {diag.get('url', '')[:120]} · 제목: {diag.get('title', '')[:60]}) "
                    "— logs/brand_connect.log 에 주요 링크를 남겼습니다."
                )
            return out

        out["space_id"] = space
        base = f"{BRAND_BASE}/{space}"
        out["space_url"] = f"{base}/affiliate/sales-dashboard"

        sales = _collect_sales(page, base)
        if sales.get("note") == "login":
            out["status"] = "login_required"
            out["message"] = "판매 실적 페이지에서 로그인이 풀려 있어요."
            return out
        out["sales"] = sales

        q_override = cfg.get("brand_connect_queries")
        queries = [str(q).strip() for q in q_override if str(q).strip()] if isinstance(q_override, list) and q_override else None
        products = _collect_products(page, base, queries)
        if products.get("note") == "login":
            out["status"] = "login_required"
            out["message"] = "상품 찾기 페이지에서 로그인이 풀려 있어요."
            return out
        out["products"] = products

        out["status"] = "ok"
        out["message"] = ""
        notes = [n for n in (sales.get("note"), products.get("note")) if n]
        if notes:
            out["message"] = " · ".join(notes)
        log(
            f"[{account}] 완료 · space {space} · 누적 클릭 {sales['all_time'].get('clicks')} · "
            f"주문 {sales['all_time'].get('orders')} · 예상 수익 {sales['all_time'].get('expected_revenue')}원 · "
            f"추천 상품 {len(products['it_items'])}개"
        )
        return out
    except Exception as exc:
        out["status"] = "error"
        out["message"] = f"조회 중 오류: {type(exc).__name__}: {exc}"
        log(f"[{account}] 오류: {type(exc).__name__}: {exc}", "WARN")
        return out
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


# ---------------------------------------------------------------- 보고서 / git

def account_cdp_url(account: str, cfg: dict) -> str:
    """계정 크롬의 CDP 주소 (config.json account_ports 우선, 없으면 기본 포트)."""
    try:
        import runner  # 같은 폴더의 runner.py — 계정 포트 계산 재사용
        return runner.account_debug_url(account, cfg)
    except Exception:
        port = (cfg.get("account_ports") or {}).get(account) or DEFAULT_PORTS.get(account, 9222)
        return f"http://127.0.0.1:{int(port)}"


def probe_cdp(cdp_url: str, timeout: float = 1.5) -> dict | None:
    """크롬 CDP /json/version 이 실제 크롬 응답인지 확인해 JSON(dict)을 돌려준다.

    - 시스템 프록시를 타지 않도록 빈 ProxyHandler 로 연다.
    - HTTP 200 이어도 /json/version JSON 에 Browser / webSocketDebuggerUrl 이 있어야 크롬으로 본다.
    - 연결 거부·시간 초과·다른 응답이면 None.
    """
    import json as _json
    import urllib.request
    url = str(cdp_url).rstrip("/") + "/json/version"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            body = resp.read(8192)
        data = _json.loads(body.decode("utf-8", errors="replace"))
    except Exception:
        return None
    if isinstance(data, dict) and ("Browser" in data or "webSocketDebuggerUrl" in data):
        return data
    return None


def wait_cdp_ready(cdp_url: str, timeout_s: float = 0.0, interval: float = 1.0) -> bool:
    """크롬 CDP /json/version 이 응답할 때까지 기다린다. timeout_s<=0 이면 즉시 확인만 한다."""
    deadline = time.time() + max(0.0, float(timeout_s))
    while True:
        if probe_cdp(cdp_url) is not None:
            return True
        if time.time() >= deadline:
            return False
        time.sleep(interval)


def acquire_runner_write_lock(wait_s: float = LOCK_WAIT_SECONDS) -> tuple[bool, str]:
    """runner.py 의 전역 쓰기 잠금(logs/.runner_write.lock)을 잡는다.

    브랜드 커넥트는 러너와 같은 크롬(9222 moonikotin)에 새 탭을 열어 조회하므로,
    러너가 에디터에 글을 쓰는 동안(쓰기 잠금 보유 중) 겹치지 않도록 같은 잠금을 존중한다.
    wait_s 안에 못 잡으면 (False, 이유) 를 돌려준다 → 호출부는 조회를 건너뛴다.
    runner 모듈을 불러오지 못하면 잠금 없이 진행한다(동기화를 막지 않는 쪽 우선).
    """
    try:
        import runner
    except Exception as exc:
        log(f"runner 모듈을 불러오지 못해 쓰기 잠금 없이 진행합니다: {type(exc).__name__}: {exc}", "WARN")
        return True, ""
    try:
        ok = runner.acquire_write_lock(wait_s=max(0.0, float(wait_s)))
    except Exception as exc:
        log(f"쓰기 잠금 처리 중 오류 — 잠금 없이 진행합니다: {type(exc).__name__}: {exc}", "WARN")
        return True, ""
    if not ok:
        return False, "다른 러너가 원고를 쓰는 중입니다. 블로그 작성이 끝난 뒤 다시 실행하세요."
    log("러너 쓰기 순서 잠금 획득 — 브랜드 커넥트 조회를 시작합니다.")
    return True, ""


def release_runner_write_lock() -> None:
    """acquire_runner_write_lock 으로 잡은 전역 쓰기 잠금을 놓는다."""
    try:
        import runner
        runner.release_write_lock()
    except Exception as exc:
        log(f"쓰기 잠금을 풀지 못했습니다: {type(exc).__name__}: {exc}", "WARN")


def load_config() -> dict:
    cfg = {
        "chrome_debug_url": "http://127.0.0.1:9222",
        "account_ports": dict(DEFAULT_PORTS),
        "git_enabled": True,
    }
    path = ROOT / "config.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update(data)
        except Exception as exc:
            log(f"config.json 을 읽지 못했습니다: {exc}", "WARN")
    return cfg


def build_report(new_entries: list[dict], previous: dict | None = None) -> dict:
    """새 계정 결과를 기존 보고서와 합친다 (--account 로 한 계정만 돌렸을 때 나머지 유지)."""
    accounts: list[dict] = []
    by_name: dict[str, dict] = {}
    if isinstance(previous, dict):
        for entry in previous.get("accounts") or []:
            if isinstance(entry, dict) and entry.get("account"):
                by_name[entry["account"]] = entry
    for entry in new_entries:
        by_name[entry["account"]] = entry

    # 표시 순서: moonikotin → gkwlgh20 → 그 외
    order = [a["account"] for a in ACCOUNTS]
    for name in by_name:
        if name not in order:
            order.append(name)
    for name in order:
        if name in by_name:
            accounts.append(by_name[name])

    return {
        "schema": SCHEMA_VERSION,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "generated_at_label": now_label(),
        "source": "naver-blog-runner/brand_connect.py",
        "accounts": accounts,
    }


def _git(args: list[str], timeout: int = 120) -> tuple[int, str]:
    import subprocess
    try:
        # encoding 을 지정하지 않으면 Windows 로캘(cp949)로 디코딩하다 git 의 UTF-8 한글
        # 출력(커밋 메시지·파일 이름 등)에서 UnicodeDecodeError 가 난다.
        out = subprocess.run(
            ["git", *args], cwd=str(ROOT), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
        return out.returncode, ((out.stdout or "") + (out.stderr or "")).strip()
    except FileNotFoundError:
        return 127, "git 이 설치되어 있지 않습니다."
    except subprocess.TimeoutExpired:
        return 124, "git 명령이 시간 초과됐습니다."


def git_pull_safe() -> None:
    try:
        import runner
        runner.git_pull()
    except Exception:
        _git(["rebase", "--abort"])
        _git(["merge", "--abort"])
        code, text = _git(["pull", "--rebase", "--autostash"])
        log("git pull 완료" if code == 0 else f"git pull 실패(무시하고 진행): {text[-200:]}")


def git_commit_push(report_rel: str) -> bool:
    """보고서만 커밋해 push. 실패(403 포함)하면 gh auth login 안내를 콘솔에 출력한다.

    runner.git_lock 은 @contextmanager 로 감싼 함수라서 'with runner.git_lock(...):' 로 바로 써야 한다.
    (lock = runner.git_lock(...) 뒤 with lock(): 로 부르면 ContextDecorator.__call__ 오류가 난다)
    """
    import contextlib

    with contextlib.ExitStack() as stack:
        try:
            import runner
            stack.enter_context(runner.git_lock(wait_s=20))
        except Exception as exc:
            log(f"git lock 없이 진행합니다: {type(exc).__name__}: {exc}", "WARN")
        _git(["add", report_rel])
        code, text = _git(["commit", "-m", "chore: 브랜드 커넥트 실적·추천 상품 조회 결과 갱신"])
        if code != 0 and "nothing to commit" in text:
            log("보고서 변경 없음 — 커밋 생략")
        elif code != 0:
            log(f"git commit 실패: {text.splitlines()[-1] if text else code}", "WARN")
            return False
        code, text = _git(["push"])
        low = text.lower()
        if code != 0 and any(k in low for k in ("rejected", "non-fast-forward", "fetch first")):
            # 러너가 그사이 결과를 push 한 뒤라 원격이 앞서 있으면, 한 번 pull --rebase 후 다시 push
            log("원격에 새 커밋이 있어 pull 후 한 번 더 push 합니다...", "WARN")
            p_code, p_text = _git(["pull", "--rebase", "--autostash"])
            if p_code == 0:
                code, text = _git(["push"])
            else:
                log(f"git pull 실패: {p_text.splitlines()[-1] if p_text else p_code}", "WARN")
        if code == 0:
            log("✅ git push 완료 — reports/brand_connect.json")
            return True
        tail = text.splitlines()[-1] if text else str(code)
        log(f"❌ git push 실패: {tail}", "WARN")
        print("")
        low = text.lower()
        if "rejected" in low or "non-fast-forward" in low or "fetch first" in low:
            print("  원격에 새 커밋이 있어 push가 거부됐습니다. sync_brand_connect.bat 을 한 번 더 실행하세요.")
            print("  (실행할 때마다 git pull 을 먼저 하도록 되어 있습니다.)")
        else:
            print("  GitHub 인증이 필요해 보입니다. 노트북 터미널에서 한 번 실행하세요:")
            print("      gh auth login")
            print("      gh auth setup-git")
            print("  (그 뒤 sync_brand_connect.bat 을 다시 실행하면 결과가 그대로 올라갑니다.)")
        return False


# ---------------------------------------------------------------- main

def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="네이버 브랜드 커넥트 실적·추천 상품 조회 (노트북 크롬 CDP)")
    ap.add_argument("--account", action="append", default=[], help="이 계정만 조회 (moonikotin / gkwlgh20). 여러 번 가능")
    ap.add_argument("--no-git", action="store_true", help="git pull·commit·push 없이 JSON 저장만")
    ap.add_argument("--out", default=str(REPORT_PATH), help="보고서 JSON 경로")
    ap.add_argument("--headed", action="store_true", help="(안내용) 브라우저는 크롬 창에 새 탭으로 열립니다")
    ap.add_argument(
        "--lock-wait", type=float, default=LOCK_WAIT_SECONDS,
        help="러너 전역 쓰기 잠금을 기다리는 최대 초 (기본 300, 0이면 바로 확인만)",
    )
    ap.add_argument(
        "--wait-cdp", type=float, default=0.0,
        help="크롬 CDP 포트가 열릴 때까지 기다리는 최대 초 (sync_brand_connect.bat 이 자동으로 60초를 붙임)",
    )
    ap.add_argument("--no-lock", action="store_true", help="러너 쓰기 잠금 없이 조회 (테스트용)")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    except Exception:
        pass
    args = parse_args(argv)
    cfg = load_config()
    use_git = not args.no_git and bool(cfg.get("git_enabled", True))

    wanted = [a.strip() for a in (args.account or []) if a.strip()]
    if wanted:
        targets = [a for a in ACCOUNTS if a["account"] in wanted]
        unknown = [w for w in wanted if w not in [a["account"] for a in ACCOUNTS]]
        if unknown:
            log(f"알 수 없는 계정: {', '.join(unknown)} (가능: {', '.join(a['account'] for a in ACCOUNTS)})", "WARN")
        if not targets:
            return 2
    else:
        # 기본은 브랜드 커넥트 가입 계정만 조회한다 (gkwlgh20 은 미가입 → --account 로 명시해야 시도)
        default_names = cfg.get("brand_connect_accounts")
        if not (isinstance(default_names, list) and [str(x).strip() for x in default_names if str(x).strip()]):
            default_names = [a["account"] for a in ACCOUNTS if a.get("brand_connect", True)] or [DEFAULT_ACCOUNT]
        default_names = [str(x).strip() for x in default_names]
        targets = [a for a in ACCOUNTS if a["account"] in default_names]
        if not targets:
            targets = [a for a in ACCOUNTS if a.get("brand_connect", True)] or list(ACCOUNTS[:1])

    if use_git:
        git_pull_safe()

    wait_cdp_s = max(0.0, float(args.wait_cdp or 0.0))
    if wait_cdp_s > 0:
        for acct in targets:
            url = account_cdp_url(acct["account"], cfg)
            log(f"[{acct['account']}] 크롬 CDP 응답 대기 중… (최대 {int(wait_cdp_s)}초, {url})")
            if wait_cdp_ready(url, wait_cdp_s):
                log(f"[{acct['account']}] 크롬 CDP 응답 확인 ({url})")
            else:
                log(
                    f"[{acct['account']}] 크롬 CDP 가 {int(wait_cdp_s)}초 안에 열리지 않았습니다 ({url}). "
                    f"start_all.bat(또는 start_chrome_{acct['account']}.bat)으로 크롬 창을 연 뒤 다시 실행해 주세요.",
                    "WARN",
                )

    # 러너가 원고를 쓰는 중이면 끝날 때까지 기다렸다가 조회한다 (같은 크롬·같은 스택을 함께 씀)
    lock_held = False
    if not args.no_lock:
        ok_lock, why = acquire_runner_write_lock(args.lock_wait)
        if not ok_lock:
            log(f"브랜드 커넥트 동기화를 건너뜁니다 — {why}", "WARN")
            print("  (블로그 러너는 그대로 계속 동작합니다. 잠시 후 다시 실행해 주세요.)", flush=True)
            return EXIT_BUSY
        lock_held = True

    try:
        results = []
        for acct in targets:
            results.append(collect_account(acct, cfg))
    finally:
        if lock_held:
            release_runner_write_lock()

    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    previous = None
    if wanted and out_path.exists():
        try:
            previous = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:
            previous = None

    report = build_report(results, previous if wanted else None)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out_path)
    log(f"보고서 저장: {out_path}")

    print("")
    print("=" * 60)
    print(" 브랜드 커넥트 조회 요약")
    print("=" * 60)
    for r in report["accounts"]:
        if r.get("status") == "ok":
            at = (r.get("sales") or {}).get("all_time") or {}
            rc = (r.get("sales") or {}).get("recent_30d") or {}
            print(
                f" [{r['account']}] space {r.get('space_id')} · 최신 {((r.get('sales') or {}).get('latest_update') or '-')}"
            )
            print(
                f"    전체 누적: 클릭 {at.get('clicks')} · 주문 {at.get('orders')} · 판매 {at.get('sold_count')}개 · "
                f"판매금액 {at.get('sales_amount')}원 · 예상 수익 {at.get('expected_revenue')}원"
            )
            print(
                f"    최근 30일: 클릭 {rc.get('clicks')} · 주문 {rc.get('orders')} · "
                f"예상 수익 {rc.get('expected_revenue')}원"
            )
            print(f"    추천 상품 {len((r.get('products') or {}).get('it_items') or [])}개")
        else:
            print(f" [{r['account']}] {r.get('status')} — {r.get('message')}")
    print("=" * 60)

    if use_git:
        try:
            rel = out_path.relative_to(ROOT).as_posix()
        except ValueError:
            rel = str(out_path)
        git_commit_push(rel)

    return EXIT_OK if any(r.get("status") == "ok" for r in results) else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
