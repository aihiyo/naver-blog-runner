#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
naver_blog_gui.py GUI 스모크 테스트 (가짜 tkinter 로 헤드리스 실행)

    python test_gui_smoke.py

- 실제 tkinter 가 없는 환경에서도 위젯 구성·이벤트 펌프·필터·테마 전환·러너 시작/중지 배선을 검증한다.
- 가짜 tkinter 는 실제 Tk 처럼 'disabled' 상태의 Text 에 insert 하면 예외를 낸다.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


# ------------------------------------------------------------------ 가짜 tkinter


class FakeWidget:
    def __init__(self, parent=None, **kw):
        self.parent = parent
        self.options = dict(kw)
        self._grid = None
        self._pack = None

    def configure(self, **kw):
        self.options.update(kw)

    config = configure

    def pack(self, **kw):
        self._pack = kw

    def grid(self, **kw):
        self._grid = kw

    def columnconfigure(self, *args, **kw):
        pass

    def rowconfigure(self, *args, **kw):
        pass

    def destroy(self):
        self.destroyed = True


class FakeTk(FakeWidget):
    def __init__(self):
        super().__init__(None)
        self.title_text = ""
        self.geometry_value = ""
        self._after_seq = 0
        self.after_calls = []
        self.after_cancelled = []
        self.protocols = {}
        self.destroyed = False
        self.mainloop_called = False

    def title(self, text):
        self.title_text = text

    def geometry(self, value):
        self.geometry_value = value

    def minsize(self, w, h):
        self.minsize_value = (w, h)

    def after(self, ms, fn):
        self._after_seq += 1
        self.after_calls.append((self._after_seq, ms, fn))
        return self._after_seq

    def after_cancel(self, after_id):
        self.after_cancelled.append(after_id)

    def protocol(self, name, fn):
        self.protocols[name] = fn

    def destroy(self):
        self.destroyed = True

    def mainloop(self):
        self.mainloop_called = True


class FakeButton(FakeWidget):
    def __init__(self, parent=None, **kw):
        super().__init__(parent, **kw)
        self.invoked = 0

    def invoke(self):
        self.invoked += 1
        cmd = self.options.get("command")
        if cmd:
            cmd()


class FakeNotebook(FakeWidget):
    def __init__(self, parent=None, **kw):
        super().__init__(parent, **kw)
        self.tabs = []

    def add(self, child, text=""):
        self.tabs.append([child, text])

    def tab(self, child, text=None):
        for entry in self.tabs:
            if entry[0] is child:
                if text is not None:
                    entry[1] = text
                return entry[1]
        return ""


class FakeTreeview(FakeWidget):
    def __init__(self, parent=None, **kw):
        super().__init__(parent, **kw)
        self._cols = {}
        self._rows = {}
        self._order = []
        self._seq = 0
        self._tags = {}

    def heading(self, col, **kw):
        self._cols.setdefault(col, {})["heading"] = kw

    def column(self, col, **kw):
        self._cols.setdefault(col, {})["column"] = kw

    def insert(self, parent, index, values=(), tags=(), **kw):
        self._seq += 1
        iid = f"I{self._seq:04d}"
        self._rows[iid] = {"values": tuple(values), "tags": tuple(tags)}
        self._order.append(iid)
        return iid

    def delete(self, *ids):
        for iid in ids:
            self._rows.pop(iid, None)
            if iid in self._order:
                self._order.remove(iid)

    def get_children(self):
        return tuple(self._order)

    def rows(self):
        return [self._rows[i]["values"] for i in self._order]

    def row_tags(self):
        return [self._rows[i]["tags"] for i in self._order]

    def tag_configure(self, name, **kw):
        self._tags[name] = kw

    def yview(self, *args):
        pass


class FakeScrollbar(FakeWidget):
    def set(self, *args):
        pass


class FakeCheckbutton(FakeWidget):
    def invoke(self):
        cmd = self.options.get("command")
        if cmd:
            cmd()


class FakeEntry(FakeWidget):
    """ttk.Entry 대역 — textvariable(FakeVar) 로 값 읽기/쓰기."""

    def __init__(self, parent=None, **kw):
        super().__init__(parent, **kw)
        self.var = kw.get("textvariable")

    def get(self):
        return self.var.get() if self.var is not None else ""

    def delete(self, start, end=None):
        if self.var is not None:
            self.var.set("")

    def insert(self, index, text):
        if self.var is not None:
            self.var.set(str(self.var.get() or "") + str(text))


class FakeText(FakeWidget):
    def __init__(self, parent=None, **kw):
        super().__init__(parent, **kw)
        self.content = ""
        self.state = kw.get("state", "normal")
        self.tags = {}
        self.see_calls = 0
        self.insert_log = []

    def configure(self, **kw):
        if "state" in kw:
            self.state = kw["state"]
        self.options.update(kw)

    def tag_configure(self, name, **kw):
        self.tags[name] = kw

    def _offset(self, index):
        s = str(index)
        if s == "end":
            return len(self.content)
        line_s, _, col_s = s.partition(".")
        try:
            line = int(line_s)
            col = int(col_s or 0)
        except ValueError:
            return len(self.content)
        if line <= 1:
            return min(col, len(self.content))
        lines = self.content.split("\n")
        off = sum(len(x) + 1 for x in lines[: line - 1])
        cur = lines[line - 1] if line - 1 < len(lines) else ""
        return min(off + min(col, len(cur)), len(self.content))

    def insert(self, index, text, tags=None):
        if self.state == "disabled":
            raise RuntimeError("Text is disabled — state='normal' 없이 insert 함")
        off = self._offset(index)
        self.content = self.content[:off] + text + self.content[off:]
        self.insert_log.append((text, tags))

    def delete(self, start, end=None):
        if self.state == "disabled":
            raise RuntimeError("Text is disabled — state='normal' 없이 delete 함")
        if end is None:
            end = "end"
        a = self._offset(start)
        b = self._offset(end)
        self.content = self.content[:a] + self.content[b:]

    def see(self, index):
        self.see_calls += 1

    def yview(self, *args):
        pass


class FakeVar:
    def __init__(self, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class FakeStyle:
    def __init__(self, root=None):
        self.configured = {}
        self.mapped = {}
        self.theme = None

    def theme_use(self, name):
        self.theme = name

    def configure(self, name, **kw):
        self.configured.setdefault(name, {}).update(kw)

    def map(self, name, **kw):
        self.mapped.setdefault(name, {}).update(kw)


class FakeFont:
    def __init__(self, **kw):
        self.kw = kw


def install_fake_tkinter():
    tk = types.ModuleType("tkinter")
    ttk = types.ModuleType("tkinter.ttk")
    tkfont = types.ModuleType("tkinter.font")
    messagebox = types.ModuleType("tkinter.messagebox")

    tk.Tk = FakeTk
    tk.Frame = FakeWidget
    tk.Label = FakeWidget
    tk.Text = FakeText
    tk.Entry = FakeEntry
    tk.BooleanVar = FakeVar
    tk.StringVar = FakeVar
    tk.TclError = Exception

    ttk.Style = FakeStyle
    ttk.Button = FakeButton
    ttk.Notebook = FakeNotebook
    ttk.Treeview = FakeTreeview
    ttk.Scrollbar = FakeScrollbar
    ttk.Checkbutton = FakeCheckbutton
    ttk.Entry = FakeEntry

    tkfont.Font = FakeFont
    tkfont.families = lambda root=None: ["Malgun Gothic", "Consolas"]

    messagebox.result = True
    messagebox.warnings = []
    messagebox.askokcancel = lambda *a, **k: messagebox.result
    messagebox.showerror = lambda *a, **k: None
    messagebox.showwarning = lambda *a, **k: messagebox.warnings.append(a)

    tk.ttk = ttk
    tk.font = tkfont
    tk.messagebox = messagebox
    sys.modules["tkinter"] = tk
    sys.modules["tkinter.ttk"] = ttk
    sys.modules["tkinter.font"] = tkfont
    sys.modules["tkinter.messagebox"] = messagebox
    return {"tk": tk, "ttk": ttk, "font": tkfont, "messagebox": messagebox}


FAKE_TK = install_fake_tkinter()
import gui_core  # noqa: E402
import naver_blog_gui as gui  # noqa: E402

FAKE_RUNNER_SOURCE = r'''
import os, sys, time
print("fake gui runner start", flush=False)
print("args=" + " ".join(sys.argv[1:]), flush=False)
print("한글 실시간 로그", flush=False)
print("fake gui runner sleeping", flush=False)
time.sleep(60)
'''

FAKE_BRAND_CONNECT_SOURCE = r'''
import sys
print("fake brand connect start", flush=False)
print("args=" + " ".join(sys.argv[1:]), flush=False)
print("fake brand connect done", flush=False)
'''

FAKE_SEARCH_BC_SOURCE = r'''
import json, sys
from pathlib import Path

print("fake search_bc start", flush=False)
print("args=" + " ".join(sys.argv[1:]), flush=False)
args = sys.argv[1:]
queries = ["채칼가위"]
if "--queries" in args:
    queries = [q.strip() for q in args[args.index("--queries") + 1].split(",") if q.strip()]
results = {}
for q in queries:
    results[q] = {
        "query": q, "status": "ok", "count": 1,
        "search_url": "https://brandconnect.naver.com/1018265485397984/affiliate/products/search?query=x",
        "error": "", "searched_at": "2026-12-28T21:00:00+09:00",
        "items": [{
            "rank": 1, "query": q, "name": "해피콜 뉴그립 채칼가위", "store": "해피콜",
            "price": 12800, "original_price": 18000, "commission_rate": 8.0,
            "commission_extra": "", "expected_revenue": 1024,
            "expected_revenue_estimated": True, "product_url": "https://brand.naver.com/happycall/products/1",
        }],
    }
report = {
    "schema_version": 1, "updated_at": "2026-12-28T21:00:00+09:00", "updated_at_label": "2026-12-28 21:00",
    "source": "naver-blog-runner/search_bc.py", "account": "moonikotin",
    "space_id": "1018265485397984", "limit": 15, "status": "ok", "message": "",
    "queries": queries, "results": results,
}
out = Path("reports") / "brand_connect_search.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
print("보고서 저장: " + str(out), flush=False)
print("fake search_bc done", flush=False)
'''

FAKE_YOUTUBE_RUNNER_SOURCE = r'''
import json, os, sys, time
from pathlib import Path


def git_pull():
    print("fake youtube git pull ok", flush=False)


if __name__ == "__main__":
    print("fake youtube runner start", flush=False)
    print("cwd=" + os.getcwd(), flush=False)
    print("args=" + " ".join(sys.argv[1:]), flush=False)
    if "--check" in sys.argv:
        print("fake youtube check ok", flush=False)
        sys.exit(0)
    out = Path("jobs") / "results" / "demo-result.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "id": "demo-result", "status": "uploaded", "title": "데모 영상",
        "channel": {"name": "마음대로원하는대로"}, "url": "https://youtu.be/demo1234567",
        "finishedAt": "2026-12-24T22:40:00+09:00",
    }, ensure_ascii=False), encoding="utf-8")
    print("결과 저장: jobs/results/demo-result.json (uploaded)", flush=False)
    print("fake youtube upload sleeping", flush=False)
    time.sleep(60)
'''


def wait_until(predicate, timeout=8.0, interval=0.03):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def make_job(path: Path, data: dict, mtime: float | None = None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


class GuiSmokeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root_dir = Path(self.tmp.name)
        (self.root_dir / "config.json").write_text(json.dumps({
            "chrome_debug_url": "http://127.0.0.1:9222",
            "account_ports": {"moonikotin": 9222, "gkwlgh20": 9224},
            "account_profiles": {"moonikotin": str(self.root_dir / "p1"), "gkwlgh20": str(self.root_dir / "p2")},
            "default_blog_id": "moonikotin",
        }), encoding="utf-8")
        (self.root_dir / "runner.py").write_text(FAKE_RUNNER_SOURCE, encoding="utf-8")
        (self.root_dir / "brand_connect.py").write_text(FAKE_BRAND_CONNECT_SOURCE, encoding="utf-8")
        make_job(self.root_dir / "jobs" / "pending" / "2026-12-21-moonikotin-a-v1.json", {
            "id": "2026-12-21-moonikotin-a-v1", "account": "moonikotin", "mode": "draft", "title": "대기 원고 하나",
        }, mtime=1000)
        make_job(self.root_dir / "jobs" / "pending" / "2026-12-21-gkwlgh20-b-v1.json", {
            "id": "2026-12-21-gkwlgh20-b-v1", "account": "gkwlgh20", "mode": "publish", "title": "대기 원고 둘",
        }, mtime=2000)
        make_job(self.root_dir / "jobs" / "done" / "2026-12-20-moonikotin-d1.json", {
            "id": "2026-12-20-moonikotin-d1", "account": "moonikotin", "mode": "draft", "title": "완료 원고",
        }, mtime=500)
        make_job(self.root_dir / "jobs" / "results" / "2026-12-20-moonikotin-d1.json", {
            "id": "2026-12-20-moonikotin-d1", "status": "drafted", "finishedAt": "2026-12-21T14:12:44",
        })
        self.tk_root = FakeTk()
        self.app = gui.RunnerGuiApp(tk_root=self.tk_root, root_dir=self.root_dir, start_workers=False)
        self._orig_check_cdp = gui_core.check_cdp
        self._orig_wait_ports = gui_core.wait_for_ports

    def tearDown(self):
        gui_core.check_cdp = self._orig_check_cdp
        gui_core.wait_for_ports = self._orig_wait_ports
        try:
            self.app.mgr.shutdown(timeout=2.0)
        except Exception:
            pass
        self.tmp.cleanup()

    def pump(self, seconds=0.0):
        end = time.time() + seconds
        while True:
            self.app._pump_events()
            if time.time() >= end:
                break
            time.sleep(0.02)

    def test_initial_layout(self):
        app = self.app
        self.assertEqual(self.tk_root.title_text, "네이버 블로그 러너")
        self.assertEqual(app.accounts, ["moonikotin", "gkwlgh20"])
        self.assertEqual(app.ports, {"moonikotin": 9222, "gkwlgh20": 9224})
        self.assertIn("moonikotin", app.cards)
        self.assertIn("gkwlgh20", app.cards)
        self.assertEqual(app.cards["moonikotin"]["chrome_text"].options["text"], "확인 중... (CDP 9222)")
        # 탭 제목에 개수 표시
        self.assertIn("대기 원고 (2)", app.notebook.tabs[0][1])
        self.assertIn("최근 완료 (1)", app.notebook.tabs[1][1])
        # 대기 원고 목록 (최신 mtime 순)
        rows = app.pending_tree.rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][0], "2026-12-21-gkwlgh20-b-v1.json")
        self.assertEqual(rows[0][1], "gkwlgh20")
        self.assertEqual(rows[0][2], "대기 원고 둘")
        self.assertEqual(rows[0][3], "발행")
        self.assertEqual(rows[0][4], "대기")
        self.assertEqual(rows[1][4], "대기")
        done_rows = app.done_tree.rows()
        self.assertEqual(done_rows[0][4], "임시저장 완료")
        self.assertEqual(done_rows[0][5], "12-21 14:12")
        # 카드의 원고 수
        self.assertIn("대기 원고 1건", app.cards["moonikotin"]["jobs_text"].options["text"])
        self.assertIn("최근 완료 1건", app.cards["moonikotin"]["jobs_text"].options["text"])
        # 시스템 시작 로그
        self.assertIn("GUI 시작", app.log_text.content)
        # 수동 브랜드 커넥트 버튼이 상단 바에 있다
        self.assertIn("브랜드 커넥트 동기화", app.top_brand_btn.options["text"])

    def test_log_stream_filters_and_autoscroll(self):
        app = self.app
        app._emit("log", source="moonikotin", text="[12:00:00] INFO    [moonikotin] 달린다")
        app._emit("log", source="gkwlgh20", text="[12:00:01] WARN    [gkwlgh20] 조심")
        app._emit("log", source="시스템", text="[12:00:02] ERROR   뭔가 실패")
        self.pump()
        content = app.log_text.content
        self.assertIn("달린다", content)
        self.assertIn("조심", content)
        self.assertIn("뭔가 실패", content)
        # 필터: moonikotin
        app._set_log_filter("moonikotin")
        self.assertIn("달린다", app.log_text.content)
        self.assertNotIn("조심", app.log_text.content)
        self.assertEqual(app.filter_buttons["moonikotin"].options["style"], "FilterOn.TButton")
        self.assertEqual(app.filter_buttons["전체"].options["style"], "Filter.TButton")
        # 필터: 시스템
        app._set_log_filter("시스템")
        self.assertIn("뭔가 실패", app.log_text.content)
        self.assertIn("GUI 시작", app.log_text.content)
        self.assertNotIn("달린다", app.log_text.content)
        # 필터를 새로 켜면 그동안 온 로그도 버퍼에서 다시 그려진다
        app._emit("log", source="gkwlgh20", text="[12:00:03] INFO    [gkwlgh20] 나중에 온 줄")
        self.pump()
        app._set_log_filter("gkwlgh20")
        self.assertIn("나중에 온 줄", app.log_text.content)
        self.assertNotIn("뭔가 실패", app.log_text.content)
        # 전체
        app._set_log_filter("전체")
        self.assertIn("달린다", app.log_text.content)
        self.assertIn("나중에 온 줄", app.log_text.content)
        # 자동 스크롤 토글
        app.autoscroll_var.set(False)
        before = app.log_text.see_calls
        app._emit("log", source="moonikotin", text="[12:00:04] INFO    [moonikotin] 스크롤 없이")
        self.pump()
        self.assertEqual(app.log_text.see_calls, before)
        app.autoscroll_var.set(True)
        app._on_autoscroll_toggle()
        self.assertEqual(app.log_text.see_calls, before + 1)
        app._emit("log", source="moonikotin", text="[12:00:05] INFO    [moonikotin] 스크롤 하며")
        self.pump()
        self.assertGreater(app.log_text.see_calls, before + 1)
        # 로그 지우기
        app.clear_log()
        self.assertEqual(app.log_text.content, "")
        self.assertEqual(len(app.log_buffer), 0)
        # 필터를 바꿔도 빈 상태 유지
        app._set_log_filter("moonikotin")
        self.assertEqual(app.log_text.content, "")

    def test_status_and_cdp_events_update_cards(self):
        app = self.app
        app._emit("cdp", status={"moonikotin": True, "gkwlgh20": False})
        app._emit("status", account="moonikotin", runner="running")
        app._emit("status", account="gkwlgh20", runner="login_required")
        self.pump()
        self.assertIn("실행 중 (CDP 9222)", app.cards["moonikotin"]["chrome_text"].options["text"])
        self.assertIn("미실행 (CDP 9224)", app.cards["gkwlgh20"]["chrome_text"].options["text"])
        self.assertEqual(app.cards["moonikotin"]["runner_text"].options["text"], "실행 중")
        self.assertEqual(app.cards["moonikotin"]["runner_btn"].options["text"], "러너 중지")
        self.assertEqual(app.cards["moonikotin"]["runner_btn"].options["style"], "Danger.TButton")
        self.assertIn("login_required", app.cards["gkwlgh20"]["runner_text"].options["text"])
        self.assertEqual(app.cards["gkwlgh20"]["runner_btn"].options["text"], "러너 시작")
        # error 상태
        app._emit("status", account="gkwlgh20", runner="error")
        self.pump()
        self.assertIn("오류", app.cards["gkwlgh20"]["runner_text"].options["text"])

    def test_jobs_auto_refresh_on_result_log_and_signature(self):
        app = self.app
        # 파일이 그대로면 refresh_jobs(force=False) 는 건너뛴다
        self.assertFalse(app.refresh_jobs(force=False))
        # pending 의 원고가 done 으로 옮겨졌다고 가짜로 반영
        pend = self.root_dir / "jobs" / "pending" / "2026-12-21-moonikotin-a-v1.json"
        done = self.root_dir / "jobs" / "done" / "2026-12-21-moonikotin-a-v1.json"
        pend.replace(done)
        make_job(self.root_dir / "jobs" / "results" / "2026-12-21-moonikotin-a-v1.json", {
            "id": "2026-12-21-moonikotin-a-v1", "status": "drafted", "finishedAt": "2026-12-21T15:00:00",
        })
        # "결과 저장" 로그가 오면 자동으로 새로고침
        app._emit("log", source="moonikotin", text="[15:00:01] INFO    [moonikotin] 결과 저장: jobs/results/x.json (drafted)")
        self.pump()
        self.assertIn("대기 원고 (1)", app.notebook.tabs[0][1])
        self.assertIn("최근 완료 (2)", app.notebook.tabs[1][1])
        self.assertEqual(app.pending_tree.rows()[0][0], "2026-12-21-gkwlgh20-b-v1.json")
        self.assertEqual(app.done_tree.rows()[0][0], "2026-12-21-moonikotin-a-v1.json")
        self.assertIn("대기 원고 0건", app.cards["moonikotin"]["jobs_text"].options["text"])
        self.assertIn("최근 완료 2건", app.cards["moonikotin"]["jobs_text"].options["text"])

    def test_empty_and_broken_job_rows(self):
        app = self.app
        pending_dir = self.root_dir / "jobs" / "pending"
        for p in pending_dir.glob("*.json"):
            p.unlink()
        app.refresh_jobs(force=True)
        self.assertIn("대기 원고 (0)", app.notebook.tabs[0][1])
        rows = app.pending_tree.rows()
        self.assertEqual(len(rows), 1)
        self.assertIn("대기 중인 원고가 없습니다", rows[0][2])
        self.assertEqual(app.pending_tree.row_tags()[0], ("empty",))
        # 깨진 json 은 목록에 '파일 오류' 로 뜬다
        (pending_dir / "broken.json").write_text("{oops", encoding="utf-8")
        app.refresh_jobs(force=True)
        self.assertEqual(app.pending_tree.rows()[0][4], "파일 오류")
        self.assertEqual(app.pending_tree.row_tags()[0], ("error",))

    def test_theme_toggle(self):
        app = self.app
        self.assertEqual(app.theme_name, "dark")
        self.assertEqual(app.container.options["bg"], "#0b1120")
        self.assertEqual(app.theme_btn.options["text"], "밝게 보기")
        app.toggle_theme()
        self.assertEqual(app.theme_name, "light")
        self.assertEqual(app.container.options["bg"], "#eef2f7")
        self.assertEqual(self.tk_root.options["bg"], "#eef2f7")
        self.assertEqual(app.theme_btn.options["text"], "어둡게 보기")
        self.assertEqual(app.log_text.tags["err"]["foreground"], "#b91c1c")
        app.toggle_theme()
        self.assertEqual(app.container.options["bg"], "#0b1120")
        self.assertEqual(app.log_text.tags["err"]["foreground"], "#fca5a5")

    def test_oneshot_buttons_busy_state(self):
        app = self.app
        app._emit("oneshot", key="git_pull", running=True, rc=None)
        self.pump()
        self.assertEqual(app.top_git_btn.options["state"], "disabled")
        self.assertEqual(app.top_brand_btn.options["state"], "normal")
        app._emit("oneshot", key="brand_connect", running=True, rc=None)
        self.pump()
        self.assertEqual(app.top_brand_btn.options["state"], "disabled")
        app._emit("oneshot", key="git_pull", running=False, rc=0)
        app._emit("oneshot", key="brand_connect", running=False, rc=1)
        self.pump()
        self.assertEqual(app.top_git_btn.options["state"], "normal")
        self.assertEqual(app.top_brand_btn.options["state"], "normal")
        self.assertIn("새 원고 받기 완료 — 대기 원고 2건", app.log_text.content)

    def test_chrome_open_button(self):
        app = self.app
        calls = []

        def fake_launch(account):
            calls.append(account)
            return True, f"{account} 크롬 실행 중... (CDP {app.ports[account]})"

        app._launch_chrome = fake_launch
        gui_core.check_cdp = lambda port, **k: True
        app.open_chrome_for("gkwlgh20")
        self.assertTrue(wait_until(lambda: (self.pump(), app._cdp_state["gkwlgh20"] is True)[1], timeout=5.0))
        self.assertEqual(calls, ["gkwlgh20"])
        self.assertIn("크롬 실행 중", app.log_text.content)
        self.assertIn("실행 중 (CDP 9224)", app.cards["gkwlgh20"]["chrome_text"].options["text"])

    def test_runner_start_stop_and_realtime_log(self):
        app = self.app
        # 카드의 [러너 시작] 버튼 동작과 같은 경로
        app.toggle_runner("moonikotin")
        self.assertTrue(wait_until(
            lambda: (self.pump(), "fake gui runner sleeping" in app.log_text.content and app._runner_state["moonikotin"] == "running")[1],
            timeout=8.0,
        ), app.log_text.content)
        content = app.log_text.content
        self.assertIn("러너 시작 — python -u runner.py --watch --account moonikotin", content)
        self.assertIn("args=--watch --account moonikotin", content)
        self.assertIn("한글 실시간 로그", content)
        self.assertEqual(app.cards["moonikotin"]["runner_text"].options["text"], "실행 중")
        self.assertEqual(app.cards["moonikotin"]["runner_btn"].options["text"], "러너 중지")
        # 필터를 moonikotin 으로 해도 러너 로그가 그대로 보인다
        app._set_log_filter("moonikotin")
        self.assertIn("한글 실시간 로그", app.log_text.content)
        app._set_log_filter("전체")
        # 다시 누르면 중지
        app.toggle_runner("moonikotin")
        self.assertTrue(wait_until(
            lambda: (self.pump(), app._runner_state["moonikotin"] == "stopped" and "러너를 중지했습니다" in app.log_text.content)[1],
            timeout=8.0,
        ), (app._runner_state, app.log_text.content))
        self.assertEqual(app.cards["moonikotin"]["runner_btn"].options["text"], "러너 시작")
        self.assertFalse(app.mgr.is_runner_running("moonikotin"))
        self.assertIn("러너를 중지했습니다", app.log_text.content)

    def test_start_all_and_stop_all_buttons(self):
        app = self.app
        app._launch_chrome = lambda account: (True, f"{account} 크롬 실행 요청")
        gui_core.wait_for_ports = lambda ports, **k: {a: True for a in ports}
        app.start_all()
        self.assertTrue(app._batch_busy)
        self.assertEqual(app.top_start_btn.options["state"], "disabled")
        self.assertTrue(wait_until(
            lambda: (self.pump(), app._batch_busy is False and all(app._runner_state[a] == "running" for a in app.accounts))[1],
            timeout=8.0,
        ), (app._runner_state, app.log_text.content))
        self.assertEqual(app.top_start_btn.options["state"], "normal")
        self.assertIn("전체 시작", app.log_text.content)
        self.assertIn("moonikotin 크롬 연결 확인 (CDP 9222)", app.log_text.content)
        self.assertIn("gkwlgh20 크롬 연결 확인 (CDP 9224)", app.log_text.content)
        # 전체 시작 시 브랜드 커넥트 동기화가 자동으로 한 번 실행되어 실시간 로그에 보인다
        self.assertTrue(wait_until(
            lambda: (self.pump(), "fake brand connect done" in app.log_text.content and app.top_brand_btn.options["state"] == "normal")[1],
            timeout=8.0,
        ), app.log_text.content)
        self.assertIn("브랜드 커넥트 자동 동기화", app.log_text.content)
        self.assertEqual(app.log_text.content.count("fake brand connect start"), 1)
        self.assertTrue(wait_until(
            lambda: (self.pump(), app.log_text.content.count("args=--watch --account") >= 2 and app.log_text.content.count("fake gui runner sleeping") >= 2)[1],
            timeout=8.0,
        ), app.log_text.content)
        self.assertEqual(len(app.mgr.running_accounts()), 2)

        app.stop_all()
        self.assertEqual(app.top_stop_btn.options["state"], "disabled")
        self.assertTrue(wait_until(
            lambda: (self.pump(), app._batch_busy is False and all(app._runner_state[a] == "stopped" for a in app.accounts))[1],
            timeout=10.0,
        ), (app._runner_state, app.log_text.content))
        self.assertEqual(app.mgr.running_accounts(), [])
        self.assertEqual(app.top_stop_btn.options["state"], "normal")

    def test_start_all_auto_brand_connect_failure_keeps_runners(self):
        app = self.app
        # 브랜드 커넥트가 실패(미로그인 등 rc=1)해도 러너 시작·실행은 계속되어야 한다
        (self.root_dir / "brand_connect.py").write_text(
            "import sys\nprint('brand_connect login_required', flush=False)\nsys.exit(1)\n",
            encoding="utf-8",
        )
        app._launch_chrome = lambda account: (True, f"{account} 크롬 실행 요청")
        gui_core.wait_for_ports = lambda ports, **k: {a: True for a in ports}
        app.start_all()
        self.assertTrue(wait_until(
            lambda: (self.pump(), app._batch_busy is False and all(app._runner_state[a] == "running" for a in app.accounts))[1],
            timeout=8.0,
        ), (app._runner_state, app.log_text.content))
        self.assertTrue(wait_until(
            lambda: (self.pump(),
                     "브랜드 커넥트 자동 동기화" in app.log_text.content
                     and "블로그 러너는 그대로 계속 동작합니다" in app.log_text.content)[1],
            timeout=8.0,
        ), app.log_text.content)
        self.assertIn("brand_connect login_required", app.log_text.content)
        self.assertEqual(len(app.mgr.running_accounts()), 2)
        self.assertEqual(app.top_brand_btn.options["state"], "normal")
        app.stop_all()
        self.assertTrue(wait_until(
            lambda: (self.pump(), app._batch_busy is False and app.mgr.running_accounts() == [])[1],
            timeout=10.0,
        ), (app._runner_state, app.log_text.content))

    def test_manual_brand_connect_button_opens_chrome_and_waits_cdp(self):
        app = self.app
        calls = []

        def fake_launch(account):
            calls.append(account)
            return True, f"{account} 크롬 실행 요청"

        app._launch_chrome = fake_launch
        app.do_brand_connect()
        self.assertEqual(calls, ["moonikotin"])
        self.pump()
        self.assertIn("moonikotin 크롬 실행 요청", app.log_text.content)
        self.assertTrue(wait_until(
            lambda: (self.pump(), "fake brand connect done" in app.log_text.content)[1],
            timeout=8.0,
        ), app.log_text.content)
        self.assertIn("브랜드 커넥트 동기화", app.log_text.content)
        self.assertIn(
            "args=--wait-cdp %d --lock-wait %d" % (
                gui_core.BRAND_CONNECT_MANUAL_WAIT_CDP, gui_core.BRAND_CONNECT_AUTO_LOCK_WAIT),
            app.log_text.content,
        )

    def test_close_confirm_and_shutdown(self):
        app = self.app
        app.toggle_runner("moonikotin")
        self.assertTrue(wait_until(
            lambda: (self.pump(), app._runner_state["moonikotin"] == "running")[1], timeout=8.0,
        ))
        # 취소하면 아무것도 정리하지 않는다
        FAKE_TK["messagebox"].result = False
        self.tk_root.protocols["WM_DELETE_WINDOW"]()
        FAKE_TK["messagebox"].result = True
        self.assertTrue(app.mgr.is_runner_running("moonikotin"))
        self.assertFalse(self.tk_root.destroyed)
        # 확인하면 러너를 중지하고 창을 닫는다
        self.tk_root.protocols["WM_DELETE_WINDOW"]()
        self.assertTrue(app.mgr.running_accounts() == [])
        self.assertTrue(self.tk_root.destroyed)
        self.assertIn(app._pump_after_id, self.tk_root.after_cancelled)
        self.assertIn(app._jobs_after_id, self.tk_root.after_cancelled)

    def test_close_without_running_is_immediate(self):
        app = self.app
        self.tk_root.protocols["WM_DELETE_WINDOW"]()
        self.assertTrue(self.tk_root.destroyed)
        self.assertEqual(app.mgr.running_accounts(), [])


class YoutubeTabSmokeTests(unittest.TestCase):
    """🎬 유튜브 탭: 자동 탐색·목록·버튼·git pull→업로드 체인·중지·폴더 선택 저장."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root_dir = self.base / "naver-blog-runner"
        self.root_dir.mkdir()
        (self.root_dir / "config.json").write_text(json.dumps({
            "chrome_debug_url": "http://127.0.0.1:9222",
            "account_ports": {"moonikotin": 9222, "gkwlgh20": 9224},
            "default_blog_id": "moonikotin",
        }), encoding="utf-8")
        (self.root_dir / "runner.py").write_text(FAKE_RUNNER_SOURCE, encoding="utf-8")
        (self.root_dir / "brand_connect.py").write_text(FAKE_BRAND_CONNECT_SOURCE, encoding="utf-8")
        self.yt_dir = self.base / "youtube-uploader"
        for sub in ("pending", "done", "failed", "results"):
            (self.yt_dir / "jobs" / sub).mkdir(parents=True)
        (self.yt_dir / "youtube_runner.py").write_text(FAKE_YOUTUBE_RUNNER_SOURCE, encoding="utf-8")
        (self.yt_dir / "config.json").write_text(json.dumps({
            "chrome_debug_url": "http://127.0.0.1:9226",
            "studio_url": "https://studio.youtube.com",
            "chrome_profile_dir": str(self.base / "yt-profile"),
        }), encoding="utf-8")
        make_job(self.yt_dir / "jobs" / "pending" / "2026-12-24-ep03-mirror-guest-v2.json", {
            "id": "2026-12-24-ep03-mirror-guest-v2", "title": "거울 속 손님 EP.03",
            "visibility": "public", "expected_channel_contains": ["마음대로원하는대로"],
        }, mtime=2000)
        make_job(self.yt_dir / "jobs" / "results" / "2026-12-24-ep03-mirror-guest-v2.json", {
            "id": "2026-12-24-ep03-mirror-guest-v2", "status": "failed", "title": "거울 속 손님 EP.03",
            "channel": {"name": "마음대로원하는대로"}, "error": "UploadError: 업로드 창이 열리지 않았습니다.",
            "finishedAt": "2026-12-24T22:29:56+09:00",
        }, mtime=3000)
        make_job(self.yt_dir / "jobs" / "failed" / "old-fail.json", {"id": "old-fail"}, mtime=1000)
        make_job(self.yt_dir / "jobs" / "done" / "old-done.json", {"id": "old-done"}, mtime=1000)

        self.tk_root = FakeTk()
        self.app = gui.RunnerGuiApp(tk_root=self.tk_root, root_dir=self.root_dir, start_workers=False)
        self._orig_check_cdp = gui_core.check_cdp
        self._orig_wait_ports = gui_core.wait_for_ports
        self._orig_open_yt = gui_core.open_youtube_chrome
        self._orig_open_folder = gui_core.open_folder
        FAKE_TK["messagebox"].warnings = []

    def tearDown(self):
        gui_core.check_cdp = self._orig_check_cdp
        gui_core.wait_for_ports = self._orig_wait_ports
        gui_core.open_youtube_chrome = self._orig_open_yt
        gui_core.open_folder = self._orig_open_folder
        for app in (self.app, getattr(self, "app2", None)):
            try:
                if app is not None:
                    app.mgr.shutdown(timeout=2.0)
            except Exception:
                pass
        self.tmp.cleanup()

    def pump(self, seconds=0.0):
        end = time.time() + seconds
        while True:
            self.app._pump_events()
            if time.time() >= end:
                break
            time.sleep(0.02)

    def test_youtube_tab_auto_detected_and_lists_jobs(self):
        app = self.app
        self.assertEqual(app.yt_source, "auto")
        self.assertTrue(app._yt_exists)
        self.assertEqual(app.yt_dir, self.yt_dir)
        self.assertEqual(app.yt_port, 9226)
        # 네 번째 탭은 🎬 유튜브 (대기 1), 다섯 번째는 🛍️ 브랜드 커넥트
        self.assertEqual(len(app.notebook.tabs), 5)
        self.assertIn("🎬 유튜브 (1)", app.notebook.tabs[3][1])
        self.assertIn("🛍️ 브랜드 커넥트", app.notebook.tabs[4][1])
        self.assertEqual(app.yt_path_label.options["text"], str(self.yt_dir))
        self.assertEqual(app.yt_cdp_text.options["text"], "확인 중... (CDP 9226)")
        self.assertEqual(app.yt_counts_label.options["text"], "대기 1건 · 완료 1건 · 실패 1건")
        info = app.yt_info_label.options["text"]
        self.assertIn("최근 결과: 실패", info)
        self.assertIn("마음대로원하는대로", info)
        self.assertIn("UploadError", info)
        self.assertIn("대기 작업 (1)", app.yt_notebook.tabs[0][1])
        self.assertIn("최근 결과 (1)", app.yt_notebook.tabs[1][1])
        rows = app.yt_pending_tree.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "2026-12-24-ep03-mirror-guest-v2.json")
        self.assertEqual(rows[0][1], "거울 속 손님 EP.03")
        self.assertEqual(rows[0][2], "마음대로원하는대로")
        self.assertEqual(rows[0][3], "공개")
        self.assertEqual(app.yt_pending_tree.row_tags()[0], ("pending",))
        rrows = app.yt_results_tree.rows()
        self.assertEqual(len(rrows), 1)
        self.assertEqual(rrows[0][0], "실패")
        self.assertEqual(rrows[0][1], "마음대로원하는대로")
        self.assertEqual(rrows[0][2], "거울 속 손님 EP.03")
        self.assertEqual(rrows[0][3], "")
        self.assertIn("UploadError", rrows[0][4])
        self.assertEqual(app.yt_results_tree.row_tags()[0], ("failed",))
        # 버튼 상태
        self.assertIn("9226", app.yt_chrome_btn.options["text"])
        self.assertEqual(app.yt_chrome_btn.options["state"], "normal")
        self.assertEqual(app.yt_check_btn.options["state"], "normal")
        self.assertEqual(app.yt_upload_btn.options["state"], "normal")
        self.assertEqual(app.yt_stop_btn.options["state"], "disabled")
        self.assertEqual(app.yt_pick_btn.options["state"], "normal")
        # 기존 블로그 탭은 그대로
        self.assertIn("대기 원고 (", app.notebook.tabs[0][1])
        self.assertIn("최근 완료 (", app.notebook.tabs[1][1])
        self.assertIn("실패 (", app.notebook.tabs[2][1])
        # 로그 필터에 유튜브가 있다
        self.assertIn("유튜브", app.filter_buttons)

    def test_youtube_missing_folder_is_safe_and_pick_saves_config(self):
        other_root = self.base / "second" / "naver-blog-runner"
        other_root.mkdir(parents=True)
        (other_root / "config.json").write_text(json.dumps({
            "chrome_debug_url": "http://127.0.0.1:9222",
            "account_ports": {"moonikotin": 9222, "gkwlgh20": 9224},
            "default_blog_id": "moonikotin",
        }), encoding="utf-8")
        self.app2 = gui.RunnerGuiApp(tk_root=FakeTk(), root_dir=other_root, start_workers=False)
        app = self.app2
        self.assertFalse(app._yt_exists)
        self.assertEqual(app.yt_source, "missing")
        self.assertEqual(app.notebook.tabs[3][1], "  🎬 유튜브  ")
        self.assertIn("폴더 없음", app.yt_path_label.options["text"])
        self.assertIn("youtube-uploader 폴더가 없습니다", app.yt_info_label.options["text"])
        self.assertEqual(app.yt_pending_tree.rows()[0][1], "youtube-uploader 폴더가 없습니다 — [폴더 선택]으로 지정하세요.")
        self.assertEqual(app.yt_pending_tree.row_tags()[0], ("empty",))
        for btn in (app.yt_chrome_btn, app.yt_check_btn, app.yt_upload_btn, app.yt_open_btn, app.yt_refresh_btn):
            self.assertEqual(btn.options["state"], "disabled")
        self.assertEqual(app.yt_pick_btn.options["state"], "normal")
        self.assertEqual(app.yt_stop_btn.options["state"], "disabled")
        # 이 상태에서 버튼을 눌러도 예외 없이 안내 로그만 나온다
        app.do_yt_upload()
        app.do_yt_check()
        app.do_yt_open_chrome()
        self.assertIn("youtube-uploader 폴더가 없습니다", app.log_text.content)
        # 잘못된 폴더는 거부
        self.assertFalse(app.set_youtube_dir(other_root))
        self.assertTrue(FAKE_TK["messagebox"].warnings)
        self.assertFalse((other_root / "gui_config.json").exists())
        # [폴더 선택]으로 올바른 youtube-uploader 를 고르면 저장되고 목록이 산다
        app._ask_directory = lambda initialdir="": str(self.yt_dir)
        app.do_yt_pick_folder()
        saved = json.loads((other_root / "gui_config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["youtube_dir"], str(self.yt_dir.resolve()))
        self.assertTrue(app._yt_exists)
        self.assertEqual(app.yt_source, "saved")
        self.assertIn("🎬 유튜브 (1)", app.notebook.tabs[3][1])
        self.assertEqual(app.yt_upload_btn.options["state"], "normal")
        self.assertEqual(app.yt_pending_tree.rows()[0][0], "2026-12-24-ep03-mirror-guest-v2.json")
        self.assertIn("유튜브 폴더 설정", app.log_text.content)
        # 취소(빈 값)하면 아무것도 바뀌지 않는다
        app._ask_directory = lambda initialdir="": ""
        app.do_yt_pick_folder()
        self.assertEqual(app.yt_dir, self.yt_dir.resolve())

    def test_youtube_cdp_events_and_open_chrome_button(self):
        app = self.app
        app._emit("yt_cdp", up=True)
        self.pump()
        self.assertEqual(app.yt_cdp_text.options["text"], "실행 중 (CDP 9226)")
        app._emit("yt_cdp", up=False)
        self.pump()
        self.assertEqual(app.yt_cdp_text.options["text"], "미실행 (CDP 9226)")
        calls = []

        def fake_open(yt_dir, cfg=None, **kw):
            calls.append(str(yt_dir))
            return True, "유튜브 크롬 실행 중... (CDP 9226)"

        gui_core.open_youtube_chrome = fake_open
        gui_core.check_cdp = lambda port, **k: True
        app.do_yt_open_chrome()
        self.assertTrue(wait_until(
            lambda: (self.pump(), app._yt_cdp is True and "유튜브 크롬 실행 중" in app.log_text.content)[1],
            timeout=5.0,
        ), app.log_text.content)
        self.assertEqual(calls, [str(self.yt_dir)])
        self.assertEqual(app.yt_cdp_text.options["text"], "실행 중 (CDP 9226)")

    def test_youtube_upload_chain_git_pull_then_runner_and_stop(self):
        app = self.app
        app.do_yt_upload()
        self.assertTrue(wait_until(
            lambda: (self.pump(),
                     "fake youtube git pull ok" in app.log_text.content
                     and "fake youtube upload sleeping" in app.log_text.content)[1],
            timeout=10.0,
        ), app.log_text.content)
        content = app.log_text.content
        self.assertIn("유튜브 git pull", content)
        self.assertIn("유튜브 업로드 시작", content)
        self.assertIn("cwd=" + str(self.yt_dir), content)
        self.assertIn("args=\n", content + "\n")  # youtube_runner.py 에 추가 인자 없이
        # 결과 저장 로그 → 최근 결과 자동 새로고침
        self.assertTrue(wait_until(
            lambda: (self.pump(), app.yt_results_tree.rows() and app.yt_results_tree.rows()[0][0] == "업로드 완료")[1],
            timeout=8.0,
        ), app.yt_results_tree.rows())
        rrows = app.yt_results_tree.rows()
        self.assertEqual(rrows[0][1], "마음대로원하는대로")
        self.assertEqual(rrows[0][2], "데모 영상")
        self.assertEqual(rrows[0][3], "https://youtu.be/demo1234567")
        self.assertIn("최근 결과: 업로드 완료", app.yt_info_label.options["text"])
        self.assertIn("최근 결과 (2)", app.yt_notebook.tabs[1][1])
        # 실행 중에는 업로드 비활성 · 중지 활성
        self.assertEqual(app.yt_upload_btn.options["state"], "disabled")
        self.assertEqual(app.yt_stop_btn.options["state"], "normal")
        # 중지
        app.do_yt_stop()
        self.assertTrue(wait_until(
            lambda: (self.pump(),
                     app.yt_upload_btn.options["state"] == "normal"
                     and app.yt_stop_btn.options["state"] == "disabled"
                     and "유튜브 업로드를 중지했습니다" in app.log_text.content)[1],
            timeout=10.0,
        ), (app.yt_upload_btn.options, app.log_text.content))
        self.assertEqual(app.mgr.running_accounts(), [])
        self.assertFalse(app.mgr.active_oneshots())
        self.assertEqual(app.log_text.content.count("fake youtube upload sleeping"), 1)
        # 중지 뒤에는 git pull→업로드 체인이 다시 이어지지 않는다
        self.pump(0.3)
        self.assertEqual(app.log_text.content.count("fake youtube runner start"), 1)

    def test_youtube_check_button_runs_check(self):
        app = self.app
        gui_core.check_cdp = lambda port, **k: True
        app.do_yt_check()
        self.assertTrue(wait_until(
            lambda: (self.pump(),
                     "fake youtube check ok" in app.log_text.content
                     and "로그인/채널 확인 OK" in app.log_text.content)[1],
            timeout=8.0,
        ), app.log_text.content)
        self.assertIn("args=--check", app.log_text.content)
        self.assertIn("로그인/채널 확인", app.log_text.content)
        self.assertEqual(app.yt_upload_btn.options["state"], "normal")
        self.assertEqual(app.yt_stop_btn.options["state"], "disabled")

    def test_youtube_refresh_signature_open_folder_and_log_filter(self):
        app = self.app
        opened = []
        gui_core.open_folder = lambda path, **kw: (opened.append(str(path)) or True, f"폴더 열기: {path}")
        app.do_yt_open_folder()
        self.assertEqual(opened, [str(self.yt_dir)])
        self.assertIn("폴더 열기", app.log_text.content)
        # 서명이 그대로면 건너뛰고, 새 작업이 생기면 갱신한다
        self.assertFalse(app.refresh_youtube(force=False))
        make_job(self.yt_dir / "jobs" / "pending" / "2026-12-25-ep04-v1.json", {
            "id": "2026-12-25-ep04-v1", "title": "EP.04 붉은 신호등", "visibility": "unlisted",
            "expected_channel_contains": "방울이",
        }, mtime=5000)
        self.assertTrue(app.refresh_youtube(force=False))
        self.assertIn("🎬 유튜브 (2)", app.notebook.tabs[3][1])
        self.assertEqual(app.yt_pending_tree.rows()[0][1], "EP.04 붉은 신호등")
        self.assertEqual(app.yt_pending_tree.rows()[0][2], "방울이")
        self.assertEqual(app.yt_pending_tree.rows()[0][3], "일부공개")
        # ↻ 새로고침 버튼 동작
        app.do_yt_refresh()
        self.assertEqual(app.yt_counts_label.options["text"], "대기 2건 · 완료 1건 · 실패 1건")
        # 유튜브 로그는 유튜브 필터에서만 보인다
        app._emit("log", source=gui_core.SOURCE_YOUTUBE, text="[12:00:00] INFO    유튜브 전용 로그")
        app._emit("log", source="moonikotin", text="[12:00:01] INFO    블로그 로그")
        self.pump()
        app._set_log_filter(gui_core.SOURCE_YOUTUBE)
        self.assertIn("유튜브 전용 로그", app.log_text.content)
        self.assertNotIn("블로그 로그", app.log_text.content)
        app._set_log_filter("전체")
        self.assertIn("블로그 로그", app.log_text.content)

    def test_youtube_tab_survives_theme_toggle(self):
        app = self.app
        app.toggle_theme()
        self.assertEqual(app.theme_name, "light")
        self.assertEqual(app.yt_info_label.options["fg"], app.colors["danger"])
        self.assertEqual(app.yt_pending_tree._tags["uploaded"]["foreground"], app.colors["success"])
        app.toggle_theme()
        self.assertEqual(app.theme_name, "dark")
        self.assertEqual(app.yt_results_tree._tags["failed"]["foreground"], app.colors["danger"])


    # ---- 짤좀봐(9228) 두 번째 프로필 블록

    def test_jjaljom_profile_block_visible_and_cdp_event(self):
        app = self.app
        self.assertEqual(app.yt2_cdp_text.options["text"], "확인 중... (CDP 9228)")
        self.assertIn("9228", app.yt2_chrome_btn.options["text"])
        self.assertIn("짤좀봐", app.yt2_upload_btn.options["text"])
        self.assertEqual(app.yt2_profile_count_label.options["text"], "대기 0건")
        self.assertEqual(app.yt_profile_count_label.options["text"], "대기 1건")
        self.assertEqual(app.yt2_chrome_btn.options["state"], "normal")
        self.assertEqual(app.yt2_check_btn.options["state"], "normal")
        self.assertEqual(app.yt2_upload_btn.options["state"], "normal")
        self.assertEqual(app.yt2_stop_btn.options["state"], "disabled")
        app._emit("yt2_cdp", up=True)
        self.pump()
        self.assertEqual(app.yt2_cdp_text.options["text"], "실행 중 (CDP 9228)")
        # 기본 프로필 상태는 서로 섞이지 않는다
        self.assertEqual(app.yt_cdp_text.options["text"], "확인 중... (CDP 9226)")
        app._emit("yt2_cdp", up=False)
        self.pump()
        self.assertEqual(app.yt2_cdp_text.options["text"], "미실행 (CDP 9228)")

    def test_jjaljom_open_chrome_passes_jjaljom_profile(self):
        app = self.app
        calls = []

        def fake_open(yt_dir, cfg=None, **kw):
            calls.append(kw.get("profile"))
            return True, "유튜브 크롬(짤좀봐) 실행 중... (start_chrome_jjaljom.bat, CDP 9228)"

        gui_core.open_youtube_chrome = fake_open
        gui_core.check_cdp = lambda port, **k: True
        app.do_yt2_open_chrome()
        self.assertTrue(wait_until(
            lambda: (self.pump(), app._yt2_cdp is True and "9228" in app.log_text.content)[1],
            timeout=5.0,
        ), app.log_text.content)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["key"], "jjaljom")
        self.assertEqual(calls[0]["port"], 9228)
        self.assertEqual(app.yt2_cdp_text.options["text"], "실행 중 (CDP 9228)")

    def test_jjaljom_check_uses_profile_flag(self):
        app = self.app
        gui_core.check_cdp = lambda port, **k: True
        app.do_yt2_check()
        self.assertTrue(wait_until(
            lambda: (self.pump(),
                     "fake youtube check ok" in app.log_text.content
                     and app.yt2_check_btn.options["state"] == "normal"
                     and "로그인/채널 확인 OK" in app.log_text.content)[1],
            timeout=8.0,
        ), app.log_text.content)
        self.assertIn("args=--profile jjaljom --check", app.log_text.content)
        self.assertEqual(app.yt_upload_btn.options["state"], "normal")
        self.assertEqual(app.yt2_stop_btn.options["state"], "disabled")

    def test_jjaljom_upload_chain_uses_profile_flag_and_stop(self):
        app = self.app
        app.do_yt2_upload()
        self.assertTrue(wait_until(
            lambda: (self.pump(),
                     "fake youtube git pull ok" in app.log_text.content
                     and "fake youtube upload sleeping" in app.log_text.content)[1],
            timeout=10.0,
        ), app.log_text.content)
        content = app.log_text.content
        self.assertIn("args=--profile jjaljom", content)
        self.assertEqual(app.yt2_upload_btn.options["state"], "disabled")
        self.assertEqual(app.yt2_stop_btn.options["state"], "normal")
        # 짤좀봐 업로드 중에는 기본 프로필 업로드도 막힌다 (러너 단일 잠금)
        self.assertEqual(app.yt_upload_btn.options["state"], "disabled")
        app.do_yt2_stop()
        self.assertTrue(wait_until(
            lambda: (self.pump(),
                     app.yt2_upload_btn.options["state"] == "normal"
                     and app.yt2_stop_btn.options["state"] == "disabled"
                     and "유튜브 업로드를 중지했습니다" in app.log_text.content)[1],
            timeout=10.0,
        ), (app.yt2_upload_btn.options, app.log_text.content))
        self.assertEqual(app.yt_upload_btn.options["state"], "normal")

    def test_jjaljom_pending_counted_in_jjaljom_block(self):
        app = self.app
        make_job(self.yt_dir / "jobs" / "pending" / "2026-12-25-lightning-zigzag-30s.json", {
            "id": "2026-12-25-lightning-zigzag-30s", "title": "번개 지그재그",
            "visibility": "public", "profile": "jjaljom", "cdp_port": 9228,
            "expected_channel_contains": ["짤좀봐"],
        }, mtime=6000)
        self.assertTrue(app.refresh_youtube(force=True))
        self.assertEqual(app.yt2_profile_count_label.options["text"], "대기 1건")
        self.assertEqual(app.yt_profile_count_label.options["text"], "대기 1건")
        self.assertEqual(app.yt_counts_label.options["text"], "대기 2건 · 완료 1건 · 실패 1건")
        self.assertIn("🎬 유튜브 (2)", app.notebook.tabs[3][1])

    # ---- 하씨네 장터(9230) 세 번째 프로필 블록

    def test_hasine_profile_block_visible_and_cdp_event(self):
        app = self.app
        self.assertEqual(app.yt3_cdp_text.options["text"], "확인 중... (CDP 9230)")
        self.assertIn("9230", app.yt3_chrome_btn.options["text"])
        self.assertIn("하씨네 장터", app.yt3_chrome_btn.options["text"])
        self.assertIn("하씨네 장터", app.yt3_upload_btn.options["text"])
        self.assertEqual(app.yt3_profile_count_label.options["text"], "대기 0건")
        self.assertEqual(app.yt3_chrome_btn.options["state"], "normal")
        self.assertEqual(app.yt3_check_btn.options["state"], "normal")
        self.assertEqual(app.yt3_upload_btn.options["state"], "normal")
        self.assertEqual(app.yt3_stop_btn.options["state"], "disabled")
        self.assertEqual(app.yt3_info_label.options["text"].startswith("하씨네 장터 최근 결과: 없음"), True)
        app._emit("yt3_cdp", up=True)
        self.pump()
        self.assertEqual(app.yt3_cdp_text.options["text"], "실행 중 (CDP 9230)")
        # 다른 프로필 상태는 서로 섞이지 않는다
        self.assertEqual(app.yt_cdp_text.options["text"], "확인 중... (CDP 9226)")
        self.assertEqual(app.yt2_cdp_text.options["text"], "확인 중... (CDP 9228)")
        app._emit("yt3_cdp", up=False)
        self.pump()
        self.assertEqual(app.yt3_cdp_text.options["text"], "미실행 (CDP 9230)")

    def test_hasine_open_chrome_passes_hasine_profile(self):
        app = self.app
        calls = []

        def fake_open(yt_dir, cfg=None, **kw):
            calls.append(kw.get("profile"))
            return True, "유튜브 크롬(하씨네 장터) 실행 중... (start_chrome_hasine.bat, CDP 9230)"

        gui_core.open_youtube_chrome = fake_open
        gui_core.check_cdp = lambda port, **k: True
        app.do_yt3_open_chrome()
        self.assertTrue(wait_until(
            lambda: (self.pump(), app._yt3_cdp is True and "9230" in app.log_text.content)[1],
            timeout=5.0,
        ), app.log_text.content)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["key"], "hasine")
        self.assertEqual(calls[0]["port"], 9230)
        self.assertEqual(app.yt3_cdp_text.options["text"], "실행 중 (CDP 9230)")
        self.assertIn("[유튜브·하씨네 장터]", app.log_text.content)

    def test_hasine_check_uses_profile_flag(self):
        app = self.app
        gui_core.check_cdp = lambda port, **k: True
        app.do_yt3_check()
        self.assertTrue(wait_until(
            lambda: (self.pump(),
                     "fake youtube check ok" in app.log_text.content
                     and app.yt3_check_btn.options["state"] == "normal"
                     and "로그인/채널 확인 OK" in app.log_text.content)[1],
            timeout=8.0,
        ), app.log_text.content)
        self.assertIn("args=--profile hasine --check", app.log_text.content)
        self.assertEqual(app.yt_upload_btn.options["state"], "normal")
        self.assertEqual(app.yt3_stop_btn.options["state"], "disabled")

    def test_hasine_upload_chain_uses_profile_flag_and_stop(self):
        app = self.app
        app.do_yt3_upload()
        self.assertTrue(wait_until(
            lambda: (self.pump(),
                     "fake youtube git pull ok" in app.log_text.content
                     and "fake youtube upload sleeping" in app.log_text.content)[1],
            timeout=10.0,
        ), app.log_text.content)
        content = app.log_text.content
        self.assertIn("args=--profile hasine", content)
        self.assertEqual(app.yt3_upload_btn.options["state"], "disabled")
        self.assertEqual(app.yt3_stop_btn.options["state"], "normal")
        # 하씨네 장터 업로드 중에는 다른 프로필 업로드도 막힌다 (러너 단일 잠금)
        self.assertEqual(app.yt_upload_btn.options["state"], "disabled")
        self.assertEqual(app.yt2_upload_btn.options["state"], "disabled")
        app.do_yt3_stop()
        self.assertTrue(wait_until(
            lambda: (self.pump(),
                     app.yt3_upload_btn.options["state"] == "normal"
                     and app.yt3_stop_btn.options["state"] == "disabled"
                     and "유튜브 업로드를 중지했습니다" in app.log_text.content)[1],
            timeout=10.0,
        ), (app.yt3_upload_btn.options, app.log_text.content))
        self.assertEqual(app.yt_upload_btn.options["state"], "normal")
        self.assertEqual(app.yt2_upload_btn.options["state"], "normal")

    def test_hasine_pending_counted_in_hasine_block(self):
        app = self.app
        make_job(self.yt_dir / "jobs" / "pending" / "2026-12-28-pepper-storage-45s-v2.json", {
            "id": "2026-12-28-pepper-storage-45s-v2", "title": "고춧가루 냉동보관 괜찮을까?",
            "visibility": "public", "profile": "hasine", "cdp_port": 9230,
            "expected_channel_contains": ["하씨네"],
        }, mtime=7000)
        self.assertTrue(app.refresh_youtube(force=True))
        self.assertEqual(app.yt3_profile_count_label.options["text"], "대기 1건")
        self.assertEqual(app.yt_profile_count_label.options["text"], "대기 1건")
        self.assertEqual(app.yt2_profile_count_label.options["text"], "대기 0건")
        self.assertEqual(app.yt_counts_label.options["text"], "대기 2건 · 완료 1건 · 실패 1건")
        self.assertIn("🎬 유튜브 (2)", app.notebook.tabs[3][1])


class BrandConnectTabTests(unittest.TestCase):
    """🛍️ 브랜드 커넥트 탭: 키워드 입력 · [🔍 키워드 검색] · 결과 표 · 기존 동기화 버튼 유지."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root_dir = Path(self.tmp.name)
        (self.root_dir / "config.json").write_text(json.dumps({
            "chrome_debug_url": "http://127.0.0.1:9222",
            "account_ports": {"moonikotin": 9222, "gkwlgh20": 9224},
            "account_profiles": {"moonikotin": str(self.root_dir / "p1"), "gkwlgh20": str(self.root_dir / "p2")},
            "default_blog_id": "moonikotin",
            "brand_connect_accounts": ["moonikotin"],
        }), encoding="utf-8")
        (self.root_dir / "runner.py").write_text(FAKE_RUNNER_SOURCE, encoding="utf-8")
        (self.root_dir / "brand_connect.py").write_text(FAKE_BRAND_CONNECT_SOURCE, encoding="utf-8")
        (self.root_dir / "search_bc.py").write_text(FAKE_SEARCH_BC_SOURCE, encoding="utf-8")
        self.tk_root = FakeTk()
        self.app = gui.RunnerGuiApp(tk_root=self.tk_root, root_dir=self.root_dir, start_workers=False)

    def tearDown(self):
        try:
            self.app.mgr.shutdown(timeout=2.0)
        except Exception:
            pass
        self.tmp.cleanup()

    def pump(self, seconds=0.0):
        end = time.time() + seconds
        while True:
            self.app._pump_events()
            if time.time() >= end:
                break
            time.sleep(0.02)

    def test_tab_exists_with_default_keywords_and_buttons(self):
        app = self.app
        self.assertEqual(len(app.notebook.tabs), 5)
        self.assertIn("🛍️ 브랜드 커넥트", app.notebook.tabs[4][1])
        self.assertEqual(app.bc_query_var.get(), "채칼가위, 5중날 채칼가위, 해피콜 채칼가위")
        self.assertEqual(app.bc_search_btn.options["text"], "🔍 키워드 검색")
        self.assertEqual(app.bc_search_btn.options["state"], "normal")
        # 기존 브랜드 커넥트 동기화 버튼은 상단 바·탭에 그대로 있고 brand_connect.py 를 부른다
        self.assertEqual(app.bc_sync_btn.options["command"], app.do_brand_connect)
        self.assertIn("브랜드 커넥트 동기화", app.top_brand_btn.options["text"])
        # 결과 파일이 없으면 안내 행만 보여준다
        self.assertIn("아직 키워드 검색 결과가 없습니다", app.bc_status_label.options["text"])
        self.assertEqual(len(app.bc_tree.rows()), 1)
        self.assertEqual(app.bc_tree.row_tags()[0], ("empty",))

    def test_refresh_reads_report_and_formats_rows(self):
        app = self.app
        report = {
            "schema_version": 1, "updated_at_label": "2026-12-28 21:05", "account": "moonikotin",
            "space_id": "1018265485397984", "status": "ok", "message": "",
            "queries": ["채칼가위", "해피콜 채칼가위"],
            "results": {
                "채칼가위": {"query": "채칼가위", "status": "ok", "count": 2, "error": "", "items": [
                    {"rank": 1, "name": "5중날 만능 채칼가위", "store": "와이에스씨티", "price": 11900,
                     "commission_rate": 10.0, "commission_extra": "추가 3%", "expected_revenue": 1190},
                    {"rank": 2, "name": "이지쿠킹 채칼가위", "store": "이지쿠킹", "price": None,
                     "commission_rate": None, "commission_extra": "", "expected_revenue": None},
                ]},
                "해피콜 채칼가위": {"query": "해피콜 채칼가위", "status": "login_required", "count": 0, "error": "로그인 필요", "items": []},
            },
        }
        out = self.root_dir / "reports" / "brand_connect_search.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(app.refresh_brand_search(force=True))
        status = app.bc_status_label.options["text"]
        self.assertIn("최근 검색 2026-12-28 21:05", status)
        self.assertIn("총 2개 상품", status)
        self.assertIn("채칼가위 2개", status)
        self.assertIn("해피콜 채칼가위 로그인 필요", status)
        rows = app.bc_tree.rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], ("1", "채칼가위", "5중날 만능 채칼가위", "와이에스씨티", "11,900원", "10% (추가 3%)", "1,190원"))
        self.assertEqual(rows[1], ("2", "채칼가위", "이지쿠킹 채칼가위", "이지쿠킹", "-", "-", "-"))
        self.assertEqual(app.bc_tree.row_tags()[0], ("done",))
        # 같은 파일이면 force 없이는 다시 읽지 않는다
        self.assertFalse(app.refresh_brand_search(force=False))

    def test_keyword_search_runs_search_bc_in_background_and_updates_table(self):
        app = self.app
        launched = []

        def fake_launch(account):
            launched.append(account)
            return True, f"{account} 크롬 실행 중... (CDP {app.ports[account]})"

        app._launch_chrome = fake_launch
        app.do_brand_search()
        self.assertEqual(launched, ["moonikotin"])
        self.assertTrue(wait_until(
            lambda: (self.pump(),
                     "fake search_bc done" in app.log_text.content
                     and app.bc_search_btn.options["state"] == "normal")[1],
            timeout=10.0,
        ), app.log_text.content)
        content = app.log_text.content
        self.assertIn("브랜드 커넥트 키워드 검색 시작 — 채칼가위, 5중날 채칼가위, 해피콜 채칼가위", content)
        self.assertIn("args=--queries 채칼가위,5중날 채칼가위,해피콜 채칼가위", content)
        self.assertIn("--limit 15", content)
        self.assertIn("--account moonikotin", content)
        self.assertIn("--wait-cdp 60", content)
        self.assertIn("--lock-wait 300", content)
        self.assertIn("브랜드 커넥트 키워드 검색 완료 — 3개 상품", content)
        # 결과 JSON 을 바로 읽어 표를 채운다
        rows = app.bc_tree.rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0][1:6], ("채칼가위", "해피콜 뉴그립 채칼가위", "해피콜", "12,800원", "8%"))
        self.assertEqual(rows[0][6], "1,024원")
        self.assertIn("채칼가위 1개", app.bc_status_label.options["text"])
        self.assertIn("총 3개 상품", app.bc_status_label.options["text"])

    def test_custom_keywords_and_empty_fallback(self):
        app = self.app
        app._launch_chrome = lambda account: (True, "크롬 실행")
        app.bc_query_var.set("사과, 배 , 사과")
        app.do_brand_search()
        self.assertTrue(wait_until(
            lambda: (self.pump(),
                     "fake search_bc done" in app.log_text.content
                     and len(app.bc_tree.rows()) == 2
                     and app.bc_search_btn.options["state"] == "normal")[1],
            timeout=10.0,
        ), (app.log_text.content, app.bc_tree.rows()))
        self.assertIn("args=--queries 사과,배 ", app.log_text.content + " ")
        self.assertEqual(len(app.bc_tree.rows()), 2)
        self.assertTrue(wait_until(
            lambda: (self.pump(), app.bc_search_btn.options["state"] == "normal")[1], timeout=8.0,
        ))
        # 비우고 누르면 기본 키워드로 검색하고 경고 로그를 남긴다
        app.bc_query_var.set("   ")
        app.do_brand_search()
        self.assertTrue(wait_until(
            lambda: (self.pump(), app.log_text.content.count("fake search_bc done") >= 2)[1], timeout=10.0,
        ), app.log_text.content)
        self.assertIn("검색 키워드가 비어 있어 기본 키워드로 검색합니다", app.log_text.content)

    def test_brand_search_busy_and_exit_codes(self):
        app = self.app
        app._emit("oneshot", key="brand_search", running=True, rc=None)
        self.pump()
        self.assertEqual(app.bc_search_btn.options["state"], "disabled")
        # 이미 진행 중이면 다시 시작하지 않고 안내만 남긴다
        app.do_brand_search()
        self.assertIn("키워드 검색이 이미 진행 중입니다", app.log_text.content)
        app._emit("oneshot", key="brand_search", running=False, rc=3)
        self.pump()
        self.assertEqual(app.bc_search_btn.options["state"], "normal")
        self.assertIn("키워드 검색을 건너뛰었습니다", app.log_text.content)
        app._emit("oneshot", key="brand_search", running=False, rc=1)
        self.pump()
        self.assertIn("키워드 검색이 완료되지 않았습니다", app.log_text.content)


if __name__ == "__main__":
    unittest.main(verbosity=2)
