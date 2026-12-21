# -*- coding: utf-8 -*-
"""콘솔 창 없이 네이버 블로그 러너 GUI 실행 (Windows pythonw 용 런처)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from naver_blog_gui import main

if __name__ == "__main__":
    raise SystemExit(main())
