#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""브랜드 커넥트 파서 점검 (브라우저 없이 실행): python test_brand_connect.py

실제 페이지에서 뜬 텍스트·표 모양(2026-12-02 판매 실적 화면, 발급 링크 관리 화면)을
기준으로 만든 표본으로 파서를 확인한다.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import brand_connect as bc  # noqa: E402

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


print("판매 실적 요약 파싱 (전체 누적 화면)")
sample_all = """
판매 실적
조회 기간 설정 최근 업데이트 : 2026. 12. 01
최근 30일 전체 누적 직접 선택 기간 2025-01-01 2026-12-01 조회하기 초기화
실적 요약
유입 실적 클릭 수 52회 상품주문 건수 0건 전환율 0 %
판매 실적 판매 개수 0개 판매 금액 0원 예상 수익 0원
기간별 실적 현황 일간 주간 월간 클릭수 예상수익
"""
s = bc.parse_sales_summary(sample_all)
check("클릭 수 52", s["clicks"] == 52, s)
check("상품주문 건수 0", s["orders"] == 0, s)
check("전환율 0.0", s["conversion_rate"] == 0.0, s)
check("판매 개수 0", s["sold_count"] == 0, s)
check("판매 금액 0", s["sales_amount"] == 0, s)
check("예상 수익 0", s["expected_revenue"] == 0, s)
check("최근 업데이트 2026.12.01", bc.parse_latest_update(sample_all) == "2026.12.01")

print("판매 실적 요약 파싱 (직접 선택 12/01 — 전환율 '- %')")
sample_dec1 = """
최근 업데이트 : 2026. 12. 01
직접 선택 기간 2026-12-01 2026-12-01 조회하기 초기화
실적 요약 유입 실적 클릭 수 0회 상품주문 건수 0건 전환율 - %
판매 실적 판매 개수 0개 판매 금액 0원 예상 수익 0원
"""
s2 = bc.parse_sales_summary(sample_dec1)
check("클릭 수 0", s2["clicks"] == 0, s2)
check("전환율 없음('- %') → None", s2["conversion_rate"] is None, s2)

print("판매 실적 요약 파싱 (숫자 있음: 판매 1건)")
sample_sold = """
실적 요약 유입 실적 클릭 수 1,234회 상품주문 건수 12건 전환율 0.97 %
판매 실적 판매 개수 15개 판매 금액 1,234,500원 예상 수익 98,760원
"""
s3 = bc.parse_sales_summary(sample_sold)
check("천 단위 콤마 클릭 1234", s3["clicks"] == 1234, s3)
check("주문 12건", s3["orders"] == 12, s3)
check("전환율 0.97", s3["conversion_rate"] == 0.97, s3)
check("판매 개수 15", s3["sold_count"] == 15, s3)
check("판매 금액 1234500", s3["sales_amount"] == 1234500, s3)
check("예상 수익 98760", s3["expected_revenue"] == 98760, s3)

print("상품 표 파싱 (머리글 있는 표 — 발급 링크 관리 화면 그대로)")
tables = [
    {
        "headers": ["상품명", "스토어", "할인가 판매가", "수수료", "예상 수익", "진행 상태", "링크 발급일", "URL"],
        "rows": [
            {
                "cells": ["비트 캡슐세제 울트라콤팩트 실내건조 40입 2개+5개 더", "라이온코리아 브랜드스...", "19,900원 39,900원", "8%", "1,592원", "ON", "2026.11.23", "복사"],
                "links": ["https://brandconnect.naver.com/1018265485397984/affiliate/products/881650733796001"],
            },
            {
                "cells": ["[60입Pick 요절 격려] 율무 나이아신아마이드 순율 크림 쫄쫄 약국 5...", "잇퓨 itfu", "54,000원 105,000원", "48% 추가 3%", "25,920원", "ON", "2026.11.19", "복사"],
                "links": ["https://brandconnect.naver.com/1018265485397984/affiliate/products/870589312072935"],
            },
        ],
    }
]
items = bc.parse_product_items(tables)
check("상품 2개", len(items) == 2, items)
check("첫 상품명", items[0]["name"].startswith("비트 캡슐세제"), items[0])
check("첫 상품 스토어", items[0]["store"].startswith("라이온코리아"), items[0])
check("할인가 19900", items[0]["price"] == 19900, items[0])
check("판매가(원가) 39900", items[0]["original_price"] == 39900, items[0])
check("수수료율 8.0", items[0]["commission_rate"] == 8.0, items[0])
check("예상 수익 1592", items[0]["expected_revenue"] == 1592, items[0])
check("진행 상태 ON", items[0]["status"] == "ON", items[0])
check("링크 발급일", items[0]["issued_at"] == "2026.11.23", items[0])
check("상품 URL", items[0]["product_url"].endswith("/affiliate/products/881650733796001"), items[0])
check("추가 수수료 표기", items[1]["commission_extra"] == "추가 3%", items[1])
check("수수료율 48.0", items[1]["commission_rate"] == 48.0, items[1])

print("상품 표 파싱 (머리글 없는 표 — 위치 기반)")
tables_no_head = [
    {
        "headers": [],
        "rows": [
            {"cells": ["상품명", "스토어", "할인가 판매가", "수수료", "예상 수익", "진행 상태", "링크 발급일", "URL"], "links": []},
            {"cells": ["LG전자 디오스 오브제컬렉션 김치톡톡", "LG전자", "1,190,000원 2,200,000원", "10%", "119,000원", "ON", "-", "복사"], "links": ["https://brandconnect.naver.com/1018265485397984/affiliate/products/805828583875464"]},
        ],
    }
]
items2 = bc.parse_product_items(tables_no_head)
check("머리글 행은 상품으로 안 셈", len(items2) == 1, items2)
check("위치 기반 이름", items2[0]["name"].startswith("LG전자 디오스"), items2[0])
check("위치 기반 예상 수익 119000", items2[0]["expected_revenue"] == 119000, items2[0])

print("상품 표 파싱: 상품 표가 아닌 표는 건너뜀")
other = [{"headers": ["구분", "개수"], "rows": [{"cells": ["전체", "30"], "links": []}]}]
check("다른 표 → 빈 목록", bc.parse_product_items(other) == [])

print("판매 상품 표 파싱")
sales_tables = [
    {
        "headers": ["상품명", "판매 수량", "판매 금액", "예상 수익"],
        "rows": [
            {"cells": ["다우니 섬유유연제 5개", "5", "19,870원", "597원"], "links": []},
        ],
    }
]
sp = bc.parse_sales_products(sales_tables)
check("판매 상품 1개", len(sp) == 1, sp)
check("판매 상품명", sp[0]["name"] == "다우니 섬유유연제 5개", sp[0])
check("수량 5", sp[0]["quantity"] == 5, sp[0])
check("판매 금액 19870", sp[0]["sales_amount"] == 19870, sp[0])
check("예상 수익 597", sp[0]["expected_revenue"] == 597, sp[0])

print("IT·가전 태깅과 추천 정렬")
check("노트북 → IT", bc.is_it_product("삼성 갤럭시북5 노트북 15.6"))
check("가습기 → IT·가전", bc.is_it_product("듀플렉스 무드등 초음파 가습기 3.5L"))
check("양말 → 아님", not bc.is_it_product("삭피엔스 남자 무지 발냄새 소취 양말"))
rec_input = [
    {"name": "비트 캡슐세제", "expected_revenue": 1592, "commission_rate": 8.0},
    {"name": "삼성 갤럭시북5 노트북", "expected_revenue": 119000, "commission_rate": 10.0},
    {"name": "듀플렉스 가습기", "expected_revenue": 3808, "commission_rate": 16.0},
]
rec = bc.build_recommendations(rec_input)
check("예상 수익 내림차순 정렬", [x["expected_revenue"] for x in rec["items"]] == [119000, 3808, 1592], rec["items"])
check("IT·가전만 it_items 로", len(rec["it_items"]) == 2 and rec["it_items"][0]["name"].startswith("삼성"), rec["it_items"])
rec_none = bc.build_recommendations([{"name": "수건", "expected_revenue": 100, "commission_rate": 5.0}])
check("IT 상품이 없으면 상위 상품으로 대체", len(rec_none["it_items"]) == 1, rec_none)
rec_cat = bc.build_recommendations([{"name": "수건", "expected_revenue": 100, "commission_rate": 5.0}], "디지털/가전")
check("카테고리 클릭 성공 시 전체를 it_items 로", len(rec_cat["it_items"]) == 1, rec_cat)

print("상품 찾기 카드(ProductItem) 파싱")
card = {
    "name": "삼성전자 갤럭시북5 Pro 노트북 NT940XHA-K51A",
    "store": "삼성전자",
    "commission_text": "수수료 8%",
    "commission_extra": "추가 3%",
    "price_text": "판매가 2,190,000원 20% 할인가 1,752,000원",
    "original_text": "판매가 2,190,000원",
    "sale_text": "20% 할인가 1,752,000원",
    "review_text": "4.8 리뷰 1,234",
    "href": "https://brandconnect.naver.com/1018265485397984/affiliate/products/805828583875464",
}
pc = bc.parse_product_card(card)
check("카드 상품명", pc["name"].startswith("삼성전자 갤럭시북5"), pc)
check("카드 스토어", pc["store"] == "삼성전자", pc)
check("카드 할인가 1752000", pc["price"] == 1752000, pc)
check("카드 판매가 2190000", pc["original_price"] == 2190000, pc)
check("카드 할인율 20", pc["discount_rate"] == 20.0, pc)
check("카드 수수료 8.0", pc["commission_rate"] == 8.0, pc)
check("카드 추가 수수료", pc["commission_extra"] == "추가 3%", pc)
check("카드 예상 수익 = 할인가×수수료 (140160)", pc["expected_revenue"] == 140160, pc)
check("카드 예상 수익은 추정 표시", pc["expected_revenue_estimated"] is True, pc)
check("카드 평점 4.8", pc["rating"] == 4.8, pc)
check("카드 리뷰 1,234", pc["review_count"] == 1234, pc)
check("카드 상품 URL", pc["product_url"].endswith("/affiliate/products/805828583875464"), pc)

card_nodisc = {
    "name": "듀플렉스 가습기 3.5L",
    "store": "듀플렉스",
    "commission_text": "수수료 16%",
    "commission_extra": "",
    "price_text": "23,800원",
    "original_text": "",
    "sale_text": "",
    "review_text": "4.81 리뷰 22,204",
    "href": "https://brandconnect.naver.com/1018265485397984/affiliate/products/123",
}
pc2 = bc.parse_product_card(card_nodisc)
check("할인 없는 카드 가격 23800", pc2["price"] == 23800 and pc2["original_price"] is None, pc2)
check("할인 없는 카드 예상 수익 3808", pc2["expected_revenue"] == 3808, pc2)
check("할인 없는 카드 평점 4.81", pc2["rating"] == 4.81, pc2)

print("카드 텍스트 폴백 파서")
fb = bc._parse_card_text("수수료 16% 추가 3% 판매가 36,900원 35% 할인가 23,800원 듀플렉스 가습기 4.81 리뷰 22,204")
fbp = bc.parse_product_card(fb)
check("폴백 수수료 16", fbp["commission_rate"] == 16.0, fbp)
check("폴백 할인가 23800", fbp["price"] == 23800, fbp)
check("폴백 판매가 36900", fbp["original_price"] == 36900, fbp)

print("중복 상품 제거")
dd = bc.dedupe_products([
    {"name": "A", "product_url": "u1", "expected_revenue": 10},
    {"name": "A2", "product_url": "u1", "expected_revenue": 20},
    {"name": "B", "product_url": "u2", "expected_revenue": 30},
])
check("같은 URL 은 하나만", len(dd) == 2 and dd[0]["name"] == "A", dd)

print("보고서 합치기 (한 계정만 다시 돌렸을 때)")
prev = {"accounts": [{"account": "moonikotin", "status": "ok", "space_id": "1018265485397984"},
                      {"account": "gkwlgh20", "status": "ok", "space_id": "9999999999999999"}]}
new = [{"account": "gkwlgh20", "status": "ok", "space_id": "1111111111111111"}]
rep = bc.build_report(new, prev)
check("계정 2개 유지", len(rep["accounts"]) == 2, rep)
check("moonikotin 유지", rep["accounts"][0]["space_id"] == "1018265485397984")
check("gkwlgh20 새 결과", rep["accounts"][1]["space_id"] == "1111111111111111")
check("schema·시각 포함", rep["schema"] == 1 and bool(rep["generated_at"]))

print(f"\n통과 {ok} / 실패 {fail}")
sys.exit(1 if fail else 0)
