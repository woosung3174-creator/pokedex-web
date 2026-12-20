# 포켓몬 카드 도감 — 독립 실행 웹앱

피클(Pickle) 앱 없이도 일반 웹 서버(로컬 PC · Render · 기타 PaaS)에서 바로 실행·배포할 수 있게 패키징한 **포켓몬 카드 도감** 웹 프로젝트입니다.

- 시세 도감 100종 (한판/일판 최저가, PSA 10 · BRG 10 등급 시세 비교)
- 실시간 시세 검색 (포켓몬코리아 공식 카드 도감 · SNKRDUNK · 번개장터 + 4개 플랫폼 링크)
- 자판기 · 공식 카드샵 194곳 레이더 (OpenStreetMap 임베드 지도)
- 팩까기 15종 + 내 도감(210종) 수집 — **하루 3회 무료 정식 팩** / 무제한 연습 시뮬레이터
- BGM 3곡 랜덤 반복 (`assets/bgm_1~3.m4a`)
- 방문자별 분리: `px_uid` 쿠키(무작위 UUID)로 방문자마다 도감·일일 팩 횟수가 따로 관리됩니다.
- 개인정보처리방침 페이지: `/privacy`

---

## 1. 폴더 구조

```
pokedex-web/
├── app.py              # Flask 백엔드 (API + 페이지 + 이미지 프록시 + /privacy)
├── index.html          # 프론트엔드 (단일 HTML, CSS/JS 인라인)
├── pokedex_data.py     # 카드 100종 · 팩 15종 · 카드풀 210장 · 자판기 194곳 데이터
├── requirements.txt    # Flask, requests, gunicorn
├── Procfile            # gunicorn 실행 명령
├── render.yaml         # Render Blueprint 배포 설정 (DATA_DIR 포함)
├── .gitignore
├── README.md
├── assets/             # 카드 아틀라스·부스터팩 이미지·개별 카드 이미지·BGM 3곡
└── data/               # cards.json, places.json (원본 데이터 사본, 실행 시엔 pokedex_data.py 사용)
```

> 실행하면 `DATA_DIR`(기본값: 이 폴더)에 `pokedex.db`(SQLite)가 자동 생성됩니다.

---

## 2. 로컬 실행 방법

### 2-1. 준비물
- Python 3.10 이상 (3.12 권장)

### 2-2. 설치 및 실행

**macOS / Linux**

```bash
cd pokedex-web
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

**Windows (PowerShell)**

```powershell
cd pokedex-web
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

실행 후 브라우저에서 **http://127.0.0.1:5057** 을 엽니다.

- 포트를 바꾸고 싶으면 `PORT` 환경변수를 지정하세요.

  ```bash
  # macOS / Linux
  PORT=8080 python app.py

  # Windows PowerShell
  $env:PORT=8080; python app.py
  ```

- `python app.py` 는 기본적으로 `127.0.0.1`(내 PC에서만 접속)에 바인딩됩니다.
  같은 공유기·핸드폰에서 접속하게 하려면 `HOST=0.0.0.0 python app.py` 로 실행하세요.

### 2-3. 프로덕션 서버(gunicorn)로 로컬 테스트

```bash
pip install -r requirements.txt
PORT=8000 gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4
# → http://127.0.0.1:8000
```

### 2-4. 환경변수

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `PORT` | `5057` | `python app.py` 로컬 실행 시 포트. Render 등에서는 플랫폼이 자동 지정 |
| `HOST` | `127.0.0.1` | `python app.py` 로컬 실행 시 바인딩 주소 |
| `DATA_DIR` | `app.py`가 있는 폴더 | SQLite 데이터베이스(`pokedex.db`)를 저장할 폴더. 없으면 자동 생성 |
| `COOKIE_SECURE` | (비어 있음) | `1`로 두면 `px_uid` 쿠키에 항상 `Secure` 속성 부여 (HTTPS 전용) |

### 2-5. 주요 주소

| 주소 | 설명 |
| --- | --- |
| `GET /` | 앱 화면 (`index.html`) |
| `GET /assets/<path>` | 이미지·BGM 정적 파일 (`assets/`) |
| `GET /privacy` | 개인정보처리방침 (한국어) |
| `GET /api/load` | 첫 화면 부팅용 데이터 (부분) |
| `GET /api/catalog` | 전체 카드 · 장소 · 카드풀 · 팩 상세 |
| `GET /api/collection` | 내 도감 요약 |
| `POST /api/open-pack` | 팩 열기 `{"pack_id": "151", "mode": "daily" \| "practice"}` |
| `GET /api/price?q=검색어` | 로컬 시세 + 실시간 시세 검색 |
| `GET /api/official-feed?offset=0` | 포켓몬코리아 공식 도감 피드 |
| `GET /api/cardimg?u=wmimages/...` | 공식 카드 이미지 프록시 |

### 2-6. 동작 확인 체크리스트 (로컬)

1. 첫 접속 시 브라우저 개발자도구 → Application → Cookies 에 `px_uid` 쿠키가 생겼는지 확인
2. 시세 도감 목록·이미지가 보이고, 검색창에 "리자몽" 등을 넣어 시세 검색이 되는지 확인
3. 자판기 레이더 탭에서 지도(OpenStreetMap)가 표시되는지 확인 (인터넷 필요)
4. 팩까기 탭에서 정식 팩을 3회까지 열고 4회째 제한 안내가 나오는지 확인
5. BGM ▶ 버튼으로 3곡이 랜덤 재생되는지 확인
6. `/privacy` 페이지가 열리는지 확인

---

## 3. GitHub 업로드 → Render 배포 (단계별)

> Render는 GitHub 저장소를 연결해 자동 배포하는 무료 호스팅입니다.
> 아래 순서대로 하면 `https://<서비스이름>.onrender.com` 주소로 바로 공개됩니다.

### 1단계. GitHub에 새 저장소 만들기
1. https://github.com 로그인 → 오른쪽 위 **+** → **New repository**
2. Repository name 예: `pokedex-web`
3. Public / Private 아무거나 선택 (무료 계정은 Public 권장)
4. **README, .gitignore, license 등은 추가하지 말고** 빈 저장소로 생성 (`Add a README file` 체크 해제)

### 2단계. `pokedex-web` 폴더를 저장소에 올리기

터미널에서 `pokedex-web` 폴더로 이동한 뒤:

```bash
cd pokedex-web
git init
git add .
git commit -m "포켓몬 카드 도감 독립 웹앱"
git branch -M main
git remote add origin https://github.com/<내 GitHub 아이디>/pokedex-web.git
git push -u origin main
```

- 최초 push 시 GitHub 로그인 창(브라우저 인증 또는 Personal Access Token)이 뜰 수 있습니다.
- `pokedex.db` 는 `.gitignore` 에 들어 있어 올라가지 않습니다.
- 파일이 83개 · 약 24MB 이므로 GitHub 웹페이지의 드래그 업로드보다 `git` 명령을 권장합니다.
- git이 없다면 https://git-scm.com/downloads 에서 설치하세요.

### 3단계. Render 가입 및 저장소 연결
1. https://render.com 접속 → **Get Started** → **GitHub** 계정으로 가입/로그인
2. GitHub 저장소 접근 권한을 허용 (All repositories 또는 `pokedex-web` 저장소만)

### 4단계-A. Blueprint로 한 번에 배포 (권장)
1. Render 대시보드 → **New** → **Blueprint**
2. 방금 만든 `pokedex-web` 저장소 선택 → **Connect**
3. `render.yaml` 을 자동으로 읽어 서비스 설정을 보여줍니다 → **Apply**
4. 몇 분 뒤 배포가 끝나면 `https://pokedex-web-xxxx.onrender.com` 주소가 생성됩니다.

### 4단계-B. 대시보드에서 수동으로 Web Service 만들기
1. Render 대시보드 → **New** → **Web Service** → `pokedex-web` 저장소 **Connect**
2. 아래처럼 입력합니다.

| 항목 | 값 |
| --- | --- |
| Name | `pokedex-web` (원하는 이름) |
| Region | `Singapore` (한국에서 가장 가까움) |
| Runtime | `Python` |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4` |
| Instance Type | `Free` |

3. **Environment Variables** 에 추가:

| Key | Value |
| --- | --- |
| `PYTHON_VERSION` | `3.12.11` |
| `DATA_DIR` | `/opt/render/project/src/data` |

4. **Create Web Service** 클릭 → 빌드 로그에 `Listening at: http://0.0.0.0:...` 가 보이면 완료
5. 생성된 `https://<서비스이름>.onrender.com` 주소로 접속해 확인

### 5단계. 배포 후 확인
1. 메인 화면(`/`)이 열리고 시세 도감 100종이 보이는지
2. `https://<서비스이름>.onrender.com/privacy` 가 열리는지
3. 팩까기 → 정식 팩 열기 → 내 도감에 카드가 쌓이는지 (새로고침 후에도 유지되는지)
4. 브라우저 개발자도구 → Cookies 에 `px_uid` 가 생겼는지
5. 브라우저를 시크릿 창으로 따로 열어 **다른 방문자**로 접속했을 때 내 도감이 비어 있는지 (방문자 분리 확인)

---

## 4. 중요: 데이터 보관과 무료 플랜 제한

- Render **무료(Free) 인스턴스**는 15분 동안 요청이 없으면 절전(spin-down)되고, 다시 켜질 때까지 약 1분 걸립니다.
- 무료 인스턴스는 **파일시스템이 휘발성**이라 절전·재시작·재배포 때 `pokedex.db` 가 초기화됩니다.
  → 즉, 무료 플랜에서는 한동안 서비스가 살아 있을 때는 도감 기록이 유지되지만, 절전/재배포 후에는 모든 방문자의 '내 도감'과 그날의 팩 열기 횟수가 초기화됩니다. (시세 도감·검색·팩 열기 기능 자체는 그대로 동작합니다.)
- **기록을 영구 보관하려면** Render 유료 인스턴스(Starter, 2026-12 기준 월 $7)로 올리고 **Persistent Disk** 1GB를 붙이세요.
  1. Render 대시보드 → 서비스 → **Settings** → Instance Type 을 `Starter` 등 유료로 변경
  2. **Disks** → Add Disk → Mount Path `/var/data`, Size `1` GB
  3. 환경변수 `DATA_DIR` 값을 `/var/data` 로 변경
  4. (Blueprint를 쓴다면 `render.yaml` 의 `plan` 을 유료로 바꾸고 주석 처리된 `disk:` 블록의 주석을 해제 + `DATA_DIR` 을 `/var/data` 로 변경 후 push)
- 로컬 실행 시 기록은 `pokedex-web/pokedex.db` 파일에 그대로 남습니다.

### 대안: 다른 무료 호스팅
- `Procfile` 과 `requirements.txt` 가 있으므로 Railway, Fly.io, Heroku 호환 PaaS 등에서도 같은 시작 명령으로 배포할 수 있습니다.
- 단, Render와 마찬가지로 무료 플랜은 영구 디스크가 없는 경우가 많아 SQLite 기록 보관에는 유료 디스크 또는 외부 DB가 필요합니다.

---

## 5. 참고 사항 · 문제 해결

- **실시간 시세 검색이 실패/일부만 표시됨**: 번개장터(글로벌) · 포켓몬코리아 · SNKRDUNK 는 해외 클라우드 IP나 일시적인 트래픽 제한에 영향을 받을 수 있습니다. 이때도 로컬 시세 DB(100종) 결과와 각 플랫폼 검색 링크는 정상 표시되며, 응답의 `ok: false` 와 함께 실패 사유가 화면에 나옵니다.
- **지도가 안 보임**: 자판기 레이더 지도는 OpenStreetMap 임베드(`openstreetmap.org/export/embed.html`)를 iframe 으로 불러옵니다. 네트워크·광고 차단기가 iframe 을 막으면 ‘지도 앱으로 열기’(Google 지도) 링크를 이용하세요.
- **카드 이미지 프록시**: `/api/cardimg` 는 `pokemoncard.co.kr` 의 `wmimages/...` 경로만 허용합니다. Pillow가 설치되어 있으면 260px JPEG로 줄여 전송합니다(미설치 시 원본 전달).
- **BGM이 자동 재생되지 않음**: 모바일·PC 브라우저는 사용자 터치 전 자동 재생을 막습니다. 첫 화면을 한 번 터치하거나 ▶ 재생 버튼을 누르면 재생됩니다.
- **비공식 팬메이드 안내**: 이 사이트는 포켓몬코리아·닌텐도와 무관한 비공식 정보 제공 사이트입니다. 카드 이미지·상표 권리는 각 권리자에게 있습니다. 광고를 붙일 경우 `index.html` 의 `.ad-slot` 주석을 참고하세요.
- **개인정보**: 회원가입·로그인이 없으며 개인정보를 수집하지 않습니다. `px_uid` 쿠키와 localStorage 사용 내역은 `/privacy` 페이지에 안내되어 있습니다.
- **`pokedex_data.py` 갱신**: 시세·카드 데이터는 `pokedex_data.py`(자동 생성 파일)에 들어 있습니다. 데이터를 바꾸면 `index.html` 은 수정 없이 그대로 반영됩니다.
