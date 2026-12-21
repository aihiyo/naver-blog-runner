#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
바탕화면에 '네이버 블로그 러너' 바로가기(.lnk)를 만든다.

- 바탕화면_바로가기_만들기.bat 이 이 파일을 실행한다.
- 바로가기 대상: pythonw.exe "naver_blog_gui.pyw" (작업 폴더 = 이 저장소 폴더)
- Windows PowerShell 의 WScript.Shell COM 으로 .lnk 를 만든다 (별도 패키지 설치 불필요).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gui_core


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    root = Path(__file__).resolve().parent
    ok, message = gui_core.create_desktop_shortcut(root)
    print(("[OK] " if ok else "[ERROR] ") + message)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
