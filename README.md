# naver-blog-runner

미니 PC의 **이미 로그인된 크롬**에 붙어서, 저장소에 올라온 작업 JSON을 네이버 블로그에
임시저장하거나 발행하는 러너입니다.

- 네이버 로그인·캡차를 이 프로그램이 다시 뚫지 않습니다. 미니 PC 크롬에 남아 있는 세션을 그대로 씁니다.
- 기본 동작은 **임시저장**입니다. 작업 JSON에 `"mode": "publish"`라고 적어야 실제 발행됩니다.
- 처리 결과는 `jobs/results/`에 JSON으로 남고, 작업 파일은 `jobs/done/`으로 옮겨집니다.

---

## 미니 PC에서 3단계

### ① 받아서 설치

```bat
git clone https://github.com/aihiyo/naver-blog-runner.git
cd naver-blog-runner
python -m pip install -r requirements.txt
```

> 비공개 저장소라 처음 clone 할 때 GitHub 로그인 창이 한 번 뜹니다.
> `gh`를 쓴다면 `gh auth login` 후 `gh auth setup-git`을 먼저 해두면 편합니다.
> 파이썬은 3.10 이상이면 됩니다.

### ② 크롬을 디버깅 모드로 켜기

`start_chrome.bat`을 더블클릭하세요. 전용 프로필(`%LOCALAPPDATA%\NaverBlogRunner\chrome-profile`)로
크롬이 열리고, **이 창에서 blog.naver.com에 로그인**해 두면 다음부터는 그대로 유지됩니다.

- 로그인은 딱 한 번입니다.
- 러너를 쓰는 동안 이 크롬 창은 닫지 마세요. (닫으면 연결이 끊깁니다)
- 평소 쓰는 크롬과 프로필이 분리되어 있어서 즐겨찾기·확장 프로그램은 따로입니다.

Mac / Linux 는 `start_chrome.sh` 를 쓰세요.

```bash
chmod +x start_chrome.sh && ./start_chrome.sh
```

> GitHub 없이 USB로 옮길 때: 이 폴더를 통째로 복사해도 그대로 동작합니다.
> `naver-blog-runner.bundle` 파일이 있으면 `git clone naver-blog-runner.bundle naver-blog-runner` 로 기록까지 함께 받을 수 있습니다.

### ③ 실행

```bat
python runner.py --check    :: 연결·로그인 확인 (처음 한 번)
python runner.py            :: 대기 작업 한 번 처리
python runner.py --watch    :: 새 작업이 올라올 때까지 계속 대기
```

`--check`에서 `✅ 크롬 연결과 네이버 로그인이 정상입니다`가 나오면 준비 끝입니다.

### ④ 계정 2개를 동시에 돌리기 (moonikotin + gkwlgh20)

러너를 계정별로 두 개 켜둘 수 있습니다. 창도 터미널도 따로 열립니다.

| 파일 | 하는 일 | 크롬 |
| --- | --- | --- |
| `start_chrome_moonikotin.bat` | `moonikotin`용 크롬 (포트 **9222**) | `%LOCALAPPDATA%\NaverBlogRunner\chrome-profile` (기존 로그인 세션 그대로) |
| `start_chrome_gkwlgh20.bat` | `gkwlgh20`용 크롬 (포트 **9224**) | `%LOCALAPPDATA%\NaverBlogRunner\chrome-profile-gkwlgh20` (새 프로필) |
| `start_all.bat` | 위 4개를 한 번에 + 브랜드 커넥트 동기화 1회 자동 (크롬 2 + 동기화 1 + 러너 2를 최소화 실행) | 9222 · 9224 |
| `run_moonikotin.bat` | `python runner.py --watch --account moonikotin` | 9222 |
| `run_gkwlgh20.bat` | `python runner.py --watch --account gkwlgh20` | 9224 |

**처음 한 번만**: `start_chrome_gkwlgh20.bat`을 더블릴릭해서 열린 크롬 창에서 **`gkwlgh20` 네이버 계정으로 로그인**해 두세요. 새 프로필이라 세션이 비어 있습니다(그 뒤로는 유지).

**평소 순서**: ① `start_chrome_moonikotin.bat` → ② `start_chrome_gkwlgh20.bat` → ③ `run_moonikotin.bat` → ④ `run_gkwlgh20.bat`. 크롬 창 두 개는 닫지 마세요.
→ 이 4단계는 `start_all.bat` 하나로 줄였습니다. 아래 ⑤를 보세요.

### ⑤ 한 번에 켜기 — `start_all.bat` (권장)

평소에는 **`start_all.bat` 하나만 더블클릭**하면 끝입니다. 이 파일이 순서대로:

1. `start_chrome_moonikotin.bat` → `moonikotin` 크롬(포트 9222)
2. `start_chrome_gkwlgh20.bat` → `gkwlgh20` 크롬(포트 9224)
3. 크롬 디버깅 포트가 열릴 때까지 6초 대기
4. `start /min "NaverBlogRunner - BrandConnect" cmd /c "sync_brand_connect.bat" --auto` → **브랜드 커넥트 동기화를 한 번 자동 실행**(최소화 창, 끝나면 스스로 닫힘 · `reports/brand_connect.json` 갱신 후 git push, 크롬 CDP 가 열릴 때까지 최대 60초 · 러너가 글 쓰는 중이면 끝날 때까지 기다렸다 실행)
5. `start /min "NaverBlogRunner - moonikotin" cmd /c run_moonikotin.bat` → **최소화된 채** 백그라운드 실행
6. `start /min "NaverBlogRunner - gkwlgh20" cmd /c run_gkwlgh20.bat` → 마찬가지

- 검은 DOS 창 2개는 화면에 뜨지 않고 **작업표시줄에 최소화된 채** 남습니다. **닫지 마세요** — 닫으면 그 계정 대기열 처리가 멈춥니다.
- 브랜드 커넥트 자동 동기화는 시작할 때 한 번만 돕니다. 실패(미로그인·네트워크 오류 등)하거나 러너가 글 쓰는 중이라 건너뛰어도 **러너 시작과 원고 작성은 그대로 계속됩니다**. 다시 하려면 `sync_brand_connect.bat` 더블클릭.
- 크롬 창 2개도 닫지 마세요. 로그인 세션이 유지되어야 러너가 붙습니다.
- 러너 창을 다시 화면에 올리고 싶으면 작업표시줄의 `NaverBlogRunner - moonikotin` / `NaverBlogRunner - gkwlgh20`을 클릭하면 됩니다.
- 러너 창 없이 상태를 보려면 폰의 **피클 앱 → 📌 피클 컨트롤 보드 → 📝 블로그 발행 탭**에서 계정별 대기/초안/실패/완료와 원고 미리보기를 보세요.
- 재부팅 뒤에도 `start_all.bat` 한 번만 더블클릭하면 4개가 모두 다시 뜹니다. (PC 시작 시 자동 실행을 원하면 `start_all.bat` 바로가기를 `shell:startup` 폴더에 넣어두면 됩니다)
- `start_all.bat`은 **순수 ASCII + CRLF**로 저장되어 있습니다. 메모장으로 열어 고칠 때는 인코딩을 ANSI/ASCII로, 줄바꿈을 그대로 두세요.

`--account`를 주면 그 계정 작업만 골라서 처리하고 다른 계정 작업 파일은 읽지도 옮기지도 않습니다.
- 크롬은 `config.json`의 `account_ports[계정]` 포트로 붙습니다 (`moonikotin` 9222 · `pksrh` 9223 · `gkwlgh20` 9224, 없으면 `chrome_debug_url`).
- 크롬을 직접 띄워야 할 때는 `account_profiles[계정]` 프로필을 씁니다.
- 두 러너가 동시에 돌아도 git `pull`·`add`·`commit`·`push`가 겹치지 않도록 `.runner_git.lock` 파일 잠금으로 줄을 세웁니다(5분 넘은 잠금 파일은 자동 회수).
- 로그는 `logs/runner.log` 하나에 쓰지만 줄 앞에 `[moonikotin]` / `[gkwlgh20]`이 붙습니다.

### ⑥ 같은 계정 두 번 실행 금지 · 한 번에 한 편씩 (`runner.py`)

| 잠금 | 파일 | 막는 일 |
| --- | --- | --- |
| 계정 단일 인스턴스 | `logs/.runner_{계정}.lock` | 같은 계정 러너가 두 개 떠서 **같은 크롬에 동시에 타이핑**하는 사고. 두 번째 프로세스는 경고만 남기고 **종료 코드 3**으로 즉시 끝납니다(글자가 엇갈려 섞이는 사고의 원인). |
| 전역 쓰기 순서 | `logs/.runner_write.lock` | 계정이 달라도 **에디터 작성·쇼핑커넥트 링크 발급이 겹치는 일**. 한 계정이 임시저장/발행을 끝낼 때까지 다른 계정 러너는 기다렸다가 이어서 씁니다. 한 편 끝나면 5초 비켜 줘서(`write_lock_yield_seconds`) 다른 계정이 다음 차례를 잡습니다. |

- 잠금 파일에는 `PID + 프로세스 시작 지문 + 시각`이 적히고, 잡기 전에 그 PID가 살아 있는지 봅니다. 죽었거나 PID가 다른 프로세스로 재사용됐으면 남은 잠금으로 보고 회수합니다.
  - Windows에서는 `os.kill(pid, 0)`이 프로세스를 종료시킬 수 있어 `ctypes`(OpenProcess + GetExitCodeProcess / GetProcessTimes)로 확인합니다. Linux는 `/proc/{pid}` 를 봅니다.
- 쓰기 잠금을 잡고 있는 동안 20초마다 파일 시각을 갱신(heartbeat)합니다. 주인이 살아 있는데 오래 갱신이 없으면 `WARN`만 남기고 계속 기다립니다 — 이중 입력을 막는 쪽이 우선이라 남의 잠금을 빼앗지 않습니다. 30분을 기다려도 못 잡으면 그 주기는 건너뛰고 작업은 `jobs/pending/`에 그대로 둡니다.
- `--account` 없이 도는 `run.bat`은 `.runner_all.lock`을 잡으며, **계정 러너와 서로 배타적**입니다(둘 다 돌면 같은 작업을 두 번 처리하므로).
- `--list`·`--dry-run`은 브라우저를 만지지 않으므로 잠금 없이 실행됩니다.
- `run_*.bat`은 종료 코드 3을 따로 받아 "이미 러너가 실행 중" 안내만 남기고 창을 닫습니다(크롬을 새로 띄우지 않습니다).

> 기존 `run.bat`은 계정 구분 없이 `jobs/pending/` 전체를 처리합니다. 계정 2개를 같이 돌릴 때는 `run.bat` 대신 위 `run_*.bat` 두 개를 쓰세요.

### ⑦ 브랜드 커넥트 실적·추천 상품 조회 — `sync_brand_connect.bat` (시작 시 자동 + 수동)

`start_all.bat`이나 GUI의 **[▶ 전체 시작]** 을 누르면 브랜드 커넥트 동기화가 **자동으로 한 번** 돌아
`reports/brand_connect.json`을 갱신하고 커밋·푸시합니다. 수동으로 최신화하려면 **`sync_brand_connect.bat`을 더블클릭**하세요(또는 GUI의 **[🛍️ 브랜드 커넥트 동기화]**).
`moonikotin` 크롬(9222)이 꺼져 있으면 `sync_brand_connect.bat`이 먼저 크롬 창을 띄우고, CDP 포트가 열릴 때까지 최대 60초 기다린 뒤 이미 로그인된 그 크롬에 붙어 브랜드 커넥트를 읽어 옵니다. GUI 버튼도 크롬을 먼저 띄우고 60초까지 기다립니다.
만약 60초 안에도 CDP 가 열리지 않으면 `[moonikotin] 크롬 CDP 가 60초 안에 열리지 않았습니다 … start_all.bat(또는 start_chrome_moonikotin.bat)…` 안내가 나옵니다.

- **락 안전장치**: 브랜드 커넥트는 러너와 같은 크롬(9222)을 새 탭으로 함께 씁니다. 러너가 에디터에 글을 쓰는 동안(`logs/.runner_write.lock` 보유 중)에는 같은 전역 쓰기 잠금을 존중해 **작성이 끝난 뒤에** 조회합니다(`--lock-wait`, 기본 300초). 그 안에 못 잡으면 조회를 건너뛰고 종료 코드 `3` 으로 끝나며(기존 보고서는 그대로), 러너는 영향을 받지 않습니다. git 커밋·푸시는 `.runner_git.lock`으로 직렬화되고, 원격이 앞서 거부되면 `pull --rebase` 후 한 번 다시 push합니다.
- 실패(미로그인 `login_required` · CDP 연결 실패 · 네트워크 오류)해도 종료 코드만 0이 아니게 남고 **블로그 원고 작성 러너는 계속 동작**합니다.
- `--auto` 로 실행하면 `pause` 없이 끝나고 `--wait-cdp 60 --lock-wait 300`이 붙습니다(`start_all.bat`이 이 방식으로 한 번 실행). 수동 더블클릭 때도 `--wait-cdp 60 --lock-wait 300`이 자동으로 붙습니다.
- **Windows UTF-8 안전장치**: 배치 파일이 `PYTHONUTF8=1` · `PYTHONIOENCODING=utf-8`을 켜고, Python 의 `git` 호출(`brand_connect.py::_git` · `runner.py::run_git`)은 모두 `encoding="utf-8", errors="replace"`로 출력을 읽습니다. 예전처럼 Windows 로캘(cp949)로 한글 git 출력을 디코딩하다 `UnicodeDecodeError: 'cp949' codec can't decode byte 0xeb …` 스레드 예외가 나지 않습니다.

- `brand_connect.py`가 계정별로 스페이스를 자동으로 찾고(알려진 `moonikotin` 스페이스 `1018265485397984` 우선),
  1. **판매 실적** — 최근 업데이트 날짜, 최근 30일 / 전체 누적의 클릭 수 · 주문 건수 · 전환율 · 판매 개수 · 판매 금액 · 예상 수익, 판매 상품 내역
  2. **상품 찾기** — IT·가전 검색어(기본: 노트북·모니터·TV·공기청정기·로봇청소기·가습기·냉장고·세탁기, `config.json`의 `brand_connect_queries`로 변경 가능)로 검색한 상품 카드 중 예상 수익(할인가×수수료율)이 큰 순서로 상위 20개. 상품명 · 스토어 · 할인가/판매가 · 할인율 · 수수료율 · 예상 수익 · 평점·리뷰 · 상품 URL
  3. **발급 링크 관리** — 최근 발급한 링크 20개(상품명 · 스토어 · 할인가/판매가 · 수수료율 · 예상 수익 · 진행 상태 · 링크 발급일 · URL, 가능하면 '예상 수익 높은 순' 정렬)
- 결과는 `reports/brand_connect.json`에 저장하고 `git commit`·`git push`까지 시도합니다.
  push가 실패(403 등)하면 콘솔에 `gh auth login` 안내가 나옵니다. 노트북에서 한 번 `gh auth login` → `gh auth setup-git` 후 다시 실행하세요.
- 폰에서는 **피클 앱 → 📌 피클 컨트롤 보드 → 🛍️ 브랜드 커넥트 탭**에서 계정별 실적과 IT·가전 추천 상품을 그대로 봅니다.
- 로그인이 풀려 `login_required`가 나오면, 그 계정 크롬 창에서 네이버에 다시 로그인한 뒤 `sync_brand_connect.bat`을 다시 실행하세요.
- 옵션: `python brand_connect.py --account moonikotin`(한 계정만) · `--no-git`(커밋·푸시 없이 저장만) · `--lock-wait 초`(기본 300) · `--wait-cdp 초`(크롬 CDP 대기, 배치 파일은 60을 붙임) · `--no-lock`(잠금 없이, 테스트용)
- 종료 코드: `0` 성공 · `1` 조회 실패(미로그인 등) · `3` 다른 러너가 원고 쓰는 중이라 건너뜀
- 파서·잠금 점검: `python test_brand_connect.py`(브라우저 없이 160항목 — 파서 + 러너 쓰기 잠금 존중·종료 코드·CDP 대기·push 재시도·subprocess UTF-8/cp949 방지·배치 점검)

### ⑦-1 브랜드 커넥트 키워드 검색 — `search_bc.py` (GUI 🛍️ 브랜드 커넥트 탭)

지정한 **키워드로 브랜드 커넥트 상품 찾기**를 검색해 상품 목록(상품명 · 스토어/판매처 · 가격/할인가 · 수수료율 · 예상 수익 · 상품 URL)을 뽑는 스크립트입니다.
별도 배치 파일 없이 **GUI(`start_gui.bat`)의 🛍️ 브랜드 커넥트 탭**에서 한 번에 실행합니다(프로그램 하나로 통합).

- `start_gui.bat` 실행 → **🛍️ 브랜드 커넥트 탭** → 키워드 입력 칸(기본값 `채칼가위, 5중날 채칼가위, 해피콜 채칼가위`)에 쉼표로 키워드를 넣고 **[🔍 키워드 검색]** 클릭.
  - `moonikotin` 크롬(CDP 9222)이 꺼져 있으면 먼저 띄우고, 이미 로그인된 그 크롬에 붙어 `https://brandconnect.naver.com/1018265485397984/affiliate/products/search?query={키워드}` 를 키워드마다 검색합니다(키워드당 상위 15개).
  - 실행 명령은 `python -u search_bc.py --queries "키워드1,키워드2" --limit 15 --account moonikotin --wait-cdp 60 --lock-wait 300` 이고, 출력은 기존 **실시간 로그** 창에 한 줄씩 그대로 흐릅니다.
  - 결과는 `reports/brand_connect_search.json` 에 원자적으로 저장(tmp→replace)되고 자동으로 `git commit`·`git push` 됩니다. GUI 탭 표에는 키워드별 **순위·키워드·상품명·스토어·가격·수수료율·예상 수익**이 바로 나타납니다.
  - 같은 탭의 **[🛍️ 브랜드 커넥트 동기화]** 버튼(과 상단 바의 같은 버튼)은 기존 `brand_connect.py`(실적·추천 상품 조회)를 그대로 실행합니다. 두 기능은 같은 `logs/.runner_write.lock` 을 존중해 러너가 글을 쓰는 중이면 끝난 뒤에 실행합니다(잠금 대기 최대 300초, 못 잡으면 종료 코드 3으로 건너뜀).
- **결과 JSON** (`reports/brand_connect_search.json`):
  ```json
  {
    "schema_version": 1, "updated_at": "2026-12-28T21:05:00+09:00", "updated_at_label": "2026-12-28 21:05",
    "account": "moonikotin", "space_id": "1018265485397984", "limit": 15, "status": "ok", "message": "",
    "queries": ["채칼가위", "5중날 채칼가위", "해피콜 채칼가위"],
    "results": {
      "채칼가위": {
        "query": "채칼가위", "status": "ok", "count": 15,
        "search_url": "https://brandconnect.naver.com/1018265485397984/affiliate/products/search?query=...&tab=product",
        "error": "", "searched_at": "2026-12-28T21:05:00+09:00",
        "items": [
          {"rank": 1, "query": "채칼가위", "name": "...", "store": "...", "price": 12800, "original_price": 18000,
           "commission_rate": 8.0, "commission_extra": "", "expected_revenue": 1024, "expected_revenue_estimated": true,
           "product_url": "https://brand.naver.com/..."}
        ]
      }
    }
  }
  ```
- 키워드별 `status`: `ok`(수집됨) · `empty`(검색 결과 없음/카드 못 읽음) · `login_required`(네이버 로그인 풀림) · `error` · `cdp_error`(9222 크롬 미실행) · `space_not_found`. 실패·빈 결과 화면은 `logs/screenshots/search_bc_{계정}_{순번}_{시각}.png` 로 남습니다.
- 로그인이 풀려 `login_required` 가 나오면 `moonikotin` 크롬 창에서 네이버에 다시 로그인한 뒤 **[🔍 키워드 검색]** 을 다시 누르세요. 종료 코드: `0` 하나 이상 ok · `1` 실패(미로그인 등) · `3` 다른 러너가 원고 쓰는 중이라 건너뜀.
- CLI 로도 그대로 재사용할 수 있습니다 (`search_bc.bat` 은 따로 두지 않았습니다 — `start_gui.bat` 하나로 통일):
  ```bat
  python search_bc.py                                         :: 기본 키워드 3개
  python search_bc.py --queries "채칼가위,해피콜 채칼가위" --limit 15
  python search_bc.py --query "채칼가위" --query "파채가위" --no-git  :: 저장만
  ```
  옵션: `--query`(여러 번) · `--queries "a,b"` · `--limit`(기본 15) · `--account`(기본 moonikotin) · `--wait-cdp`(기본 60) · `--lock-wait`(기본 300) · `--no-lock` · `--no-git` · `--out`(기본 `reports/brand_connect_search.json`) · `--headed`
- 점검: `python test_search_bc.py`(브라우저 없이 31항목 — 인자 파싱 · 기본 키워드 · URL 인코딩 · 카드 변환 · JSON 구조 · `--no-git` · 잠금·종료 코드 · 가짜 page 검색 흐름)

### ⑧ GUI 프로그램 — `start_gui.bat` (권장)

검은 창 없이 **한 화면에서 크롬·러너·원고·로그를 모두 보고 조작**하는 Windows GUI 입니다.
Python 표준 라이브러리 `tkinter`/`ttk` 만 쓰므로 **추가 pip 설치 없이** `git pull` 후 바로 실행됩니다.

| 파일 | 하는 일 |
| --- | --- |
| `start_gui.bat` | 실행할 때마다 `git pull --ff-only origin main`으로 코드를 자동 최신화(실패해도 그대로 실행) 후 GUI 실행 (`pythonw naver_blog_gui.pyw`, 콘솔 창 없음) |
| `naver_blog_gui.py` / `naver_blog_gui.pyw` | GUI 본체 (`gui_core.py` 가 헤드리스 로직) |
| `바탕화면_바로가기_만들기.bat` | 더블클릭 한 번으로 바탕화면에 **네이버 블로그 러너** 바로가기(.lnk) 생성 |

**사용법**

1. 평소처럼 `start_gui.bat`을 더블클릭합니다. (바로가기를 만들었다면 바탕화면의 `네이버 블로그 러너` 아이콘)
2. 상단 **[▶ 전체 시작]** — 크롬 2개(9222 `moonikotin`, 9224 `gkwlgh20`)를 띄우고 디버깅 포트가 열리면 **브랜드 커넥트 자동 동기화를 한 번 백그라운드로 시작**한 뒤 러너 2개를 차례로 시작합니다. 자동 동기화가 실패하거나 다른 러너가 글 쓰는 중이라 건너뛰어도 러너는 그대로 시작·동작합니다.
   - **[■ 전체 중지]** 는 러너만 중지하고 크롬 창은 로그인 유지 위해 그대로 둡니다.
   - **[↓ 새 원고 받기 (git pull)]** — `runner.py` 의 `git_pull()`(잠금 직렬화 포함)으로 최신 원고를 받아옵니다.
   - **[🛍️ 브랜드 커넥트 동기화]** — 수동으로 `brand_connect.py` 를 실행하고 결과 로그를 실시간 로그 창에 보여줍니다. 자동 실행과 같은 잠금·파일을 씁니다.
   - **[밝게 보기]** / **[어둡게 보기]** — 다크·라이트 테마 전환.
3. **계정 카드** — 크롬 CDP 상태(실행 중/미실행)를 2초마다 확인하고, 러너 상태(중지됨/실행 중/`login_required` 주의/오류)와 대기·완료 원고 수를 보여줍니다. 카드의 **[크롬 열기]**, **[러너 시작/중지]** 로 계정별로 따로 조작할 수 있습니다.
   - 러너가 `runner.py` 업데이트(종료 코드 42)로 끝나면 GUI 가 자동 재시작합니다.
   - `login_required`(종료 코드 2)면 카드에 주의가 뜨고, 크롬 창에서 네이버 로그인 후 **[러너 시작]** 을 누르면 이어서 처리합니다.
4. **탭** — `대기 원고`(`jobs/pending`) · `최근 완료`(`jobs/done`) · `실패`(`jobs/failed`) 목록을 파일명·계정·제목·모드·상태·시각으로 보여주고, **[새로고침]** 또는 자동(4초)으로 갱신합니다.
5. **🎬 유튜브 탭** — 같은 창에서 `aihiyo/youtube-uploader`(별도 폴더 · 전용 크롬 CDP **9226 · 9228 · 9230**)를 제어·모니터링합니다. 블로그 러너(9222·9224)와는 완전히 별개입니다.
   - **채널 프로필 세 개 나란히**: 왼쪽 `9226 · 마음대로원하는대로 (기본)` · 가운데 `9228 · 짤좀봐` · 오른쪽 `9230 · 하씨네 장터` — 각각 CDP 실행 여부(2초마다) · 이 프로필의 대기 건수 · **[▶ 크롬 열기]** · **[🔍 로그인/채널 확인]** · **[⬆ 업로드 실행]** · **[■ 중지]** 버튼이 따로 있습니다. (프로필 값은 `youtube-uploader/config.json` 의 `channels` 를 따르고, 없으면 기본값 9226/9228/9230)
   - **폴더 자동 탐색**: `../youtube-uploader`(형제 폴더)를 먼저 찾고, 없으면 **[폴더 선택]** 으로 지정 → `gui_config.json`(git 제외)에 저장되어 다음부터 자동으로 기억합니다. 폴더를 아직 clone 하지 않았어도 GUI 는 죽지 않고 안내 문구만 보여줍니다.
   - **상태**: `pending`/`done`/`failed` 건수, 최근 결과 상태(`업로드 완료` · `채널 불일치 중단` · `로그인 필요` · `실패`) · 채널명 · 결과 URL/오류 요약. 최근 결과는 전체 1줄 + 짤좀봐 1줄 + 하씨네 장터 1줄.
   - **[▶ 유튜브 크롬 열기 (9226)]** — Windows 는 `start_chrome_youtube.bat`, 짤좀봐는 `start_chrome_jjaljom.bat`(CDP 9228 · `chrome_youtube_jjaljom_profile`), 하씨네 장터는 `start_chrome_hasine.bat`(CDP 9230 · `chrome_youtube_hasine_profile`), 그 외는 직접 띄웁니다.
   - **[🔍 로그인/채널 확인]** — 크롬이 꺼져 있으면 먼저 띄우고 `python -u youtube_runner.py --check` (짤좀봐는 `--profile jjaljom --check`, 하씨네 장터는 `--profile hasine --check`) 실행(로그인·활성 채널·프로필 검증).
   - **[⬆ 유튜브 업로드 실행]** — `youtube_runner.git_pull()` → `python -u youtube_runner.py` (짤좀봐는 `--profile jjaljom`, 하씨네 장터는 `--profile hasine`) 순으로 비동기 실행, 실시간 로그가 로그 창(필터 `유튜브`)에 흐르고 결과 JSON 이 생기면 목록이 자동 갱신됩니다. 세 프로필은 서로 다른 작업만 처리하며(9226 / 9228 / 9230 작업) 프로필이 다르면 러너가 중단합니다.
   - **[■ 실행 중지]** — 실행 중인 유튜브 작업(자식 프로세스)을 terminate → 필요하면 kill 로 안전 종료.
   - 내부 탭: **대기 작업**(`jobs/pending/*.json` — 파일명·제목·기대 채널·공개 상태) · **최근 결과**(`jobs/results/*.json` — 상태·채널·제목·결과 URL·오류 요약·시각). **[↻ 새로고침]**, **[📂 폴더 열기]**.
5-1. **🛍️ 브랜드 커넥트 탭** — 브랜드 커넥트 키워드 검색(`search_bc.py`)과 동기화(`brand_connect.py`)를 한 화면에서.
   - 키워드 입력 칸(기본 `채칼가위, 5중날 채칼가위, 해피콜 채칼가위`, 쉼표로 여러 개) + **[🔍 키워드 검색]** + **[🛍️ 브랜드 커넥트 동기화]** + **[↻ 새로고침]**
   - [🔍 키워드 검색] → `search_bc.py` 를 백그라운드 실행(9222 크롬 미실행 시 자동 기동) → 실시간 로그 → `reports/brand_connect_search.json` 저장·git push → 결과 표(순위·키워드·상품명·스토어·가격·수수료율·예상 수익)와 상태 줄 자동 갱신.
   - 자세한 내용은 위 **⑦-1 브랜드 커넥트 키워드 검색** 참고.
6. **실시간 로그** — 러너를 `python -u`(버퍼링 없음, `PYTHONUNBUFFERED=1`·`PYTHONUTF8=1`)로 실행해 한 줄씩 즉시 표시합니다.
   - `전체` / `moonikotin` / `gkwlgh20` / `유튜브` / `시스템` 필터 버튼, **자동 스크롤** 토글, **로그 지우기** 버튼.
   - `ERROR`(빨강) · `WARN`(노랑) · `시스템`(파랑) 색 구분.
7. 창을 닫을 때 실행 중인 러너/작업(유튜브 업로드 포함)이 있으면 확인 후 모두 중지하고 종료합니다. (크롬 창은 그대로 둡니다)

> `gui_core.py` 는 tkinter 없이 동작하는 핵심 로직(CDP 확인, 원고·유튜브 작업 목록 읽기, subprocess 스트림, 바로가기 스크립트)입니다.
> 점검: `python test_gui_core.py`(64항목) · `python test_gui_smoke.py`(가짜 tkinter 스모크 36항목)

---

## 작업 JSON

`jobs/pending/` 에 아래 형식으로 파일을 올리면 러너가 처리합니다.

```json
{
  "id": "2026-12-14-moonikotin-example",
  "account": "moonikotin",
  "mode": "draft",
  "category": "",
  "title": "제목을 여기에",
  "tags": ["#태그1", "#태그2"],
  "body": [
    { "type": "p", "text": "첫 문단입니다.\n줄바꿈은 이렇게 넣습니다." },
    { "type": "h", "text": "소제목 (굵게)" },
    { "type": "p", "text": "본문..." },
    { "type": "quote", "text": "인용구는 0~1개" },
    { "type": "image", "files": ["jobs/assets/사진1.jpg"] },
    { "type": "list", "items": ["번호목록 1", "번호목록 2"] },
    { "type": "table", "rows": [["항목", "값"], ["습도", "40%"]] }
  ]
}
```

| 필드 | 설명 |
| --- | --- |
| `id` | 작업 이름. 결과 파일 이름이 됩니다. |
| `account` | 블로그 아이디 (`moonikotin`, `pksrh` 등) |
| `mode` | `draft`(임시저장, 기본) 또는 `publish`(실제 발행) |
| `category` | 비우면 그 블로그의 기본 카테고리 |
| `tags` | `#` 포함해도 되고 빼도 됩니다. **발행 모드에서만 자동 입력**되고, 임시저장이면 `jobs/results/{id}.tags.txt`에 따로 남습니다. |
| `body` | 위 블록들의 배열. 문자열만 넣어도 문단으로 처리됩니다. |
| `notes` | 사람이 읽는 메모. 러너는 무시합니다. |
| `affiliate_product` | 쇼핑커넥트(브랜드 커넥트) 제휴 링크를 자동 발급해 본문 자리 문구에 넣습니다. 아래 참고 |
| `affiliate_account` | 링크를 발급할 계정 (기본: 글 계정 → 브랜드 커넥트 미가입이면 `moonikotin` 으로 자동 폴백) |

`jobs/example-job.json`에 실제 예시가 있습니다.

### 쇼핑커넥트 제휴 링크 자동 삽입

원고 JSON 에 `affiliate_product` 를 넣고 본문에 `[여기에 쇼핑커넥트 상품 링크 삽입]` 문구를 두면, 임시저장/발행 직전에 브랜드 커넥트에서 `naver.me/...` 링크를 발급받아 그 자리를 링크 블록(`{"type": "link", "url": "..."}`, URL 단독 줄)으로 바꿔 넣습니다.

| 필드 | 설명 |
| --- | --- |
| `affiliate_product.query` | 상품 찾기 검색어 |
| `affiliate_product.product_url` | 원본 브랜드스토어 URL 또는 상품번호 |
| `affiliate_product.product_name` | 상품명 (검색 결과 카드 매칭용) |
| `affiliate_product.min_price` | 판매가 하한(원, 선택). 이보다 싼 검색 카드는 소모품·액세서리로 보고 매칭에서 뺍니다 (`expected_price` 도 같은 뜻) |
| `affiliate_product.placeholder` | 자리 문구 (기본값 `[여기에 쇼핑커넥트 상품 링크 삽입]`) |
| `affiliate_account` | 링크를 발급할 계정. 브랜드 커넥트 가입 계정은 `moonikotin`(포트 9222, 스페이스 `1018265485397984`) 하나뿐이라 `gkwlgh20` 글은 자동으로 `moonikotin` 크롬 CDP 로 발급합니다. |

발급 순서: 먼저 발급 링크 관리(`/{space}/affiliate/products-link`)에서 같은 상품의 기존 링크를 찾고, 없으면 상품 찾기(`/{space}/affiliate/products/search?query=...&tab=product`)에서 같은 상품 카드의 "링크 발급" 버튼을 누릅니다. 상품 찾기 검색어는 `query` → `product_name` 순서로 시도하며, `product_url`(스마트스토어 URL)은 검색어로 쓰지 않습니다 — URL이 검색어로 넘어가 "결과가 없습니다"로 실패하던 문제를 막기 위해서입니다. `query`에는 URL이 아닌 정확한 상품명·모델명을 넣고, `product_name`은 숫자 스펙어(예: 14인용·1등급)를 빼고 브랜드·모델명만 적으면 카드 매칭이 잘 됩니다.

발급에 실패(로그인 만료·상품 검색 실패 등)해도 크래시하지 않고 자리 문구를 `[여기에 쇼핑커넥트 상품 링크 삽입 (자동 발급 실패 - 수동 삽입 필요)]` 로 남긴 채 임시저장을 그대로 진행합니다. 결과 JSON 의 `affiliate` 에 발급 결과가, `warnings` 에 실패 사유가 남습니다.

### 표(table) 블록

네이버 스마트에디터 ONE 의 기본 표는 **3행 × 3열**입니다.

- **2026-12-21 실사용 확인**: 실제 네이버 에디터에서는 4행 이상 `Tab`/툴바 행 추가가 성공한 사례가 없었고(12/16~21 정보성 글 전부 `표 4행을 추가하지 못해 … 문장으로 대신 넣었습니다` 경고), 남은 행이 표 밖 ` · ` 문장으로 풀려 모바일 가독성을 해쳤습니다. **원고 표는 헤더 포함 3행 × 3열 이하로 만들고, 나머지 내용은 문단·번호 목록으로 푼다.**
- 원고 표가 3행보다 길면 러너가 마지막 칸에서 `Tab` 으로 행을 추가하고, 그것이 안 되면 표 툴바의 '행 추가' 버튼을 누릅니다. 그래도 안 되면 3행까지만 채우고 남은 행은 ` · ` 로 이은 문장으로 넣고 결과 JSON 에 경고를 남깁니다(로그에도 3x3 초과 WARN).
- 3열을 넘는 칸(4번째 값 등)은 마지막 칸 뒤에 붙이고 경고를 남깁니다.
- 표 버튼이 크기 선택 그리드를 열면 원하는 행×열 칸을 고릅니다. 그리드 옆에 `5 x 3` 같은 크기 표시가 보이면 그 값을 읽어 원하는 크기일 때만 클릭하고, 표시를 못 읽으면 계산한 위치를 클릭합니다.
- 표 칸을 다 채운 뒤에는 **커서가 표 밖 본문 문단으로 실제로 나갔는지**(선택 영역이 있고, `.se-component.se-text` 안이며, 표·인용구가 아니고, 표보다 문서 뒤쪽) 확인한 다음 다음 블록을 씁니다.
- 확인이 안 되면 잘못된 임시저장(본문이 표 칸으로 들어가는 사고)을 만들지 않도록 **저장하지 않고 작업을 `jobs/failed/` 로 옮기고 경고를 남깁니다.** 이때는 `jobs/results/{id}.png` 화면과 `logs/runner.log` 를 보고, 작업 파일을 `jobs/pending/` 으로 되돌려 다시 실행하세요.

---

## 결과 확인

| 파일 | 내용 |
| --- | --- |
| `jobs/results/{id}.json` | 상태(`published` / `drafted` / `failed` / `login_required`), 주소, 경고 목록 |
| `jobs/results/{id}.png` | 실패했을 때 그 순간 화면 (원인 파악용) |
| `jobs/done/` | 처리가 끝난 작업 |
| `jobs/failed/` | 처리에 실패한 작업 (고친 뒤 pending으로 다시 옮기면 됩니다) |
| `logs/runner.log` | 실행 기록 |

`failed`나 `login_required`는 작업을 `jobs/pending/`에 그대로 두거나 되돌려 놓고 원인을 고친 뒤 다시 실행하면 됩니다.

---

## 자주 막히는 곳

| 증상 | 해결 |
| --- | --- |
| `playwright 가 설치되어 있지 않습니다` | `python -m pip install -r requirements.txt` |
| `Error: It looks like you are using Playwright Sync API inside the asyncio loop. Please use the Async API instead.` | 2026-12-24 수정: 한 프로세스에서 Playwright 인스턴스를 하나만 돌려쓰고, `keep_browser_open` 으로 직접 띄워 둔 크롬은 다음 주기에 그대로 재사용합니다. `git pull` 후 러너를 다시 실행하세요(`run_*.bat` / `start_all.bat`, 실행 중이면 자동 재시작). |
| CDP 연결 실패 후 새 창이 뜰 | `start_chrome.bat`(또는 `start_chrome_<계정>.bat`)으로 켠 크롬이 떠 있는지 확인. 9222 포트를 다른 프로그램이 쓰면 `config.json`의 `chrome_debug_url`을 `http://127.0.0.1:9223` 등으로 바꾸고 bat 파일의 포트도 같이 바꿉니다. |
| `git lock 대기 시간 초과` 경고 | 다른 러너가 git 작업 중이었습니다. 잠금 없이 한 번 진행될 뿐 다음 주기에 정상화됩니다. 로그만 확인하세요. |
| 러너 창이 뜨자마자 `[중복 실행 차단] 이미 moonikotin 계정 러너가 실행 중입니다` 로 닫힘 | `start_all.bat`·`run_*.bat`을 두 번 눌렀을 때입니다. 기존 러너 창을 그대로 두면 됩니다(새 창은 스스로 종료). |
| 다른 계정 러너가 `다른 계정 러너가 글을 쓰는 중 — 순서를 기다립니다` 로 멈춰 있음 | 정상 동작입니다. 앞 글이 임시저장/발행으로 끝나면 자동으로 이어서 씁니다. |
| `login_required` | 열린 크롬 창에서 네이버 로그인 후 다시 실행. (로그인만 하면 같은 작업을 이어서 처리합니다) |
| 발행 버튼을 찾지 못함 | 네이버가 에디터를 개편했을 수 있습니다. `jobs/results/`의 png를 보고 알려주면 선택자를 고쳐 드립니다. |
| 이미지가 안 들어감 | 사진 버튼 이름이 바뀌었을 수 있습니다. 같은 방식으로 png 확인. |
| `UnicodeDecodeError: 'cp949' codec can't decode byte 0xeb …` (스레드 `_readerthread`) | 2026-12-22 수정: `brand_connect.py::_git` · `runner.py::run_git` 가 `encoding="utf-8", errors="replace"`로 git 출력을 읽고, 배치 파일이 `PYTHONUTF8=1`·`PYTHONIOENCODING=utf-8`을 켭니다. 수정 전 코드로 만든 창이 남아 있으면 `git pull` 후 다시 실행하세요. |
| `cdp_error — 크롬 CDP 연결 실패 (http://127.0.0.1:9222)` | `sync_brand_connect.bat` 수동 더블클릭은 이제 크롬(9222)이 꺼져 있으면 `start_chrome_moonikotin.bat`을 먼저 띄우고 CDP 를 최대 60초 기다립니다. 60초 안에도 안 열리면 `start_all.bat`으로 크롬 창을 확인·로그인한 뒤 다시 실행하세요. |
| git push 실패 | 결과 파일은 로컬에 남아 있으니 작업에는 지장이 없습니다. 미니 PC에서 `gh auth login` 한 번. |

`--dry-run`으로 브라우저 없이 작업 JSON만 확인할 수 있고,
`--no-git`으로 git 없이 폴더만으로 시험할 수 있습니다.
`--only 2026-12-13-moonikotin-boiler-away-mode` 처럼 한 건만 골라 돌릴 수도 있습니다.

브라우저를 띄우지 않고 점검할 수 있는 부분은 `python selftest.py`로 확인합니다(123항목).
키워드 검색은 `python test_search_bc.py`(31항목) · 파서·잠금은 `python test_brand_connect.py`(160항목)로 확인합니다.
표 블록(칸 입력·행 추가·탈출 확인)은 브라우저 없이 흉내 낸 점검을 따로 돌립니다: `python test_table_logic.py`(13항목).
Playwright 주기 반복·asyncio 루프 충돌 회귀 점검: `python test_playwright_lifecycle.py`(39항목).
GUI 점검: `python test_gui_core.py`(64항목) · `python test_gui_smoke.py`(36항목).

---

## 안전 수칙

- 이 저장소는 **비공개**입니다. 비밀번호·토큰·쿠키는 저장소에 넣지 않습니다. 로그인 세션은 크롬 프로필에만 있습니다.
- `mode`를 `publish`로 바꾸는 순간 실제로 글이 공개됩니다. 처음에는 `draft`로 한 번 돌려 결과를 눈으로 확인하세요.
- `jobs/results/*.png`에는 블로그 화면이 찍힙니다. 저장소가 비공개라도 남에게 보여줄 화면은 아닙니다.
