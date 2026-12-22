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

print("제휴 링크 발급: 상품 번호·매칭")
check("상품 URL 에서 상품번호", bc.product_ids_from_url("https://brand.naver.com/roborock/products/13069025259") == ["13069025259"])
check("브랜드커넥트 URL 상품번호", bc.product_ids_from_url("https://brandconnect.naver.com/1018265485397984/affiliate/products/881650733796001") == ["881650733796001"])
check("문자열 spec → query", bc.normalize_affiliate_spec("로보락")["query"] == "로보락")
spec_r = bc.normalize_affiliate_spec({
    "query": "로보락 S10 MaxV Ultra",
    "product_url": "https://brand.naver.com/roborock/products/13069025259",
    "product_name": "로보락 S10 MaxV Ultra",
})
check("spec: placeholder 기본값", spec_r["placeholder"] == bc.AFFILIATE_PLACEHOLDER)
check("spec: product_ids", spec_r["product_ids"] == ["13069025259"], spec_r)
check("spec: tokens", "로보락" in spec_r["tokens"] and "Ultra" in spec_r["tokens"], spec_r)
check("빈 spec → 빈 dict", bc.normalize_affiliate_spec({}) == {})

card_ultra = {"name": "로보락 S10 MaxV Ultra 로봇청소기 화이트", "href": "https://brandconnect.naver.com/1018265485397984/affiliate/products/111"}
card_maxv = {"name": "로보락 S10 MaxV 로봇청소기", "href": "https://brandconnect.naver.com/1018265485397984/affiliate/products/222"}
card_other = {"name": "삼성 갤럭시북5 노트북", "href": "https://brandconnect.naver.com/1018265485397984/affiliate/products/333"}
check("Ultra 카드 점수 높음", bc.match_score({"name": card_ultra["name"], "product_url": card_ultra["href"]}, spec_r) >= bc.CARD_MATCH_THRESHOLD)
check("MaxV(Ultra 없음) 카드 → 다른 상품(0)", bc.match_score({"name": card_maxv["name"], "product_url": card_maxv["href"]}, spec_r) == 0)
check("전혀 다른 카드 → 0", bc.match_score({"name": card_other["name"], "product_url": card_other["href"]}, spec_r) == 0)
picked = bc.pick_search_card([card_other, card_maxv, card_ultra], spec_r)
check("검색 카드 중 Ultra 선택", picked is card_ultra, picked)

spec_d = bc.normalize_affiliate_spec({
    "query": "다이슨 빅 콰이엇 공기청정기",
    "product_name": "다이슨 빅+콰이엇",
    "product_url": "https://brand.naver.com/dyson/products/8643456432",
})
card_d = {"name": "다이슨 빅+콰이엇 포름알데히드 공기청정기 블루/골드", "href": "https://brandconnect.naver.com/1018265485397984/affiliate/products/444"}
check("다이슨 카드 매칭", bc.pick_search_card([card_d], spec_d) is card_d, spec_d)
issued_rows = [
    {"name": "다이슨 빅+콰이엇 포름알데히드 공기청정기 블루/골드", "affiliate_url": "https://naver.me/AbCd1234", "product_url": "https://brandconnect.naver.com/1/affiliate/products/444"},
    {"name": "비트 캡슐세제", "affiliate_url": "https://naver.me/zzzz", "product_url": "https://brandconnect.naver.com/1/affiliate/products/555"},
]
hit = bc.match_existing_link(issued_rows, spec_d)
check("기존 발급 링크 매칭", hit is issued_rows[0], hit)
check("다른 상품만 있으면 None", bc.match_existing_link([issued_rows[1]], spec_d) is None)

print("소모품·액세서리 오매칭 방지 (가격 하한·키워드·상품번호)")
spec_min = bc.normalize_affiliate_spec({
    "query": "로보락 S10 MaxV Ultra",
    "product_name": "로보락 S10 MaxV Ultra",
    "product_url": "https://brand.naver.com/roborock/products/13069025259",
    "min_price": 1000000,
})
check("spec: min_price 읽음", spec_min["min_price"] == 1000000, spec_min)
expected_spec = bc.normalize_affiliate_spec({
    "query": "세탁기",
    "product_name": "삼성 WD90F25CHY 비스포크 AI콤보 세탁기건조기 일체형 25kg+18kg 1등급",
    "expected_price": "1,700,000",
})
check("spec: expected_price 별칭", expected_spec["min_price"] == 1700000, expected_spec)
check("spec: min_price 없으면 None", spec_d.get("min_price") is None, spec_d)

card_main = {
    "name": "로보락 S10 MaxV Ultra 로봇청소기 화이트",
    "href": "https://brandconnect.naver.com/1018265485397984/affiliate/products/111",
    "sale_text": "할인가 1,560,000원",
    "price_text": "1,890,000원 17% 할인가 1,560,000원",
}
card_pad = {
    "name": "로보락 S10 MaxV Ultra 호환 물걸레 패드 4개",
    "href": "https://brandconnect.naver.com/1018265485397984/affiliate/products/999",
    "sale_text": "할인가 9,900원",
    "price_text": "12,000원 18% 할인가 9,900원",
}
card_cheap_same_name = {
    "name": "로보락 S10 MaxV Ultra",
    "href": "https://brandconnect.naver.com/1018265485397984/affiliate/products/998",
    "sale_text": "할인가 19,900원",
    "price_text": "19,900원",
}
check("본체 카드 매칭", bc.pick_search_card([card_pad, card_main], spec_min) is card_main)
check("소모품 키워드 카드 → 0점", bc.match_score({"name": card_pad["name"], "product_url": card_pad["href"], "price": 9900}, spec_min) == 0)
check("이름 같아도 가격 하한 미만이면 0점", bc.match_score({"name": card_cheap_same_name["name"], "product_url": card_cheap_same_name["href"], "price": 19900}, spec_min) == 0)
check("가격 미상 카드라도 소모품 키워드면 0점", bc.match_score({"name": card_pad["name"], "product_url": card_pad["href"]}, spec_min) == 0)
check("검색 카드(원본 dict) 가격으로 소모품 탈락", bc.pick_search_card([card_cheap_same_name, card_main], spec_min) is card_main)
check("액세서리 카드만 있으면 None", bc.pick_search_card([card_pad], spec_min) is None)

card_id_hit = {
    "name": "로보락 S10 MaxV Ultra 로봇청소기",
    "href": "https://brandconnect.naver.com/1/affiliate/products/13069025259",
}
check("상품번호가 카드 링크에 있으면 1000점", bc.match_score({"name": card_id_hit["name"], "product_url": card_id_hit["href"]}, spec_min) == bc.EXACT_ID_SCORE == 1000)

spec_filter = bc.normalize_affiliate_spec({
    "query": "다이슨 필터",
    "product_name": "다이슨 공기청정기 필터",
    "product_url": "https://brand.naver.com/dyson/products/12345678",
})
check("상품명에 있는 키워드는 액세서리로 보지 않음", bc.hard_reject_reason({"name": "다이슨 공기청정기 필터 정품", "price": 99000}, spec_filter) == "")
check("상품명에 없는 키워드는 액세서리로 봄", bc.hard_reject_reason({"name": "다이슨 공기청정기 호환 필터", "price": 99000}, spec_min) != "")

issued_cheap = {
    "name": "로보락 S10 MaxV Ultra 호환 물걸레 패드",
    "price": 9900,
    "affiliate_url": "https://naver.me/cheappad",
    "product_url": "https://brandconnect.naver.com/1/affiliate/products/777",
}
check("발급 기록의 소모품 링크는 재사용하지 않음", bc.match_existing_link([issued_cheap], spec_min) is None)

try:
    import runner as _runner_aff
    _jspec = _runner_aff.affiliate_spec({"affiliate_product": {
        "query": "노트북", "product_name": "삼성 갤럭시북 15세대 Ultra5", "product_url": "https://brandconnect.naver.com/1/affiliate/products/912709691773888", "min_price": 1200000,
    }})
    check("runner.affiliate_spec: min_price 전달", _jspec.get("min_price") == 1200000, _jspec)
except Exception as _exc:  # noqa: BLE001
    check("runner.affiliate_spec: min_price 전달", False, _exc)
check("naver.me 추출", bc.extract_naver_me("복사 https://naver.me/XyZ_123-abc 끝") == "https://naver.me/XyZ_123-abc")
_qspec = bc.normalize_affiliate_spec({"query": "스탠바이미 2", "product_name": "LG 스탠바이미 2", "product_url": "https://smartstore.naver.com/lgbestjisung/products/11252971778"})
check("상품 찾기 검색어에 URL 은 넣지 않음", bc.search_queries(_qspec) == ["스탠바이미 2", "LG 스탠바이미 2"], bc.search_queries(_qspec))

print("스페이스 번호 추출 (주소·스크립트·본문)")
check("주소에서 스페이스", bc.space_id_from_url("https://brandconnect.naver.com/1018265485397984/affiliate/sales-dashboard") == "1018265485397984")
check("쿼리에서 스페이스", bc.space_id_from_url("https://brandconnect.naver.com/?spaceId=1022952153797856") == "1022952153797856")
check("스크립트 spaceId 추출", bc.space_ids_from_text('{"spaceId":"1018265485397984","name":"x"}') == ["1018265485397984"])
check("본문 표기 추출", bc.space_ids_from_text("스페이스 번호 : 1018265485397984") == ["1018265485397984"])
check("숫자 아닌 건 무시", bc.space_ids_from_text('"spaceId":"abc"') == [])

print("제휴 계정 폴백 (gkwlgh20 → moonikotin)")
check("moonikotin 은 그대로", bc.resolve_affiliate_account("moonikotin") == "moonikotin")
check("gkwlgh20 은 moonikotin 으로", bc.resolve_affiliate_account("gkwlgh20") == "moonikotin")
check("빈 계정도 moonikotin", bc.resolve_affiliate_account("") == "moonikotin")
check("기본 조회 계정은 moonikotin", bc.DEFAULT_ACCOUNT == "moonikotin" and "moonikotin" in bc.BRAND_CONNECT_ACCOUNTS and "gkwlgh20" not in bc.BRAND_CONNECT_ACCOUNTS)
check("moonikotin space_id", any(a["account"] == "moonikotin" and a["space_id"] == "1018265485397984" for a in bc.ACCOUNTS))

print("스페이스 감지 (_detect_space 보강)")


class _FakePage:
    def __init__(self, url="", links=None, hints=None, title=""):
        self.url = url
        self._links = links or []
        self._hints = hints or {}
        self._title = title
        self.context = None

    def evaluate(self, js, *args):
        if js == bc._JS_SPACE_LINKS:
            return self._links
        if js == bc._JS_SPACE_HINTS:
            return self._hints
        if js == bc._JS_PAGE_LINKS:
            return [{"text": "쇼핑 커넥트", "href": "https://brandconnect.naver.com/1018265485397984/affiliate"}]
        if isinstance(js, str) and "document.body" in js:
            return ""
        return None

    def title(self):
        return self._title


check("URL 에 있으면 바로", bc._detect_space(_FakePage("https://brandconnect.naver.com/1018265485397984/affiliate/sales-dashboard")) == "1018265485397984")
check("스크립트 안 spaceId 에서", bc._detect_space(_FakePage(
    "https://brandconnect.naver.com/",
    hints={"url": "https://brandconnect.naver.com/", "linked": [], "scripts": ["1018265485397984"], "body": ""},
)) == "1018265485397984")
check("본문 표기에서", bc._detect_space(_FakePage(
    "https://brandconnect.naver.com/",
    hints={"url": "", "linked": [], "scripts": [], "body": "내 스페이스 번호: 1022952153797856"},
)) == "1022952153797856")
check("hint 마지막 폴백", bc._detect_space(_FakePage("https://brandconnect.naver.com/"), "1018265485397984") == "1018265485397984")
_fp = _FakePage("https://brandconnect.naver.com/", title="브랜드 커넥트")
_diag = bc._space_diagnostics(_fp)
check("진단 정보에 URL·제목·주요 링크", _diag["url"].endswith("brandconnect.naver.com/") and _diag["title"] == "브랜드 커넥트" and len(_diag["links"]) >= 1, _diag)
_logged = bc._log_space_not_found("gkwlgh20", _fp)
check("_log_space_not_found 예외 없이 진단 반환", isinstance(_logged, dict) and "links" in _logged)

print("git_commit_push 의 git lock 컨텍스트 (with lock TypeError 회귀)")
import tempfile  # noqa: E402
import importlib  # noqa: E402

runner_mod = importlib.import_module("runner")
calls = []


def _fake_git_ok(args, timeout=120):
    calls.append(list(args))
    if args and args[0] == "commit":
        return 0, "[main abc123] chore"
    return 0, ""


orig_git = bc._git
orig_lock = runner_mod.GIT_LOCK
with tempfile.TemporaryDirectory() as td:
    runner_mod.GIT_LOCK = Path(td) / ".runner_git.lock"
    bc._git = _fake_git_ok
    try:
        ok_push = bc.git_commit_push("reports/brand_connect.json")
        exc_text = ""
    except Exception as exc:  # noqa: BLE001
        ok_push = None
        exc_text = f"{type(exc).__name__}: {exc}"
    check("git_commit_push 예외 없이 성공", ok_push is True, exc_text or calls)
    check("add·commit·push 호출", [c[0] for c in calls] == ["add", "commit", "push"], calls)
    check("lock 파일 정리", not runner_mod.GIT_LOCK.exists())

    calls.clear()

    def _fake_git_fail(args, timeout=120):
        calls.append(list(args))
        if args and args[0] == "commit":
            return 0, "[main abc] chore"
        if args and args[0] == "push":
            return 1, "fatal: 403"
        return 0, ""

    bc._git = _fake_git_fail
    ok_fail = bc.git_commit_push("reports/brand_connect.json")
    check("push 실패 시 False 반환", ok_fail is False, calls)
    check("실패해도 lock 파일 정리", not runner_mod.GIT_LOCK.exists())
    bc._git = orig_git
    runner_mod.GIT_LOCK = orig_lock

print("기본 조회 대상 (moonikotin 중심, gkwlgh20 은 --account 명시 시만)")
_seen = []
_orig_collect = bc.collect_account
_orig_pull = bc.git_pull_safe
_orig_commit = bc.git_commit_push


def _fake_collect(acct, cfg):
    _seen.append(acct["account"])
    return {"account": acct["account"], "status": "ok", "space_id": "1018265485397984", "sales": {}, "products": {}}


bc.collect_account = _fake_collect
bc.git_pull_safe = lambda: None
bc.git_commit_push = lambda rel: True
try:
    with tempfile.TemporaryDirectory() as td:
        rc = bc.main(["--no-git", "--no-lock", "--out", str(Path(td) / "rep.json")])
    check("기본 main 은 moonikotin 만 조회", _seen == ["moonikotin"], _seen)
    _seen.clear()
    with tempfile.TemporaryDirectory() as td:
        rc2 = bc.main(["--no-git", "--no-lock", "--account", "gkwlgh20", "--out", str(Path(td) / "rep.json")])
    check("--account gkwlgh20 명시 시 조회 시도", _seen == ["gkwlgh20"], _seen)
finally:
    bc.collect_account = _orig_collect
    bc.git_pull_safe = _orig_pull
    bc.git_commit_push = _orig_commit

print("러너 쓰기 잠금 존중 (브랜드 커넥트 ↔ runner.py 같은 크롬)")
import os  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from http.server import BaseHTTPRequestHandler, HTTPServer  # noqa: E402

_orig_wlock = runner_mod.WRITE_LOCK
_orig_wlock_held = getattr(runner_mod, "_write_lock_held", False)
with tempfile.TemporaryDirectory() as td:
    runner_mod.WRITE_LOCK = Path(td) / ".runner_write.lock"
    try:
        ok_acq, why_acq = bc.acquire_runner_write_lock(0)
        check("쓰기 잠금이 비어 있으면 바로 잡음", ok_acq is True, why_acq)
        check("쓰기 잠금 파일 생성", runner_mod.WRITE_LOCK.exists())
        bc.release_runner_write_lock()
        check("놓으면 잠금 파일 정리", not runner_mod.WRITE_LOCK.exists())

        holder_made = runner_mod._write_lock_file(runner_mod.WRITE_LOCK, note="write")
        check("가짜 점유자 잠금 생성", holder_made is True)
        ok_busy, why_busy = bc.acquire_runner_write_lock(0)
        check("점유 중이면 (False, 이유)", ok_busy is False and "다른 러너" in why_busy, (ok_busy, why_busy))

        _seen_lock = []
        _orig_collect2 = bc.collect_account
        bc.collect_account = lambda acct, cfg: (_seen_lock.append(acct["account"]) or {"account": acct["account"], "status": "ok"})
        try:
            with tempfile.TemporaryDirectory() as out_td:
                out_json = Path(out_td) / "rep.json"
                rc_busy = bc.main(["--no-git", "--lock-wait", "0", "--out", str(out_json)])
                check("잠금 점유 시 main 종료 코드 3", rc_busy == bc.EXIT_BUSY, rc_busy)
                check("잠금 점유 시 조회 안 함", _seen_lock == [], _seen_lock)
                check("잠금 점유 시 기존 보고서 안 건드림", not out_json.exists())
        finally:
            bc.collect_account = _orig_collect2
        try:
            runner_mod.WRITE_LOCK.unlink()
        except OSError:
            pass

        _rel = []
        _orig_acq = bc.acquire_runner_write_lock
        _orig_rel = bc.release_runner_write_lock
        bc.acquire_runner_write_lock = lambda wait_s=0: (True, "")
        bc.release_runner_write_lock = lambda: _rel.append(1)
        bc.collect_account = lambda acct, cfg: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            with tempfile.TemporaryDirectory() as out_td:
                raised = False
                try:
                    bc.main(["--no-git", "--out", str(Path(out_td) / "rep.json")])
                except RuntimeError:
                    raised = True
                check("조회 예외는 그대로 전파", raised is True)
                check("조회 예외에도 쓰기 잠금 해제", _rel == [1], _rel)
        finally:
            bc.acquire_runner_write_lock = _orig_acq
            bc.release_runner_write_lock = _orig_rel
            bc.collect_account = _orig_collect
    finally:
        try:
            runner_mod.WRITE_LOCK.unlink()
        except OSError:
            pass
        runner_mod.WRITE_LOCK = _orig_wlock
        runner_mod._write_lock_held = _orig_wlock_held

print("CDP 대기 (--wait-cdp)")


class _CdpHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/json/version":
            body = b'{"Browser":"Chrome"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


srv = HTTPServer(("127.0.0.1", 0), _CdpHandler)
_srv_port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
try:
    check("CDP 응답 있으면 True", bc.wait_cdp_ready(f"http://127.0.0.1:{_srv_port}", 1.0) is True)
finally:
    srv.shutdown()
    srv.server_close()
_sock = socket.socket()
_sock.bind(("127.0.0.1", 0))
_closed_port = _sock.getsockname()[1]
_sock.close()
_t0 = time.time()
check("CDP 없으면 timeout=0 에서 즉시 False", bc.wait_cdp_ready(f"http://127.0.0.1:{_closed_port}", 0) is False)
check("CDP timeout=0 은 오래 기다리지 않음", time.time() - _t0 < 3.0)
check("account_cdp_url 은 계정 포트 매핑", bc.account_cdp_url("moonikotin", {"account_ports": {"moonikotin": 9333}}).endswith(":9333"))

print("git push 거부 시 pull --rebase 후 한 번 재시도")
_calls_r = []


def _fake_push_rejected_then_ok(args, timeout=120):
    _calls_r.append(list(args))
    if args and args[0] == "commit":
        return 0, "[main abc] chore"
    if args and args[0] == "push":
        if sum(1 for c in _calls_r if c[0] == "push") == 1:
            return 1, "! [rejected] main -> main (fetch first)"
        return 0, ""
    return 0, ""


_orig_git2 = bc._git
_orig_lock2 = runner_mod.GIT_LOCK
with tempfile.TemporaryDirectory() as td:
    runner_mod.GIT_LOCK = Path(td) / ".runner_git.lock"
    bc._git = _fake_push_rejected_then_ok
    try:
        ok_retry = bc.git_commit_push("reports/brand_connect.json")
    finally:
        bc._git = _orig_git2
        runner_mod.GIT_LOCK = _orig_lock2
    check("거부 후 재시도 성공", ok_retry is True, _calls_r)
    check(
        "거부 시 pull --rebase --autostash 후 push 재시도",
        [c[0] for c in _calls_r] == ["add", "commit", "push", "pull", "push"] and "--rebase" in _calls_r[3],
        _calls_r,
    )
    check("재시도 후 lock 정리", not runner_mod.GIT_LOCK.exists())

print("cp949 UnicodeDecodeError 재발 방지 (subprocess UTF-8)")
import ast  # noqa: E402
import subprocess as _subprocess  # noqa: E402

_orig_sp_run = _subprocess.run
_cap_git_kw = []


def _capture_run(cmd, **kw):
    _cap_git_kw.append(kw)
    return _subprocess.CompletedProcess(cmd, 0, stdout="브랜드 커넥트 ok", stderr="")


_subprocess.run = _capture_run
try:
    _bc_code, _bc_text = bc._git(["status"])
finally:
    _subprocess.run = _orig_sp_run
check(
    "brand_connect._git 이 encoding=utf-8 · errors=replace 로 git 출력을 읽음",
    bool(_cap_git_kw) and _cap_git_kw[-1].get("encoding") == "utf-8" and _cap_git_kw[-1].get("errors") == "replace",
    _cap_git_kw,
)
check("brand_connect._git 결과에 한글 출력 보존", _bc_code == 0 and "브랜드 커넥트" in _bc_text, (_bc_code, _bc_text))

_cap_git_kw.clear()
_subprocess.run = _capture_run
try:
    _r_code, _r_text = runner_mod.run_git(["status"])
finally:
    _subprocess.run = _orig_sp_run
check(
    "runner.run_git 도 encoding=utf-8 · errors=replace",
    bool(_cap_git_kw) and _cap_git_kw[-1].get("encoding") == "utf-8" and _cap_git_kw[-1].get("errors") == "replace",
    _cap_git_kw,
)

_proc_ko = _subprocess.run(
    [sys.executable, "-c", "import sys; sys.stdout.buffer.write('브랜드 커넥트 cp949 테스트'.encode('utf-8'))"],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
)
check(
    "UTF-8 한글(0xeb…) 출력을 encoding='utf-8' 로 읽어도 오류 없음",
    _proc_ko.returncode == 0 and "브랜드 커넥트" in _proc_ko.stdout,
    (_proc_ko.returncode, _proc_ko.stdout[-100:], _proc_ko.stderr[-200:]),
)
_proc_bad = _subprocess.run(
    [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'good\\xff\\xfe bad')"],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
)
check(
    "잘못된 바이트도 errors='replace' 로 예외 없이 읽음",
    _proc_bad.returncode == 0 and "good" in _proc_bad.stdout and "bad" in _proc_bad.stdout,
    (_proc_bad.returncode, _proc_bad.stdout[-100:]),
)

_bad_subp = []
for _py in sorted(Path(bc.ROOT).glob("*.py")):
    try:
        _tree = ast.parse(_py.read_text(encoding="utf-8"), filename=str(_py))
    except Exception as _exc:  # noqa: BLE001
        _bad_subp.append(f"{_py.name}: parse error {_exc}")
        continue
    for _node in ast.walk(_tree):
        if not isinstance(_node, ast.Call):
            continue
        _fn = _node.func
        if not (
            isinstance(_fn, ast.Attribute)
            and _fn.attr in ("run", "Popen", "check_output", "check_call", "call")
            and isinstance(_fn.value, ast.Name)
            and _fn.value.id == "subprocess"
        ):
            continue
        _kw = {_k.arg: _k.value for _k in _node.keywords if _k.arg}
        _uses_text = any(
            _tk in _kw and isinstance(_kw[_tk], ast.Constant) and _kw[_tk].value is True
            for _tk in ("text", "universal_newlines")
        )
        if _uses_text and not ("encoding" in _kw and "errors" in _kw):
            _bad_subp.append(f"{_py.name}:{_node.lineno} text=True without encoding/errors")
check("저장소 모든 subprocess text=True 호출에 encoding·errors 지정", not _bad_subp, _bad_subp)

print("배치 파일 — UTF-8 환경변수 · CDP 대기 · 크롬 선행 실행")
_sync_bat = (bc.ROOT / "sync_brand_connect.bat").read_text(encoding="ascii")
_start_all_bat = (bc.ROOT / "start_all.bat").read_text(encoding="ascii")
check("sync_brand_connect.bat 에 PYTHONUTF8=1", 'set "PYTHONUTF8=1"' in _sync_bat)
check("sync_brand_connect.bat 에 PYTHONIOENCODING=utf-8", 'set "PYTHONIOENCODING=utf-8"' in _sync_bat)
check(
    "sync_brand_connect.bat 이 수동·자동 모두 --wait-cdp 60 을 붙임",
    'set "WAIT_CDP=60"' in _sync_bat and "--wait-cdp %WAIT_CDP%" in _sync_bat,
)
check(
    "sync_brand_connect.bat 수동 실행 시 크롬(9222)이 없으면 start_chrome_moonikotin.bat 실행",
    'call "%~dp0start_chrome_moonikotin.bat"' in _sync_bat,
)
check(
    "sync_brand_connect.bat --auto 는 pause 없이 종료",
    'if defined AUTO exit /b %RC%' in _sync_bat and "\npause\n" in _sync_bat.replace("\r\n", "\n"),
)
check("start_all.bat 에 PYTHONUTF8=1", 'set "PYTHONUTF8=1"' in _start_all_bat)
check(
    "start_all.bat 이 크롬(9222)을 먼저 띄운 뒤 sync --auto 실행",
    'start_chrome_moonikotin.bat' in _start_all_bat
    and 'sync_brand_connect.bat" --auto' in _start_all_bat
    and _start_all_bat.index('call "%~dp0start_chrome_moonikotin.bat"') < _start_all_bat.index('sync_brand_connect.bat" --auto'),
)
_bad_bats = []
for _bat in sorted(bc.ROOT.glob("*.bat")):
    _raw = _bat.read_bytes()
    if any(_b > 127 for _b in _raw) or _raw.replace(b"\r\n", b"").count(b"\n"):
        _bad_bats.append(_bat.name)
check("모든 .bat 이 순수 ASCII + CRLF", not _bad_bats, _bad_bats)

print("CDP 응답 판별 (probe_cdp) — 200 이어도 크롬 JSON 이어야 통과")


class _HtmlHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"<html>not chrome</html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


_srv_html = HTTPServer(("127.0.0.1", 0), _HtmlHandler)
_html_port = _srv_html.server_address[1]
threading.Thread(target=_srv_html.serve_forever, daemon=True).start()
try:
    _html_url = f"http://127.0.0.1:{_html_port}"
    check("HTML 200 응답은 probe_cdp 가 None", bc.probe_cdp(_html_url) is None)
    check("HTML 200 응답은 wait_cdp_ready 도 False", bc.wait_cdp_ready(_html_url, 0) is False)
finally:
    _srv_html.shutdown()
    _srv_html.server_close()

_t_wait = time.time()
_wait_res = bc.wait_cdp_ready(f"http://127.0.0.1:{_closed_port}", 0.5, interval=0.1)
check(
    "wait_cdp_ready 는 timeout 동안 기다렸다 False",
    _wait_res is False and (time.time() - _t_wait) >= 0.4,
    (round(time.time() - _t_wait, 2), _wait_res),
)

print("--wait-cdp 대기 로그 · 안내 메시지")
_orig_wait_cdp = bc.wait_cdp_ready
_orig_log_fn = bc.log
_orig_collect_main = bc.collect_account


def _run_main_wait(wait_ready, wait_s):
    _wlog = []
    _wcap = []

    def _w_log(msg, level="INFO"):
        _wlog.append((level, msg))

    def _w_wait(url, timeout_s=0.0, interval=1.0):
        _wcap.append((url, float(timeout_s)))
        return wait_ready

    bc.log = _w_log
    bc.wait_cdp_ready = _w_wait
    bc.collect_account = lambda acct, cfg: {"account": acct["account"], "status": "ok", "space_id": "1", "sales": {}, "products": {}}
    try:
        with tempfile.TemporaryDirectory() as _td:
            _rc = bc.main(["--no-git", "--no-lock", "--wait-cdp", str(wait_s), "--out", str(Path(_td) / "rep.json")])
    finally:
        bc.log = _orig_log_fn
        bc.wait_cdp_ready = _orig_wait_cdp
        bc.collect_account = _orig_collect_main
    return _rc, _wcap, _wlog


_rc_to, _cap_to, _log_to = _run_main_wait(False, 7)
check("--wait-cdp 7 이면 7초로 wait_cdp_ready 호출", _cap_to and _cap_to[0][1] == 7.0, _cap_to)
check(
    "시간 초과 시 start_all.bat·start_chrome_moonikotin.bat 안내 WARN",
    any(lv == "WARN" and "7초 안에 열리지 않았습니다" in m and "start_all.bat" in m and "start_chrome_moonikotin.bat" in m for lv, m in _log_to),
    _log_to,
)
check("대기 시작 로그", any("크롬 CDP 응답 대기 중" in m for _lv, m in _log_to), _log_to)
_rc_ok, _cap_ok, _log_ok = _run_main_wait(True, 7)
check("응답 확인 로그", any("크롬 CDP 응답 확인" in m for _lv, m in _log_ok), _log_ok)
check("응답 확인 시 main 종료 코드 0", _rc_ok == 0, _rc_ok)

print("CDP 연결 실패 안내 — 포트 닫힘 vs 포트 열림(연결 실패)")
import types  # noqa: E402

_saved_pw_mods = {k: sys.modules.get(k) for k in ("playwright", "playwright.sync_api")}


class _FakeChromium:
    def connect_over_cdp(self, url, timeout=0):
        raise RuntimeError("browser closed")


class _FakePW:
    chromium = _FakeChromium()

    def start(self):
        return self

    def stop(self):
        pass


_pw_pkg = types.ModuleType("playwright")
_pw_pkg.__path__ = []
_pw_sync = types.ModuleType("playwright.sync_api")
_pw_sync.sync_playwright = lambda: _FakePW()
sys.modules["playwright"] = _pw_pkg
sys.modules["playwright.sync_api"] = _pw_sync
try:
    _res_closed = bc.collect_account(
        {"account": "moonikotin", "brand_connect": True},
        {"account_ports": {"moonikotin": _closed_port}},
    )
    _srv_cdp2 = HTTPServer(("127.0.0.1", 0), _CdpHandler)
    _cdp2_port = _srv_cdp2.server_address[1]
    threading.Thread(target=_srv_cdp2.serve_forever, daemon=True).start()
    try:
        _res_open = bc.collect_account(
            {"account": "moonikotin", "brand_connect": True},
            {"account_ports": {"moonikotin": _cdp2_port}},
        )
    finally:
        _srv_cdp2.shutdown()
        _srv_cdp2.server_close()
finally:
    for _k, _v in _saved_pw_mods.items():
        if _v is None:
            sys.modules.pop(_k, None)
        else:
            sys.modules[_k] = _v
check(
    "포트 닫힘 → cdp_error + start_all.bat · start_chrome_moonikotin.bat 안내",
    _res_closed.get("status") == "cdp_error"
    and "디버그 포트가 열려 있지 않습니다" in _res_closed.get("message", "")
    and "start_all.bat" in _res_closed.get("message", "")
    and "start_chrome_moonikotin.bat" in _res_closed.get("message", ""),
    _res_closed,
)
check(
    "포트 열림 + 연결 실패 → 포트는 열려 있지만 연결하지 못했습니다 안내",
    _res_open.get("status") == "cdp_error" and "포트는 열려 있지만 연결하지 못했습니다" in _res_open.get("message", ""),
    _res_open,
)

print(f"\n통과 {ok} / 실패 {fail}")
sys.exit(1 if fail else 0)
