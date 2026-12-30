# 3Track v3.3 — 전 시장 동적 스캔 + 독립 웹앱(PWA) + 텔레그램 알림 봇

트레이딩뷰 지표 **「3트랙 OTE v3.2 (버그수정+RSI+OB필터)」** 의 규칙을 그대로 옮긴 개인용 스캐너입니다.
v3.2의 고정 관심종목 47종 스캔에서 **전 시장 동적 스크리닝(FULL-MARKET)** 으로 넓혔습니다.

- **15분마다 FAST**(GitHub Actions 무료 · 서버 잠듦 없음): 관심종목 + **코인 $5M+ 무기한 선물 전부**
- **매시 정각 FULL**: 전 시장 동적 스크리닝
  - **코인** `$5M+` USDT 무기한 선물 전부 (OKX SWAP 발굴 · 바이비트 차단 시 자동 대체)
  - **국장** `config/krx_universe.json` **252종**(18개 섹터) + **Naver 시총·급등 랭킹 동적 추가**
  - **미장** Yahoo 스크리너 5종 + 코어 시드 109종 + 관심종목 → **20일 평균 달러 거래대금 $100M+** (또는 최근 1일 $100M+) 필터
- 결과를 `web/data/latest.json`·`latest_full.json`에 커밋 → **같은 워크플로 안에서 GitHub Pages로 웹앱 배포**
- 조건이 맞으면 **텔레그램 알림** 발송 (중복 방지 쿨다운 12시간 · 회차당 상한 15건)
- 결과는 **휴대폰 홈 화면에 추가하는 웹앱(PWA)** 에서 조회·조작(관심종목·메모·알림·프리셋)

> ⚠ 분석 알림이며 **투자권유·자동매매가 아닙니다.** 진입 전 **15M MSS · 1H 종가 마감** 확인은 직접 합니다.

---

## ⚡ 텔레그램 적용 5단계 (요약)

1. **저장소**: GitHub에서 **Public** 저장소(`3track`)를 만들고 압축을 푼 `3track-app` 내용물을 올린다 (GitHub Desktop 권장 — 맥은 `.github` 숨김 폴더 주의)
2. **봇 만들기**: 텔레그램 **@BotFather** → `/newbot` → 토큰 받기 → 봇과 **`/start`** → 브라우저에서 `https://api.telegram.org/bot<토큰>/getUpdates` 열어 **`"chat":{"id": …}`** 숫자 복사
3. **Secrets**: 저장소 → **Settings → Secrets and variables → Actions** → `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` 등록 (코드·파일에 토큰 0 — `.env`는 `.gitignore`)
4. **Actions**: 저장소 **Actions** 탭 → 「3Track v3.3 스캔 (15분 FAST · 매시 FULL)」 → `Run workflow` → 모드 **`full`**(또는 `fast`) · 먼저 `dry_run` 체크로 미리보기 → 해제 후 실발송. **Settings → Pages → Source: GitHub Actions** 로 변경
5. **홈 화면 추가**: Actions 로그의 `https://<아이디>.github.io/<저장소>/` 주소를 **아이폰 Safari → 공유 → 홈 화면에 추가** → 「3Track」 앱처럼 실행

> 자동 실행: **FAST** 매시 `05·20·35·50분`, **FULL** 매시 `00분` (`.github/workflows/scan.yml`의 cron 2개 · `concurrency`로 동시 실행 방지).

---

## 0. 폴더 구조

```
3track-app/
├── .github/workflows/scan.yml   # FAST(15분) + FULL(매시) 스캔 → 커밋 → GitHub Pages 배포
├── scanner/
│   ├── scan.py                  # 메인(평가·알림·JSON 저장) · --mode fast|full
│   ├── discovery.py             # 전 시장 동적 발굴(코인 $5M+ · 미장 스크리너 $100M+ · 국장 252+ + Naver 랭킹)
│   ├── indicators.py            # 3Track v3.2 계산식 (BB·RSI·0.705·스윙·돌파)
│   └── sources.py               # 바이비트 → OKX SWAP 자동 대체 · Yahoo 차트/스크리너 · Naver 랭킹
├── config/
│   ├── watchlist.json           # 관심종목 · 설정 (여기만 고치면 됩니다)
│   ├── krx_universe.json        # 국장 정적 유니버스 252종 (18개 섹터 · .KS/.KQ)
│   └── us_core_seed.json        # 미장 코어 시드 109종 (대형·중형주)
├── state/alerted.json           # 중복 알림 방지 기록 (자동 관리)
├── web/                         # PWA (GitHub Pages에 그대로 배포)
│   ├── index.html · styles.css · app.js
│   ├── manifest.json · sw.js
│   ├── icons/ (icon-180/192/512.png)
│   └── data/
│       ├── latest.json          # 최근 스캔 결과 (자동 갱신 · FAST/FULL)
│       └── latest_full.json     # 마지막 FULL 스캔 결과 (자동 갱신 · FULL 때만)
├── .env.example                 # 로컬 테스트용 환경변수 예시
├── .gitignore                   # .env · 캐시 제외
└── README.md
```

파이썬 **표준 라이브러리만** 사용합니다. 설치할 패키지가 없습니다(파이썬 3.10 이상).

---

## 1. 이 앱이 따르는 3Track v3.2 규칙 (v3.3에서도 그대로)

- **이동평균 기반 추세 표기·필터 없음** (`정배열`·`역배열`·`EMA`·`데드크로스` 없음)
- 표기 약속: **🔵 종목 | 🔴 현재가 | 🟢 0.705**
- **국장·미장 기준봉**: 국장 `+5%↑` / 미장 `+4%↑` **양봉** → `0.705 = 고점 − 0.705 × (고점 − 저점)` · **20거래일 유효**
  - 기준봉 저점 또는 `−5%` 아래로 깨지면 **💀 기준봉 깨짐** 으로 자동 해제, 20일 지나면 **⏳ 기준봉 대기**
  - 장중에 오늘 봉이 조건을 돌파 중이면 **⚡ 장중 잠정** `0.705` 점선
- **일봉 BB(20, 2)**:
  - `0.705` > BB 중단 → **⛔ 중단위 패스**(후보 제외)
  - `0.705` ≤ BB 하단 × 1.03 → **⭐ BB하단 A+**
- **코인**: **4H 24봉 스윙** 기준 `0.705`(저점이 먼저면 롱 · 고점이 먼저면 숏) + 일봉 BB 중단으로 방향 판정
  - **👍 롱 순방향 / 👍 숏 순방향 / ⚠️ 역추세 주의**
  - **▲ 코인 안착**(일봉 기준): 120일 고점 대비 `−25%↓` + 거래량 `1.5배↑` + 일봉 BB 중단 상향 돌파 양봉
  - **▲ 서진시스템형 돌파**(국장·미장): `−35%↓` + 거래량 `2배↑` + 일봉 BB 중단 상향 돌파 양봉
- **파동축소**: 5일 진폭 < 직전 15일 진폭일 때, 최근 5일 vs 직전 15일 평균 거래량 비교 → **👍 에너지 응축 / ⚠️ 거래량 감소**
- **RSI(14)**: `≤ 30` 과매도 · `≥ 70` 과열 표시
- **TP/SL 프리셋**: `+7% / −3.5%` · `+10% / −5%` (알림에는 두 프리셋 모두, 웹앱은 버튼으로 전환)
- 알림 맨 아래에 **`15M MSS / 1H 종가 마감 확인 후 대응`** 리마인더 고정

### v3.3에서 새로 정한 「발굴 규칙」

| 시장 | 유니버스(발굴) | 유동성 필터 | 비고 |
|---|---|---|---|
| 코인 | 바이비트 선물 tickers 전체 → 막히면 **OKX SWAP** 전체 | **24h 거래대금 `$5M+`** USDT 무기한 선물 | 관심종목은 거래대금과 무관하게 **항상 포함** |
| 국장 | `krx_universe.json` **252종**(18섹터) + **Naver 시총 상위 30·급등 상위 30**(KOSPI·KOSDAQ) | 없음 | Naver가 막히면 정적 풀만으로 자동 폴백 |
| 미장 | Yahoo predefined screeners 5종(`most_actives`·`day_gainers`·`day_losers`·`small_cap_gainers`·`undervalued_growth_stocks`) + 코어 시드 109종 + 관심종목 | **20일 평균 달러 거래대금 `$100M+`** 또는 **최근 1일 `$100M+`** | 스크리너 quote로 확실히 미달인 종목은 차트 조회 전 사전 제외 |

- **관심종목(`config/watchlist.json`)은 유동성 필터·랭킹 밖이어도 항상 스캔하고 항상 알림 대상**입니다 (웹앱에 `★ 관심종목` 배지).
- 동적 발굴 종목도 `max_alerts_per_run` 안에서 우선순위(진입권 → 돌파 → A+ 후보 → 장중 잠정 · 관심종목 우선 · 0.705에 가까운 순)로 알림을 보냅니다.

---

## 2. 준비물

- **GitHub 계정** (무료) — 스캔·알림·웹앱 배포를 다 해 줌
- **텔레그램 계정** — 알림 받을 곳
- (처음 업로드할 때만) PC 브라우저 또는 GitHub Desktop 앱

> v3.3은 FULL(매시) + FAST(15분)로 Actions를 꽤 씁니다(월 약 7,000~8,000분). **Public 저장소는 Actions·Pages가 무료 무제한**이라 꼭 Public으로 만드세요. Private 저장소는 무료 분(월 2,000분)을 금방 넘기니 `.github/workflows/scan.yml`의 cron을 줄이거나 FULL을 하루 몇 번만 돌리세요.

---

## 3. 5단계 설치 (자세히)

### 1단계 · GitHub 저장소 만들기 + 파일 올리기

1. <https://github.com/new> → Repository name `3track` → **Public** 선택 → Create repository
   - Public 저장소가 무료 Actions·Pages에 가장 편합니다. (봇 토큰은 아래 Secrets에만 저장되고 저장소 파일에는 없습니다)
2. `3track-v3.3-fullmarket-webapp-telegram.zip`을 압축 해제하고, **`3track-app` 폴더 안의 내용물**을 저장소에 올립니다.
   - **가장 쉬운 방법**: [GitHub Desktop](https://desktop.github.com) 설치 → `File → Add local repository` → 압축 푼 `3track-app` 선택 → `Publish repository` (Public 체크)
   - **브라우저만으로**: 저장소 → `Add file → Upload files` → `scanner`, `config`, `state`, `web`, `README.md`, `.env.example`, `.gitignore` 를 드래그 → Commit
     - ⚠ 맥 파인더는 `.github` 같은 숨김 폴더를 웹 업로드에서 빼먹습니다. 그럴 땐 저장소에서 `Add file → Create new file` → 파일 이름에 `.github/workflows/scan.yml` 입력 → 압축 푼 파일의 `.github/workflows/scan.yml` 내용을 그대로 붙여넣기 → Commit. (GitHub Desktop을 쓰면 자동 포함)
3. 저장소 `Settings → General → Default branch` 가 `main` 인지 확인합니다. (보통 `main`)

### 2단계 · 텔레그램 봇 만들기 (토큰 · Chat ID)

1. 텔레그램에서 **@BotFather** 검색 → 대화 → `/newbot` → 봇 이름·유저네임 입력(유저네임은 `bot`으로 끝나야 함)
2. 받은 토큰(`123456789:AA...`)을 메모 → `TELEGRAM_BOT_TOKEN`
3. 방금 만든 봇을 열어 **Start** (`/start`) — DM 알림은 먼저 봇과 대화를 시작해야 옵니다
4. PC 브라우저에서 `https://api.telegram.org/bot<토큰>/getUpdates` 열기 → `"chat":{"id":123456789` 의 숫자 → `TELEGRAM_CHAT_ID`
   - 그룹방으로 받으려면: 봇을 그룹에 초대 → 그룹에서 `/start` 입력 → 같은 주소에서 `chat.id`(음수, `-100…`) 복사 (그룹에서 봇이 메시지를 보낼 수 있어야 함)

### 3단계 · GitHub Secrets 등록 (토큰 보안)

저장소 → `Settings → Secrets and variables → Actions → New repository secret`

| Name | Secret |
|---|---|
| `TELEGRAM_BOT_TOKEN` | 2단계 봇 토큰 |
| `TELEGRAM_CHAT_ID` | 2단계 chat id |

- Secrets 값은 저장소 파일·로그에 보이지 않습니다. `.env` 파일은 `.gitignore`에 있어 커밋되지 않습니다.
- 코드에는 토큰·chat id가 **한 글자도** 들어 있지 않습니다.

### 4단계 · Actions 켜기 + GitHub Pages 열기

1. 저장소 → **Actions** 탭 → 「3Track v3.3 스캔 (15분 FAST · 매시 FULL)」 선택 → `Run workflow`
   - `mode`: **`full`**(전 시장) 또는 `fast`(관심종목+코인 $5M+) 선택
   - `dry_run` **체크** → Run workflow → 로그에서 `===== 텔레그램 알림 미리보기 =====` 부분으로 알림 문구 확인 (이때는 발송 안 함)
2. 다시 `Run workflow` → `dry_run` 해제 → 실행 → 텔레그램에 첫 알림 수신
   - 보낼 신호가 없으면 메시지가 안 올 수 있습니다. 로그의 `알림: 트리거 N건` 을 보고, 바로 테스트하려면 `force`를 체크하세요
3. 저장소 → `Settings → Pages` → **Build and deployment → Source: GitHub Actions** 로 바꿉니다
4. Actions 탭에서 「3Track v3.3 스캔 (15분 FAST · 매시 FULL)」 을 한 번 실행(또는 15분 대기) → 로그 맨 아래 배포 주소 확인:
   `https://<아이디>.github.io/<저장소이름>/`
5. 아이폰 **Safari**로 그 주소 열기 → 공유 버튼 → **홈 화면에 추가** → 「3Track」 앱처럼 실행됩니다

이제 자동으로:

```
매시 00분  FULL : 전 시장 동적 스크리닝 → latest.json · latest_full.json · alerted.json 커밋 → Pages 배포 → 텔레그램
매시 05·20·35·50분 FAST : 관심종목 + 코인 $5M+ → latest.json 커밋 → Pages 배포 → 텔레그램
```

- GitHub 무료 Actions의 cron은 서버 부하에 따라 **5~15분 늦게** 돌 수 있습니다
- `.github/workflows/scan.yml` 이 스캔 → 커밋 → 배포를 **한 워크플로 안에서** 처리합니다 (Actions가 `GITHUB_TOKEN`으로 커밋해도 Pages가 바로 최신으로 배포되도록)
- `concurrency: group: "3track-scan"` 으로 두 실행이 겹쳐도 동시에 돌지 않습니다 (FAST cron을 `5-59/15`로 두어 정각 FULL과 겹치지 않게 했습니다)

### 5단계 · 관심종목 편집 & 로컬 테스트

#### 방법 A — 폰 웹앱에서 편집 → 내보내기

1. 웹앱 → **✏️ 편집** → 종목 추가/제거 · `⚠ 메모 수정` · 🔔/🔕 알림 ON/OFF
2. **⬇ watchlist.json 내보내기** → 파일 저장(아이폰은 파일 앱에 저장)
3. GitHub 저장소 → `config/watchlist.json` 열기 → 연필(✏️) → 내용 전체를 내보낸 JSON으로 바꾸고 Commit
   - 또는 저장소 → `Add file → Upload files` 로 `watchlist.json` 덮어쓰기
4. 다음 스캔부터 서버 관심종목·텔레그램 알림에 반영됩니다
- **⬆ 가져오기**로 기존 `watchlist.json`을 불러올 수도 있습니다
- 화면의 추가·메모·알림 토글은 그 기기의 `localStorage`에 먼저 저장됩니다

#### 방법 B — `config/watchlist.json` 직접 수정

```jsonc
{
  "settings": {
    "max_spike_age": 20,        // 기준봉 유효기간(거래일)
    "spike_pct_krx": 5.0,       // 국장 기준봉 등락률(%)
    "spike_pct_us": 4.0,        // 미장 기준봉 등락률(%)
    "coin_swing_len": 24,       // 코인 스윙 봉 수(4H 24봉)
    "sl_invalidate_pct": 5.0,   // 기준봉 깨짐 손절 %
    "cooldown_hours": 12,       // 중복 알림 쿨다운(시간)
    "touch_band_pct": 1.0,      // 0.705 진입권 폭(±%)
    "default_preset": "7/3.5",
    "crypto_min_turnover_usd": 5000000,   // 코인 발굴 최소 24h 거래대금($)
    "us_min_dollar_vol_usd": 100000000,   // 미장 발굴 최소 달러 거래대금($)
    "fast_crypto_top_n": 0,               // 0=FAST에서도 코인 $5M+ 전부 / N=관심종목+상위 N종만
    "us_screener_ids": ["most_actives", "day_gainers", "day_losers", "small_cap_gainers", "undervalued_growth_stocks"],
    "naver_krx_dynamic": true,            // Naver 시총·급등 랭킹 동적 추가(실패 시 자동 폴백)
    "naver_marketvalue_n": 30,
    "naver_gainers_n": 30,
    "max_alerts_per_run": 15              // 회차당 텔레그램 알림 상한(0=무제한)
  },
  "crypto": [ { "symbol": "BTCUSDT", "name": "BTC", "alert": true, "note": "" } ],
  "krx":    [ { "symbol": "005930.KS", "name": "삼성전자", "alert": true, "note": "" } ],
  "us":     [ { "symbol": "NVDA", "name": "NVDA", "alert": true, "note": "" } ]
}
```

- `crypto` 심볼: 바이비트 선물 심볼(`BTCUSDT`). OKX 대체 시 `BTC-USDT-SWAP` 로 자동 변환됩니다
- `krx` 심볼: `005930.KS`(코스피) / `403870.KQ`(코스닥)
- `alert: false` → 그 종목은 알림을 보내지 않습니다
- `note: "블록딜 312억"` → 카드와 알림에 `⚠ 주의 메모` 로 표시됩니다 (외인·기관 수급·블록딜은 무료 API에 없어 직접 메모)
- **국장 유니버스**(`config/krx_universe.json`)는 `sectors` 아래 섹터별 `{symbol, name}` 배열에 종목을 추가·삭제하면 됩니다. **미장 코어 시드**(`config/us_core_seed.json`)도 `groups` 아래 티커 배열입니다.

#### 로컬에서 돌려 보기 (PC, 선택)

```bash
cd 3track-app

python3 scanner/scan.py --mode full --dry-run   # 전 시장 동적 스캔 테스트(약 3~4분) → latest.json·latest_full.json 갱신 + 미리보기
python3 scanner/scan.py --mode fast --dry-run   # 15분 크론용 빠른 스캔(약 30~60초) → latest.json 갱신 + 미리보기
python3 scanner/scan.py --mode full --force     # 쿨다운 무시하고 강제 발송(로컬 .env 필요)

# 로컬 실발송 테스트 (.env 는 커밋 금지)
cp .env.example .env                 # TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 입력
set -a; . ./.env; set +a
python3 scanner/scan.py --mode fast

# PC에서 웹앱 미리보기 → http://localhost:8000
python3 -m http.server 8000 --directory web
```

---

## 4. 알림 · 상태 기호

| 표시 | 뜻 |
|---|---|
| 🟢 **0.705 진입권** | 0.705 부근(진입권) 터치 — 통과/순방향 후보만 |
| ⭐ **BB하단 A+** | `0.705 ≤ BB하단×1.03` 최우선 자리 (진입권이면 `⭐ BB하단 A+ · 🟢 0.705 진입권`) |
| ⭐ **BB하단 A+ 후보** | A+ 자리지만 아직 0.705 진입권까지 안 온 상태 |
| ▲ **서진시스템형 돌파** / ▲ **코인 안착** | 화살표 돌파 신호 |
| ⚡ **장중 잠정 기준봉** | 오늘 봉이 기준봉 조건을 돌파 중 (밀리면 소멸) |
| 👍 롱/숏 순방향 · ⚠️ 역추세 주의 | 코인 일봉 BB중단 방향과 4H 스윙 방향 일치 여부 |
| 👍 에너지 응축 · ⚠️ 거래량 감소 | 파동축소일 때 5일 vs 직전 15일 거래량 |
| 💀 기준봉 깨짐 · ⏳ 기준봉 대기 · ⛔ 중단위 패스 | 자동 해제 · 기준봉 없음/만료 · 0.705가 BB중단 위 |
| ★ **관심종목** (웹앱 배지) | `config/watchlist.json` 에 있는 종목 (동적 발굴 종목과 구분) |

**웹앱 상단 헤더**에 스캔 요약이 표시됩니다:

```
스캔 모드: FULL (18:02) / 코인 97 · 국장 296 · 미장 262 · BB중단 위 제외 173
```

FAST 스캔 직후에는 아래 줄에 직전 FULL 스캔 요약(`최근 FULL (18:02) / …`)이 함께 보이고, FULL에서 발굴된 종목은 `FULL 18:02 기준` 표시와 함께 유지됩니다. 카드의 `발굴` 표기는 어디서 발견된 종목인지(코인 $5M+ · 국장 풀 · 네이버 급등 · 미장 활발 …) 보여 줍니다.

**알림 문구 예시**

```
[3Track v3.3] ⭐ BB하단 A+ · 🟢 0.705 진입권 · 한미반도체
🔵 한미반도체 | 🔴 162,000원 | 🟢 162,304원
괴리 -0.2% · ✅ 롱 통과 · RSI 44.6
🎯 +7% 173,665원 / -3.5% 156,623원
🎯 +10% 178,534원 / -5% 154,188원
📌 기준봉 12/16 (+5.2%) · D+9 · 5/15일 거래량 -49.1% · 반도체
15M MSS / 1H 종가 마감 확인 후 대응 · 분석 알림(투자권유·자동매매 아님)
```

**중복 방지**: `state/alerted.json` 에 `{"종목|기준봉날짜|방향|이벤트": {"ts":…, "type":…}}` 를 저장하고, 같은 키는 `cooldown_hours`(기본 12h) 동안 한 번만 보냅니다. 30일 지난 기록은 자동 삭제. 수동 실행에서 `force`를 켜면 이 쿨다운을 무시합니다.

**회차 상한**: 전 시장을 스캔하면 한 회차에 수십 개 신호가 동시에 날 수 있어, `max_alerts_per_run`(기본 15건)으로 끊습니다. 우선순위는 `🟢 진입권 → ▲ 돌파 → ⭐ A+ 후보 → ⚡ 장중 잠정` · 같은 순위는 관심종목 먼저 · 0.705에 가까운 순. 상한에 걸린 알림은 **상태에 기록하지 않고 보류**되므로 다음 회차에 다시 후보가 되면 검사됩니다(사라진 신호는 안 옵니다). `0`으로 두면 무제한.

---

## 5. 알아 둘 한계 · 보완

- **실행 시간**: FULL 약 3~4분(코인 97 × 3봉 + 주식 약 575종 차트) · FAST 약 30~60초. 워크플로 타임아웃 20분
- **주식 시세**: 무료 Yahoo Finance 차트 API(일봉 6개월). **최대 약 15분 지연**될 수 있습니다. 요청 간격(0.35초)·재시도·짧은 캐시로 차단을 줄입니다
- **코인 시세**: 바이비트 선물 공개 API(무료·키 불필요) 우선. **지역 차단(예: 미국 러너) 등으로 막히면 OKX SWAP 공개 API로 자동 대체**합니다. 웹앱 배너와 로그에 출처가 표시됩니다(OKX 대체 중에는 펀딩비 FR 없음)
- **OKX SWAP에는 토큰화 주식·금·지수 무기한 선물도 섞여 있습니다**(예: NVDA-USDT-SWAP·XAU-USDT-SWAP). 거래대금 $5M+ 기준을 통과하면 코인 탭에 함께 나옵니다
- **국장 동적 발굴**: Naver 모바일 랭킹(시총 상위·상승률 상위)을 씁니다. 거래량 순위 API는 공개 접근이 막혀 있어 시총·급등 랭킹으로 대신합니다. Naver가 막히거나 형식이 바뀌면 **정적 252종 풀만으로 자동 폴백**합니다
- **미장 유동성 사전 제외**: 스크리너 quote의 평균 거래량×가격이 $100M에 한참 못 미치면 차트 조회를 생략합니다(시간 절약). 경계선 종목은 차트 일봉으로 20일 평균·최근 1일 달러 거래대금을 정확히 다시 판정합니다
- **휴장일**: 주말·휴장일엔 그 시장을 `주말 휴장 · 최근 거래일 종가 기준` / `휴장일(추정)` 으로 표시하고, 장 시작 전에는 `장 시작 전 · 최근 거래일 종가 기준`으로 표시합니다
- **무료 API에 없는 것**: 외인·기관 수급, 프로그램 비차익, 블록딜·악재 뉴스 → `⚠ 주의 메모`로 직접 표시
- **보안**: `TELEGRAM_BOT_TOKEN`·`TELEGRAM_CHAT_ID` 는 GitHub Secrets 또는 로컬 `.env` 에만. 코드·저장소 파일에 값 없음
- **면책**: 모든 표시·알림은 차트 구조 분석이며 투자권유·자동매매가 아닙니다

---

## 6. 자주 묻는 질문

- **Actions가 빨간 X로 실패해요**
  - `deploy-pages` 실패 → `Settings → Pages → Source: GitHub Actions` 를 안 켠 경우입니다
  - `스캔 실행` 실패 → 로그 확인: Secret 이름 오타(`TELEGRAM_BOT_TOKEN`), 토큰 401 오류, Yahoo 일시 429(다시 실행하면 대개 해결)
  - FULL 실행이 20분을 넘으면 → Yahoo가 느려진 경우이니 다시 실행하거나 `krx_universe.json`·시드 규모를 줄이세요
- **텔레그램 알림이 너무 많이 와요 / 너무 안 와요**
  - 많을 때: `settings.max_alerts_per_run` 을 5~8로 낮추거나 `crypto_min_turnover_usd`·`us_min_dollar_vol_usd` 를 올려 후보를 줄이세요
  - 안 올 때: 봇과 `/start`를 했는지, `TELEGRAM_CHAT_ID`가 그 대화의 id인지 확인. Actions 로그의 `알림: 트리거 N건 · 발송 M건 · 쿨다운 건너뜀 K건 · 회차 상한 보류 D건` 확인. 같은 기준봉으로 이미 받은 게 있으면 12시간 동안은 안 옵니다 → `force` 체크로 테스트
- **웹앱이 옛 데이터를 보여요**
  - 새로고침 ↻ 버튼(또는 앱을 다시 열면 5분 이상 지난 데이터는 자동 갱신), Actions의 커밋 단계 성공 여부 확인
- **관심종목을 늘리고 싶어요**
  - 웹앱 편집 → 내보내기 → `config/watchlist.json` 덮어쓰기 (또는 파일 직접 수정). 관심종목은 유동성 필터와 무관하게 항상 스캔되므로 소형주·저거래 종목도 추가할 수 있습니다
- **스캔 간격·모드를 바꾸고 싶어요**
  - `.github/workflows/scan.yml` 의 `cron` 2개(`5-59/15 * * * *` FAST · `0 * * * *` FULL)를 수정하세요. FULL을 하루 몇 번만 원하면 `0 */6 * * *` 처럼 바꾸면 됩니다
