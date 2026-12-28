#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""브랜드 커넥트 키워드 검색 점검 (브라우저 없이 실행): python test_search_bc.py

- 인자 파싱 · 기본 키워드 · URL 인코딩 · 카드→상품 변환 · 결과 JSON 구조 ·
  main() 흐름(--no-git · 잠금 · 종료 코드)을 모킹으로 확인한다.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import brand_connect as bc  # noqa: E402
import search_bc as sb  # noqa: E402


SAMPLE_CARD = {
    "name": "해피콜 뉴그립 채칼가위 5중날",
    "store": "해피콜",
    "commission_text": "수수료 8%",
    "commission_extra": "",
    "price_text": "12,800원 18,000원",
    "original_text": "18,000원",
    "sale_text": "12,800원",
    "review_text": "4.8 리뷰 1,234",
    "href": "https://brand.naver.com/happycall/products/123",
    "text": "해피콜 뉴그립 채칼가위 5중날 수수료 8% 12,800원 18,000원",
}

TEXT_FALLBACK_CARD = {
    "name": "",
    "store": "",
    "commission_text": "",
    "commission_extra": "",
    "price_text": "",
    "original_text": "",
    "sale_text": "",
    "review_text": "",
    "href": "https://brand.naver.com/easycook/products/9",
    "text": "이지쿠킹 스텐 채칼가위 5날 수수료 10% 할인가 11,050원 판매가 13,000원",
}


def sample_item(query="채칼가위", rank=1):
    return {
        "name": "해피콜 뉴그립 채칼가위 5중날",
        "store": "해피콜",
        "price": 12800,
        "original_price": 18000,
        "discount_rate": None,
        "commission_rate": 8.0,
        "commission_extra": "",
        "expected_revenue": 1024,
        "expected_revenue_estimated": True,
        "rating": 4.8,
        "review_count": 1234,
        "status": "ON",
        "product_url": "https://brand.naver.com/happycall/products/123",
        "affiliate_url": "",
        "query": query,
        "rank": rank,
        "search_url": sb.build_search_url("1018265485397984", query),
    }


def sample_report(queries=None, status="ok"):
    queries = list(queries or sb.DEFAULT_QUERIES)
    results = {}
    for q in queries:
        if status == "ok":
            results[q] = {
                "query": q, "status": "ok", "count": 1, "items": [sample_item(q, 1)],
                "search_url": sb.build_search_url("1018265485397984", q), "error": "",
                "searched_at": "2026-12-28T21:00:00+09:00",
            }
        else:
            results[q] = {
                "query": q, "status": status, "count": 0, "items": [],
                "search_url": sb.build_search_url("1018265485397984", q),
                "error": sb.LOGIN_MESSAGE if status == "login_required" else "실패",
                "searched_at": "2026-12-28T21:00:00+09:00",
            }
    return sb.build_report("moonikotin", "1018265485397984", queries, 15, results, status, "")


class ParseArgsTests(unittest.TestCase):
    def test_defaults(self):
        args = sb.parse_args([])
        self.assertEqual(sb.resolve_queries(args), ["채칼가위", "5중날 채칼가위", "해피콜 채칼가위"])
        self.assertEqual(sb.DEFAULT_QUERIES, ["채칼가위", "5중날 채칼가위", "해피콜 채칼가위"])
        self.assertEqual(args.limit, 15)
        self.assertEqual(args.account, "moonikotin")
        self.assertEqual(args.wait_cdp, 60)
        self.assertEqual(args.lock_wait, 300)
        self.assertFalse(args.no_git)
        self.assertFalse(args.no_lock)
        self.assertFalse(args.headed)
        self.assertEqual(Path(args.out), sb.REPORT_PATH)
        self.assertEqual(Path(args.out).as_posix().split("/")[-2:], ["reports", "brand_connect_search.json"])

    def test_queries_and_repeated_query(self):
        args = sb.parse_args(["--query", "사과", "--query", " 배 ", "--queries", "귤, 사과,  귤 "])
        self.assertEqual(sb.resolve_queries(args), ["사과", "배", "귤"])

    def test_queries_only_and_flags(self):
        args = sb.parse_args([
            "--queries", "채칼가위,해피콜 채칼가위",
            "--limit", "5", "--account", "pksrh", "--wait-cdp", "10", "--lock-wait", "7",
            "--no-git", "--no-lock", "--headed", "--out", "tmp/out.json",
        ])
        self.assertEqual(sb.resolve_queries(args), ["채칼가위", "해피콜 채칼가위"])
        self.assertEqual(args.limit, 5)
        self.assertEqual(args.account, "pksrh")
        self.assertEqual(args.wait_cdp, 10.0)
        self.assertEqual(args.lock_wait, 7.0)
        self.assertTrue(args.no_git)
        self.assertTrue(args.no_lock)
        self.assertTrue(args.headed)
        self.assertEqual(args.out, "tmp/out.json")

    def test_split_queries_dedupes_and_ignores_blank(self):
        self.assertEqual(sb.split_queries(" a , b ,, a ,\n c "), ["a", "b", "c"])
        self.assertEqual(sb.split_queries(""), [])
        args = sb.parse_args(["--queries", " , "])
        self.assertEqual(sb.resolve_queries(args), ["채칼가위", "5중날 채칼가위", "해피콜 채칼가위"])


class UrlTests(unittest.TestCase):
    def test_build_search_url_encodes_query(self):
        url = sb.build_search_url("1018265485397984", "5중날 채칼가위")
        self.assertTrue(url.startswith("https://brandconnect.naver.com/1018265485397984/affiliate/products/search?query="))
        self.assertIn("query=5%EC%A4%91%EB%82%A0%20%EC%B1%84%EC%B9%BC%EA%B0%80%EC%9C%84", url)
        self.assertNotIn(" ", url)
        self.assertTrue(url.endswith("&tab=product"))

    def test_build_search_url_encodes_reserved_chars(self):
        url = sb.build_search_url("1018265485397984", "a&b/c?d=1")
        self.assertIn("query=a%26b%2Fc%3Fd%3D1", url)
        self.assertEqual(url.count("?"), 1)
        self.assertEqual(url.count("query="), 1)

    def test_build_search_url_without_space(self):
        url = sb.build_search_url("", "채칼가위")
        self.assertTrue(url.startswith("https://brandconnect.naver.com/affiliate/products/search?query="))


class CardToItemTests(unittest.TestCase):
    def test_reuses_brand_connect_parser(self):
        item = sb.card_to_item(SAMPLE_CARD, "채칼가위", 1)
        self.assertIsNotNone(item)
        self.assertEqual(item["name"], "해피콜 뉴그립 채칼가위 5중날")
        self.assertEqual(item["store"], "해피콜")
        self.assertEqual(item["price"], 12800)
        self.assertEqual(item["original_price"], 18000)
        self.assertEqual(item["commission_rate"], 8.0)
        self.assertEqual(item["expected_revenue"], 1024)
        self.assertTrue(item["expected_revenue_estimated"])
        self.assertEqual(item["product_url"], "https://brand.naver.com/happycall/products/123")
        self.assertEqual(item["query"], "채칼가위")
        self.assertEqual(item["rank"], 1)
        # brand_connect.parse_product_card 와 같은 결과를 쓴다
        self.assertEqual(item["price"], bc.parse_product_card(SAMPLE_CARD)["price"])

    def test_text_fallback_when_class_selectors_break(self):
        item = sb.card_to_item(TEXT_FALLBACK_CARD, "이지쿠킹", 2)
        self.assertIsNotNone(item)
        self.assertEqual(item["name"], "이지쿠킹 스텐 채칼가위 5날")
        self.assertEqual(item["price"], 11050)
        self.assertEqual(item["commission_rate"], 10.0)
        self.assertEqual(item["expected_revenue"], 1105)
        self.assertEqual(item["product_url"], "https://brand.naver.com/easycook/products/9")
        self.assertEqual(item["rank"], 2)

    def test_unreadable_card_returns_none(self):
        self.assertIsNone(sb.card_to_item({}, "q", 1))
        self.assertIsNone(sb.card_to_item({"name": "", "text": ""}, "q", 1))
        self.assertIsNone(sb.card_to_item(None, "q", 1))

    def test_guess_name_from_text(self):
        self.assertEqual(sb.guess_name_from_text("해피콜 채칼가위 수수료 8% 12,800원"), "해피콜 채칼가위")
        self.assertEqual(sb.guess_name_from_text(""), "")


class ReportTests(unittest.TestCase):
    def test_build_report_schema(self):
        items = [sb.card_to_item(SAMPLE_CARD, "채칼가위", 1)]
        results = {
            "채칼가위": {
                "query": "채칼가위", "status": "ok", "count": len(items), "items": items,
                "search_url": sb.build_search_url("1018265485397984", "채칼가위"), "error": "",
            },
        }
        report = sb.build_report("moonikotin", "1018265485397984", ["채칼가위"], 15, results)
        for key in ("schema_version", "updated_at", "updated_at_label", "account", "space_id",
                    "limit", "queries", "results", "status", "message"):
            self.assertIn(key, report)
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["account"], "moonikotin")
        self.assertEqual(report["space_id"], "1018265485397984")
        self.assertEqual(report["queries"], ["채칼가위"])
        self.assertEqual(report["status"], "ok")
        entry = report["results"]["채칼가위"]
        for key in ("status", "count", "items", "search_url", "error"):
            self.assertIn(key, entry)
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(entry["count"], 1)
        self.assertEqual(entry["error"], "")
        self.assertTrue(entry["items"][0]["name"])

    def test_build_report_orders_results_by_queries(self):
        results = {
            "b": {"query": "b", "status": "ok", "count": 1, "items": [], "search_url": "", "error": ""},
            "a": {"query": "a", "status": "login_required", "count": 0, "items": [], "search_url": "", "error": "x"},
        }
        report = sb.build_report("moonikotin", "1", ["a", "b"], 15, results)
        self.assertEqual(list(report["results"].keys()), ["a", "b"])
        self.assertEqual(report["status"], "ok")
        login = sb.build_report("moonikotin", "1", ["a"], 15, {"a": results["a"]})
        self.assertEqual(login["status"], "login_required")
        err = sb.build_report("moonikotin", "1", ["c"], 15, {"c": {"query": "c", "status": "error"}})
        self.assertEqual(err["status"], "error")

    def test_write_report_atomic_and_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "sub" / "brand_connect_search.json"
            report = sample_report(["채칼가위"])
            sb.write_report(out, report)
            self.assertTrue(out.exists())
            self.assertFalse(out.with_name(out.name + ".tmp").exists())
            loaded = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(loaded["queries"], ["채칼가위"])
            self.assertEqual(loaded["results"]["채칼가위"]["items"][0]["name"], "해피콜 뉴그립 채칼가위 5중날")
            self.assertIn("채칼가위", out.read_text(encoding="utf-8"))  # ensure_ascii=False

    def test_summary_lines(self):
        lines = "\n".join(sb.summary_lines(sample_report(["채칼가위"])))
        self.assertIn("브랜드 커넥트 키워드 검색 결과", lines)
        self.assertIn("[채칼가위] 1개", lines)
        self.assertIn("해피콜 뉴그립 채칼가위", lines)
        self.assertIn("12,800원", lines)
        self.assertIn("수수료 8%", lines)
        self.assertIn("예상 1,024원", lines)
        bad = "\n".join(sb.summary_lines(sample_report(["채칼가위"], status="login_required")))
        self.assertIn("login_required", bad)
        self.assertIn("로그인", bad)

    def test_empty_result_helper(self):
        e = sb._empty_result("채칼가위", "1018265485397984", "login_required", sb.LOGIN_MESSAGE)
        self.assertEqual(e["status"], "login_required")
        self.assertEqual(e["count"], 0)
        self.assertEqual(e["items"], [])
        self.assertIn("1018265485397984", e["search_url"])
        self.assertIn("query=", e["search_url"])


class MainFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "brand_connect_search.json"
        self._log_patch = mock.patch.object(sb, "LOG_PATH", Path(self.tmp.name) / "search_bc.log")
        self._log_patch.start()

    def tearDown(self):
        self._log_patch.stop()
        self.tmp.cleanup()

    def _run(self, argv, search_ret=None, acquire=(True, "")):
        buf = io.StringIO()
        with mock.patch.object(sb, "search_account", return_value=search_ret) as search_mock, \
             mock.patch.object(sb.bc, "wait_cdp_ready", return_value=True) as wait_mock, \
             mock.patch.object(sb.bc, "acquire_runner_write_lock", return_value=acquire) as lock_mock, \
             mock.patch.object(sb.bc, "release_runner_write_lock") as release_mock, \
             mock.patch.object(sb, "git_pull_safe") as pull_mock, \
             mock.patch.object(sb, "git_commit_push", return_value=True) as push_mock, \
             contextlib.redirect_stdout(buf):
            rc = sb.main(argv)
        return {
            "rc": rc, "out": buf.getvalue(), "search": search_mock, "wait": wait_mock,
            "lock": lock_mock, "release": release_mock, "pull": pull_mock, "push": push_mock,
        }

    def test_no_git_writes_json_and_skips_git_and_lock_wait(self):
        report = sample_report()
        res = self._run(
            ["--no-git", "--no-lock", "--wait-cdp", "0", "--out", str(self.out)],
            search_ret=report,
        )
        self.assertEqual(res["rc"], sb.EXIT_OK)
        self.assertEqual(res["pull"].call_count, 0)
        self.assertEqual(res["push"].call_count, 0)
        self.assertEqual(res["lock"].call_count, 0)
        self.assertEqual(res["release"].call_count, 0)
        self.assertEqual(res["wait"].call_count, 0)
        # search_account 에 기본 키워드 · limit 15 · 계정 moonikotin 이 그대로 간다
        args = res["search"].call_args[0]
        self.assertEqual(args[0], "moonikotin")
        self.assertEqual(args[1], ["채칼가위", "5중날 채칼가위", "해피콜 채칼가위"])
        self.assertEqual(args[2], 15)
        # 저장된 JSON 구조 확인
        saved = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(saved["account"], "moonikotin")
        self.assertEqual(saved["space_id"], "1018265485397984")
        self.assertEqual(saved["queries"], ["채칼가위", "5중날 채칼가위", "해피콜 채칼가위"])
        self.assertIn("results", saved)
        self.assertEqual(saved["results"]["채칼가위"]["count"], 1)
        self.assertIn("브랜드 커넥트 키워드 검색 결과", res["out"])
        self.assertIn("채칼가위", res["out"])

    def test_custom_queries_limit_account_and_wait_cdp(self):
        report = sample_report(["사과", "배"])
        report["limit"] = 3
        res = self._run(
            ["--queries", "사과,배", "--limit", "3", "--account", "moonikotin",
             "--wait-cdp", "5", "--no-git", "--no-lock", "--out", str(self.out)],
            search_ret=report,
        )
        self.assertEqual(res["rc"], sb.EXIT_OK)
        args = res["search"].call_args[0]
        self.assertEqual(args[1], ["사과", "배"])
        self.assertEqual(args[2], 3)
        self.assertEqual(res["wait"].call_count, 1)
        saved = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(saved["limit"], 3)
        self.assertEqual(saved["queries"], ["사과", "배"])

    def test_lock_acquired_and_released_and_git_called(self):
        report = sample_report(["채칼가위"])
        with mock.patch.object(sb.bc, "load_config", return_value={"git_enabled": True}):
            res = self._run(
                ["--wait-cdp", "0", "--out", str(self.out)], search_ret=report,
            )
        self.assertEqual(res["rc"], sb.EXIT_OK)
        self.assertEqual(res["lock"].call_count, 1)
        self.assertEqual(res["release"].call_count, 1)
        self.assertEqual(res["pull"].call_count, 1)
        self.assertEqual(res["push"].call_count, 1)
        pushed_rel = res["push"].call_args[0][0]
        self.assertTrue(pushed_rel.endswith("brand_connect_search.json"), pushed_rel)
        self.assertNotIn("\\", pushed_rel)  # git 은 슬래시 경로

    def test_busy_exit_code_when_lock_not_acquired(self):
        res = self._run(
            ["--no-git", "--wait-cdp", "0", "--out", str(self.out)],
            search_ret=sample_report(), acquire=(False, "다른 러너가 원고를 쓰는 중입니다."),
        )
        self.assertEqual(res["rc"], sb.EXIT_BUSY)
        self.assertEqual(res["search"].call_count, 0)
        self.assertEqual(res["release"].call_count, 0)
        self.assertFalse(self.out.exists())
        self.assertIn("건너뜁니다", res["out"])

    def test_login_required_returns_failed_and_still_saves_report(self):
        report = sample_report(status="login_required")
        res = self._run(
            ["--no-git", "--no-lock", "--wait-cdp", "0", "--out", str(self.out)],
            search_ret=report,
        )
        self.assertEqual(res["rc"], sb.EXIT_FAILED)
        saved = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "login_required")
        self.assertEqual(saved["results"]["채칼가위"]["status"], "login_required")
        self.assertTrue(self.out.exists())

    def test_empty_or_error_results_return_failed(self):
        report = sample_report(["채칼가위"], status="empty")
        res = self._run(
            ["--no-git", "--no-lock", "--wait-cdp", "0", "--out", str(self.out)],
            search_ret=report,
        )
        self.assertEqual(res["rc"], sb.EXIT_FAILED)

    def test_partial_ok_returns_ok(self):
        queries = ["채칼가위", "해피콜 채칼가위"]
        results = {
            "채칼가위": {"query": "채칼가위", "status": "ok", "count": 1, "items": [sample_item("채칼가위", 1)],
                       "search_url": "u", "error": ""},
            "해피콜 채칼가위": {"query": "해피콜 채칼가위", "status": "empty", "count": 0, "items": [],
                          "search_url": "u", "error": "검색 결과가 없습니다."},
        }
        report = sb.build_report("moonikotin", "1018265485397984", queries, 15, results)
        res = self._run(
            ["--no-git", "--no-lock", "--wait-cdp", "0", "--out", str(self.out)],
            search_ret=report,
        )
        self.assertEqual(res["rc"], sb.EXIT_OK)
        saved = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(saved["results"]["해피콜 채칼가위"]["status"], "empty")


class SearchOneTests(unittest.TestCase):
    """브라우저 없이 가짜 page 로 search_one 흐름(검색 · limit · 로그인 풀림 · 빈 결과 · 오류)을 확인."""

    class FakePage:
        def __init__(self, cards=None, body="", login=False, fail_evaluate=False, shot_error=False):
            self.cards = cards if cards is not None else []
            self.body = body
            self.login = login
            self.fail_evaluate = fail_evaluate
            self.shot_error = shot_error
            self.url = "https://brandconnect.naver.com/1018265485397984/affiliate/products/search"
            self.goto_calls = []
            self.screenshots = []
            self.waits = 0
            self.wait_ms = []
            self.evaluate_scripts = []

        def goto(self, url, **kw):
            self.goto_calls.append(url)
            self.url = url
            if self.login:
                self.url = "https://nid.naver.com/nidlogin.login"
            return None

        def wait_for_load_state(self, *a, **k):
            return None

        def wait_for_timeout(self, ms):
            self.waits += 1
            self.wait_ms.append(ms)

        def title(self):
            return "NAVER 로그인" if self.login else "브랜드 커넥트"

        def evaluate(self, script, *a):
            self.evaluate_scripts.append(script)
            if script == bc._JS_EXTRACT_PRODUCT_CARDS:
                if self.fail_evaluate:
                    raise RuntimeError("evaluate 실패")
                return self.cards
            if "document.body" in str(script):
                return self.body
            return []

        def screenshot(self, path=None, **kw):
            if self.shot_error:
                raise RuntimeError("스크린샷 실패")
            Path(path).write_bytes(b"PNG")
            self.screenshots.append(path)

        def close(self):
            pass

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._log_patch = mock.patch.object(sb, "LOG_PATH", Path(self.tmp.name) / "search_bc.log")
        self._shot_patch = mock.patch.object(sb, "SCREENSHOT_DIR", Path(self.tmp.name) / "shots")
        self._log_patch.start()
        self._shot_patch.start()

    def tearDown(self):
        self._shot_patch.stop()
        self._log_patch.stop()
        self.tmp.cleanup()

    def test_ok_applies_limit_and_fields(self):
        cards = [dict(SAMPLE_CARD, name=f"채칼가위 {i}", href=f"https://brand.naver.com/p/{i}") for i in range(1, 4)]
        page = self.FakePage(cards=cards)
        entry = sb.search_one(page, "moonikotin", "1018265485397984", "5중날 채칼가위", 2, 1)
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(entry["count"], 2)
        self.assertEqual(entry["error"], "")
        self.assertEqual([it["rank"] for it in entry["items"]], [1, 2])
        self.assertEqual([it["query"] for it in entry["items"]], ["5중날 채칼가위", "5중날 채칼가위"])
        self.assertEqual(entry["items"][0]["name"], "채칼가위 1")
        self.assertEqual(entry["items"][0]["store"], "해피콜")
        self.assertEqual(entry["items"][0]["price"], 12800)
        self.assertEqual(entry["items"][0]["commission_rate"], 8.0)
        self.assertEqual(entry["items"][0]["expected_revenue"], 1024)
        self.assertEqual(entry["items"][0]["product_url"], "https://brand.naver.com/p/1")
        self.assertEqual(entry["items"][0]["search_url"], entry["search_url"])
        self.assertIn("query=5%EC%A4%91%EB%82%A0%20%EC%B1%84%EC%B9%BC%EA%B0%80%EC%9C%84", entry["search_url"])
        self.assertEqual(page.goto_calls, [entry["search_url"]])
        self.assertNotIn("screenshot", entry)

    def test_login_required_detected(self):
        page = self.FakePage(cards=[SAMPLE_CARD], login=True)
        entry = sb.search_one(page, "moonikotin", "1018265485397984", "채칼가위", 15, 1)
        self.assertEqual(entry["status"], "login_required")
        self.assertEqual(entry["count"], 0)
        self.assertEqual(entry["items"], [])
        self.assertIn("로그인", entry["error"])

    def test_empty_result_takes_screenshot_and_note(self):
        page = self.FakePage(cards=[], body="검색 결과가 없습니다.")
        entry = sb.search_one(page, "moonikotin", "1018265485397984", "없는키워드", 15, 1)
        self.assertEqual(entry["status"], "empty")
        self.assertEqual(entry["error"], "검색 결과가 없습니다.")
        self.assertEqual(entry["count"], 0)
        self.assertTrue(entry["screenshot"].endswith(".png"))
        self.assertEqual(len(page.screenshots), 1)
        # 카드가 아예 안 떠도 2번까지 더 기다려 본다 (settle 1300ms + 재시도 900ms × 2)
        self.assertEqual(page.wait_ms.count(900), 2)
        self.assertEqual(page.waits, 3)

    def test_empty_without_message_mentions_structure(self):
        page = self.FakePage(cards=[], body="브랜드 커넥트")
        entry = sb.search_one(page, "moonikotin", "1018265485397984", "채칼가위", 15, 2)
        self.assertEqual(entry["status"], "empty")
        self.assertIn("페이지 구조", entry["error"])
        self.assertTrue(entry["screenshot"])

    def test_exception_returns_error_with_screenshot(self):
        page = self.FakePage(cards=[SAMPLE_CARD])
        with mock.patch.object(sb, "_collect_cards", side_effect=RuntimeError("boom")):
            entry = sb.search_one(page, "moonikotin", "1018265485397984", "채칼가위", 15, 1)
        self.assertEqual(entry["status"], "error")
        self.assertIn("검색 중 오류", entry["error"])
        self.assertIn("boom", entry["error"])
        self.assertEqual(entry["count"], 0)
        self.assertEqual(entry["items"], [])
        self.assertTrue(entry.get("screenshot"))

    def test_goto_failure_returns_error_with_screenshot(self):
        page = self.FakePage(cards=[SAMPLE_CARD])

        def bad_goto(url, **kw):
            raise RuntimeError("이동 실패")

        page.goto = bad_goto
        with mock.patch.object(sb.bc, "log") as log_mock:
            entry = sb.search_one(page, "moonikotin", "1018265485397984", "채칼가위", 15, 1)
        self.assertEqual(entry["status"], "error")
        self.assertEqual(entry["error"], "검색 페이지를 열지 못했습니다.")
        self.assertTrue(entry.get("screenshot"))
        self.assertEqual(log_mock.call_count, 1)

    def test_screenshot_failure_does_not_break_result(self):
        page = self.FakePage(cards=[], body="검색 결과가 없습니다.", shot_error=True)
        entry = sb.search_one(page, "moonikotin", "1018265485397984", "채칼가위", 15, 1)
        self.assertEqual(entry["status"], "empty")
        self.assertEqual(entry.get("screenshot"), "")

    def test_search_account_cdp_error_without_chrome(self):
        with mock.patch.object(sb.bc, "account_cdp_url", return_value="http://127.0.0.1:9222"), \
             mock.patch.object(sb.bc, "probe_cdp", return_value=None):
            report = sb.search_account("moonikotin", ["채칼가위", "해피콜 채칼가위"], 15, {})
        self.assertEqual(report["status"], "cdp_error")
        self.assertEqual(report["account"], "moonikotin")
        self.assertEqual(report["space_id"], "1018265485397984")
        self.assertEqual(report["queries"], ["채칼가위", "해피콜 채칼가위"])
        for q in report["queries"]:
            entry = report["results"][q]
            self.assertEqual(entry["status"], "cdp_error")
            self.assertEqual(entry["count"], 0)
            self.assertEqual(entry["items"], [])
            self.assertIn("start_all.bat", entry["error"])
            self.assertIn("query=", entry["search_url"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
