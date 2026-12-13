#!/usr/bin/env bash
# 네이버 블로그 러너용 크롬 실행 (원격 디버깅 포트 9222) — Mac / Linux
set -u

PORT="${PORT:-9222}"
PROFILE="${PROFILE:-$HOME/.naver-blog-runner/chrome-profile}"

find_chrome() {
  for c in \
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
    "/Applications/Chromium.app/Contents/MacOS/Chromium" \
    "$(command -v google-chrome 2>/dev/null || true)" \
    "$(command -v google-chrome-stable 2>/dev/null || true)" \
    "$(command -v chromium 2>/dev/null || true)" \
    "$(command -v chromium-browser 2>/dev/null || true)"
  do
    if [ -n "${c:-}" ] && [ -x "$c" ]; then echo "$c"; return 0; fi
  done
  return 1
}

CHROME="$(find_chrome)" || {
  echo "[오류] 크롬을 찾지 못했습니다. 설치 후 다시 실행해 주세요."
  exit 1
}

if curl -s --max-time 2 "http://127.0.0.1:${PORT}/json/version" >/dev/null 2>&1; then
  echo "이미 디버깅 모드 크롬이 실행 중입니다. (포트 ${PORT})"
  exit 0
fi

mkdir -p "$PROFILE"
echo "크롬을 디버깅 모드로 실행합니다. (포트 ${PORT}, 프로필 ${PROFILE})"
"$CHROME" \
  --remote-debugging-port="${PORT}" \
  --user-data-dir="${PROFILE}" \
  --no-first-run --no-default-browser-check \
  https://blog.naver.com >/dev/null 2>&1 &
echo "열린 크롬 창에서 네이버에 로그인한 뒤, 다른 터미널에서 python runner.py 를 실행하세요."
