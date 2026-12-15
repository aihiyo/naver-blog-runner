#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""표 블록 로직을 브라우저 없이 mock 으로 돌려 보는 임시 점검 스크립트.

runner.py 의 insert_table / _fill_table / write_blocks 흐름이
- 표 칸에만 글자를 넣고
- 표 밖으로 나온 뒤에만 다음 본문을 쓰고
- 탈출 실패 시 저장하지 않고 멈추는지
확인한다.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runner


class FakeEl:
    def __init__(self, name, frame=None):
        self.name = name
        self.frame = frame
        self.text = ""
        self.visible = True

    def is_visible(self):
        return self.visible

    def inner_text(self):
        return self.text

    def text_content(self):
        return self.text

    def click(self, timeout=None):
        if self.frame is not None and self.name == "table-button":
            self.frame.add_table()
        if self.frame is not None and self.name.startswith("cell"):
            self.frame.focus_cell = self

    def evaluate(self, js, arg=None):
        if arg is None and "click" in js:
            self.click()
            return True
        # CARET_IN_JS(셀 안에 커서) 는 클릭했으면 True 로 본다
        if arg is None:
            return self is self.frame.focus_cell if self.frame else False
        return True

    def bounding_box(self):
        return {"x": 0, "y": 0, "width": 100, "height": 20}

    def scroll_into_view_if_needed(self, timeout=None):
        pass

    def query_selector(self, sel):
        return None

    def query_selector_all(self, sel):
        return []


class FakeRow:
    def __init__(self, frame, idx):
        self.frame = frame
        self.idx = idx
        self.cells = [FakeEl(f"cell{idx}-{c}", frame) for c in range(3)]

    def query_selector_all(self, sel):
        return self.cells


class FakeTable(FakeEl):
    def __init__(self, frame):
        super().__init__("table", frame)
        self.rows = [FakeRow(frame, r) for r in range(3)]

    def query_selector_all(self, sel):
        if sel == "tr":
            return self.rows
        return []

    def add_rows(self, n=1):
        for _ in range(n):
            self.rows.append(FakeRow(self.frame, len(self.rows)))


class FakeKeyboard:
    def __init__(self, frame):
        self.frame = frame

    def press(self, key):
        self.frame.keys.append(key)
        if key == "Tab" and self.frame.focus_cell is not None:
            # 마지막 칸에서 Tab → 행 추가 (네이버 표 동작)
            if self.frame.table is not None and self.frame.focus_cell is self.frame.table.rows[-1].cells[-1]:
                self.frame.table.add_rows(1)

    def insert_text(self, text):
        if self.frame.focus_cell is not None:
            self.frame.focus_cell.text += text
        else:
            self.frame.body_text.append(text)

    def type(self, text, delay=None):
        self.insert_text(text)


class FakeMouse:
    def click(self, *a, **k):
        pass


class FakePage:
    def __init__(self):
        self.keyboard = None
        self.mouse = FakeMouse()

    def on(self, *a, **k):
        pass


class FakeFrame:
    def __init__(self):
        self.table = None
        self.keys = []
        self.body_text = []
        self.focus_cell = None
        self.page = FakePage()
        self.page.keyboard = FakeKeyboard(self)

    def add_table(self):
        self.table = FakeTable(self)

    def query_selector_all(self, sel):
        if sel == runner.TABLE_SELECTOR:
            return [self.table] if self.table else []
        if sel in runner.TABLE_BUTTON_SELECTORS:
            if self.table is None:
                el = FakeEl("table-button", self)
                return [el]
            return []
        return []

    def query_selector(self, sel):
        return None

    def evaluate(self, js, arg=None):
        return {"ok": True, "inText": True, "inTable": False, "inQuote": False, "tag": "P", "text": ""}

    def evaluate_handle(self, js):
        class H:
            def as_element(self_inner):
                return None
        return H()

    def get_by_role(self, *a, **k):
        class L:
            def count(self_inner):
                return 0
        return L()

    def get_by_text(self, *a, **k):
        class L:
            def count(self_inner):
                return 0
        return L()

    def frame_element(self):
        return FakeEl("frame", self)


def make_writer(frame, escape_ok=True):
    w = runner.NaverWriter.__new__(runner.NaverWriter)
    w.page = frame.page
    w.cfg = {}
    w.typed = 0.02
    w.gap = 0.05
    w._wait = lambda ms: None

    def fake_escape(f, el):
        if escape_ok:
            f.focus_cell = None  # 탈출 성공 → 커서가 본문 문단으로 나감
        return escape_ok

    w._escape_after_element = fake_escape
    return w


rows = [
    ["단계", "일 최저기온", "그때 할 일"],
    ["관심", "영하 5도보다 높음", "보온재와 뚜껑 틈 점검"],
    ["주의", "영하 5~10도", "드러난 수도관 보온 다시 감기"],
    ["경계", "영하 10~15도 이틀", "장기 외출 때 물 조금 흘리기"],
    ["심각", "영하 15도 아래 이틀", "짧은 외출에도 물 흘리기"],
]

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


print("표 5행(기본 3행 표에서 행 추가) 채우기")
frame = FakeFrame()
w = make_writer(frame)
warnings = []
result = w.insert_table(frame, rows, warnings)
check("insert_table 성공", result is True)
check("표가 5행이 됨 (Tab 으로 2행 추가)", frame.table is not None and len(frame.table.rows) == 5, len(frame.table.rows) if frame.table else None)
grid = [[c.text for c in r.cells] for r in frame.table.rows]
check("칸 내용이 원고와 같음", grid == rows, grid)
check("본문으로 새어 나간 글자 없음", frame.body_text == [], frame.body_text)
check("경고 없음", warnings == [], warnings)

print("표 밖 탈출 실패 시")
frame2 = FakeFrame()
w2 = make_writer(frame2, escape_ok=False)
warnings2 = []
try:
    w2.insert_table(frame2, rows, warnings2)
    check("탈출 실패면 ComponentEscapeError", False)
except runner.ComponentEscapeError as exc:
    check("탈출 실패면 ComponentEscapeError", True)
    check("안내 문구가 임시저장 중단을 설명", "임시저장하지 않습니다" in str(exc))

print("3행까지만 채워지고 남은 행은 문장으로")
frame3 = FakeFrame()
w3 = make_writer(frame3)
w3._add_table_row = lambda f, t: False
warnings3 = []
res3 = w3.insert_table(frame3, rows, warnings3)
check("insert_table 성공 처리", res3 is True)
joined3 = " ".join(frame3.body_text)
check("남은 3행을 본문 문장으로 넣음", "경계" in joined3 and "심각" in joined3, frame3.body_text)
check("남은 행은 표 칸이 아니라 본문으로", all(c.text == "" for r in frame3.table.rows[3:] for c in r.cells) if len(frame3.table.rows) > 3 else True)
check("행 추가 실패 경고", any("행을 추가하지 못해" in x for x in warnings3), warnings3)

print("앞 블록에서 커서가 안 빠져나오면 다음 블록을 쓰지 않음")
frame4 = FakeFrame()
w4 = make_writer(frame4)
w4._focus_body = lambda f: None
w4._ensure_caret_free = lambda f: False
blocks = runner.normalize_blocks({"body": [{"type": "p", "text": "앞 문단"}, {"type": "table", "rows": rows}]})
try:
    w4.write_blocks(frame4, blocks)
    check("본문 작성 중단", False)
except runner.ComponentEscapeError:
    check("본문 작성 중단", True)
check("중단 전까지 표를 건드리지 않음", frame4.table is None)

print(f"\n통과 {ok} / 실패 {fail}")
sys.exit(1 if fail else 0)
