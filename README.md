# 🎙️ younggo-voice-api

영고 · 말문클릭 · 플레이온 · 배틀링고 AI 아바타용 **성우급 자연스러운 무료 음성 합성 API**(`/api/tts`),
**무료/유료 2트랙 LLM 라우터**(`/api/tutor`), 그리고 앱이 꺼져 있어도 알림이 오는 **0원 Web Push(VAPID) 발송 서버**(`/api/push`)입니다.
[Edge-TTS](https://github.com/rany2/edge-tts)(Microsoft Edge 읽기 엔진)를 **Vercel 서버리스 함수**로 감싸서,
음성은 API 키도 사용료도 없이 한국어·영어 MP3로 돌려주고, LLM은 서버에 둔 키로만 불러 브라우저에 키가 내려가지 않습니다.

- 음성 테스트 콘솔: `/`
- AI 대화(LLM) 테스트 콘솔: `/tutor.html`
- 웹 푸시 테스트 콘솔: `/push.html`

[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https://github.com/henry88587113-tech/younggo-voice-api)

---

## 1. Vercel 1클릭 배포

1. 위 **Deploy with Vercel** 버튼을 누릅니다.
2. Vercel 로그인(GitHub 계정) 후 저장소 이름을 그대로 두고 **Deploy**를 누릅니다.
3. 1~2분 뒤 `https://<프로젝트명>.vercel.app` 주소가 나옵니다.
   - `/` → 브라우저 테스트 콘솔
   - `/api/tts?text=안녕하세요` → MP3 음성

> 무료(Hobby) 플랜만으로 동작합니다. 카드 등록 없이 배포·사용 가능합니다.
> 함수 응답은 4.5MB 이내이므로 500자 문장도 충분합니다.

## 2. 브라우저에서 바로 테스트

배포된 주소(또는 로컬 `http://localhost:8000`)를 열면:

- **하늘 / 인준** (한국어), **Ava / Guy** (영어) 샘플 버튼 → 누르면 바로 재생
- 문장 입력 + 성우 선택 + 속도 선택 + `▶️ 성우 목소리 듣기`
- 오디오 플레이어와 실제 요청 API 주소 표시

## 3. API 사용법

```
GET https://<프로젝트명>.vercel.app/api/tts
```

| 파라미터 | 필수 | 설명 |
|---|---|---|
| `text` | ✅ | 읽을 문장 (URL 인코딩, **최대 500자**) |
| `voice` | | 성우 보이스. 기본값 한국어 `ko-KR-SunHiNeural`, 영어 `en-US-AvaMultilingualNeural` |
| `lang` | | `ko` 또는 `en`. 생략하면 **한글 포함 여부로 자동 판별** |
| `rate` | | 속도. 기본 `+0%`, 예: `-20%`, `+10%` |
| `pitch` | | 음높이. 기본 `+0Hz`, 예: `-20Hz` |

**응답**

```
Content-Type: audio/mpeg
Cache-Control: public, max-age=86400, s-maxage=86400
Access-Control-Allow-Origin: *
Access-Control-Allow-Methods: GET, OPTIONS
```

`text` 없이 호출하면 서비스 정보·보이스 목록을 JSON으로 돌려줍니다(배포 확인용).
`OPTIONS`(preflight)는 200 OK로 응답합니다.

### 예시

```bash
# 한국어 (파일로 저장)
curl -o hello.mp3 "https://<프로젝트명>.vercel.app/api/tts?text=안녕하세요%20반갑습니다&voice=ko-KR-SunHiNeural"

# 영어 · 조금 느리게
curl -o hello-en.mp3 "https://<프로젝트명>.vercel.app/api/tts?text=Welcome%20to%20Younggo&lang=en&rate=-10%25"
```

```html
<!-- 웹(말문클릭·영고)에서 바로 재생 -->
<audio id="tts" controls></audio>
<script>
  const text = "오늘도 즐겁게 한국어를 배워 볼까요?";
  document.getElementById('tts').src =
    "https://<프로젝트명>.vercel.app/api/tts?text=" + encodeURIComponent(text) +
    "&voice=ko-KR-SunHiNeural&rate=%2B0%25";
</script>
```

```js
// fetch로 받아 재생 (에러 메시지 확인 가능)
const url = "/api/tts?text=" + encodeURIComponent("Hello, I am Ava.") + "&voice=en-US-AvaMultilingualNeural";
const res = await fetch(url);
if (!res.ok) throw new Error((await res.json()).message);
new Audio(URL.createObjectURL(await res.blob())).play();
```

```python
# 플레이온 · 학원 서버에서 (requests)
import requests
r = requests.get("https://<프로젝트명>.vercel.app/api/tts", params={
    "text": "안녕하세요, 오늘 수업은 오후 세 시에 시작합니다.",
    "voice": "ko-KR-SunHiNeural", "rate": "+0%",
}, timeout=30)
r.raise_for_status()
open("notice.mp3", "wb").write(r.content)   # audio/mpeg
```

## 4. AI 대화 LLM 라우터 `/api/tutor` · 무료/유료 2트랙

영고 · 말문클릭 · 플레이온의 AI 아바타 대화가 **브라우저에 키를 두지 않고** 이 서버를 통해 LLM을 부릅니다.

- **무료 트랙(테스트·5회 체험)**: `Groq 무료(gpt-oss-120b)` → `Groq 무료 백업(gpt-oss-20b)` → `Gemini 무료(gemini-3.5-flash-lite)` → (키가 있으면) `OpenRouter 무료`
  429(한도 초과)·5xx·타임아웃이면 **다음 제공자로 자동 백업**하고, 전부 실패하면 `fallback: true` 로 돌려줘 화면이 멈추지 않습니다.
- **유료 트랙(유료 회원)**: `GEMINI_PAID_KEY` → `GROQ_PAID_KEY` 우선. **유료 키가 아직 없으면 무료 트랙으로 안전 폴백**합니다(요금 폭탄 방지).
- **2026-12-23 ₩0 잠금(기본값)**: `ALLOW_PAID_TIER` 환경변수가 없으면 **유료 키가 설정돼 있어도 무료 트랙만** 사용합니다. `tier: "paid"` 요청도 무료 트랙(Groq 무료 → Gemini 무료)으로 내려가고 응답에 `paid_locked: true`, `tier_used: "free"` 가 찍힙니다. 유료 트랙은 `ALLOW_PAID_TIER=1` 을 Vercel 환경변수에 명시적으로 넣은 뒤에만 켜집니다.

### 요청

```http
POST /api/tutor
Content-Type: application/json

{
  "site": "younggo",              // younggo | malmun | playon
  "tier": "free",                 // free | paid
  "lang": "en",                   // en | ko
  "messages": [
    { "role": "user", "content": "I go to school yesterday." }
  ],
  "systemPrompt": "…",            // 선택 · 사이트가 직접 만든 지시문(없으면 사이트 기본 지시문)
  "outputMode": "canonical",      // canonical(기본) | raw
  "maxTokens": 450                // 선택 · 최대 800
}
```

`messages` 대신 기존 형식도 그대로 받습니다: `{ "history": [{ "role": "student", "text": "…" }], "studentText": "…" }`

### 응답 (200 · 실패해도 같은 모양)

```json
{
  "ok": true,
  "tier": "free",
  "tier_used": "free",
  "provider": "groq",
  "model": "openai/gpt-oss-120b",
  "reply": "Almost! Let's fix the tense.",
  "correction": {
    "original": "I go to school yesterday.",
    "corrected": "I went to school yesterday.",
    "issues": [{ "from": "go", "to": "went", "why": "어제 일이니까 과거형 went를 써요." }],
    "hasIssues": true
  },
  "tip": "yesterday가 있으면 동사는 과거형!",
  "nextQuestion": "What did you do at school yesterday?",
  "fallback": false,
  "degraded": false,
  "latency_ms": 720,
  "attempts": [{ "provider": "groq", "model": "openai/gpt-oss-120b", "status": 200, "ms": 700 }],
  "usage": { "prompt_tokens": 120, "completion_tokens": 90 },
  "site": "younggo",
  "lang": "en",
  "extra": { "reply_ko": "…", "chips": ["…"] }
}
```

| 필드 | 뜻 |
|---|---|
| `ok` | 답을 받았는지. `false` 면 사이트는 내장 엔진으로 이어 가면 됩니다. |
| `fallback` | 1순위가 아니라 **백업 제공자**가 답했는지(`true`), 또는 전부 실패(`true` + `ok:false`) |
| `degraded` | 모든 제공자가 실패했는지 |
| `attempts` | 시도한 제공자별 결과(상태·소요 ms) — 왜 백업으로 갔는지 그대로 보입니다 |
| `extra` | 사이트가 자체 규격을 쓸 때의 추가 필드(`reply_ko`, `chips` 등) |
| `server_time` | 이 요청을 처리한 한국 시각(`iso`·`ko`·`en`·`time_ko`·`time_en`) — 같은 값이 시스템 지시문 `[CURRENT TIME …]` 블록에도 들어갑니다 |

> **현재 한국 시각 주입 (v1.5.0, 2026-12-26)** — 모든 요청(기본 지시문 · 사이트가 보낸 `systemPrompt` · `outputMode:"raw"` 포함)의 시스템 지시문 끝에
> `[CURRENT TIME — 현재 한국 시각 · Asia/Seoul, UTC+9]` 블록을 매 요청마다 붙입니다. 그래서 어느 사이트에서 `"오늘 무슨 요일이야?"`·`"What day is today?"`를 물어도
> `2026년 12월 26일 토요일` / `Saturday, December 26, 2026`처럼 오늘 날짜를 정확히 답합니다.

`GET /api/tutor` 는 키 값 없이 **설정 상태와 트랙 순서**를 알려 줍니다(배포 확인용).

```bash
curl -s https://younggo-voice-api.vercel.app/api/tutor | jq .tracks,.providers

curl -s https://younggo-voice-api.vercel.app/api/tutor \
  -H 'Content-Type: application/json' \
  -d '{"site":"younggo","tier":"free","lang":"en","messages":[{"role":"user","content":"I go to school yesterday."}]}'
```

실측(2026-12-16, 무료 트랙): 첫 응답 **0.68~0.93초**, `provider: groq`, `model: openai/gpt-oss-120b`.

### 무료 한도 (2026-12-16 실측 · Groq 공식 문서)

| 제공자 | 무료 한도 | 비고 |
|---|---|---|
| Groq `openai/gpt-oss-120b` | **10 RPM · 100 RPD** · 8K TPM · 200K TPD | 응답 0.3~0.9초, 가장 빠름 |
| Groq `openai/gpt-oss-20b` | 10 RPM · 100 RPD · 8K TPM · 200K TPD | 1순위가 막힐 때 같은 키로 백업 |
| Gemini `gemini-3.5-flash-lite` | 하루 500회 | 503(혼잡)·13초 지연이 종종 있음 → 그래서 Groq이 1순위 |

즉 무료 트랙으로 **하루 대략 200~700턴**입니다(요청 1턴 ≈ 1,000토큰). 5회 체험·소규모 테스트에는 충분하지만
학원 규모로 쓰려면 유료 키(`GEMINI_PAID_KEY`/`GROQ_PAID_KEY`)를 넣어 `tier: "paid"` 로 보내야 합니다.
한도 값은 Vercel 환경변수가 아니라 각 콘솔의 요금제에서 바뀌므로, 늘리려면 Groq/Google 콘솔에서 플랜을 올립니다.

### 환경변수 (Vercel → Settings → Environment Variables)

키는 **서버에만** 두고 소스·번들·응답에 넣지 않습니다.

| 이름 | 필수 | 설명 |
|---|---|---|
| `GROQ_FREE_API_KEY` | 무료 트랙 | [console.groq.com](https://console.groq.com/keys) 에서 무료 발급 |
| `GEMINI_FREE_KEY` | 무료 백업 | Google AI Studio 무료 키 (`GEMINI_FREE_LIVE_KEY` 라는 이름도 인식) |
| `OPENROUTER_FREE_KEY` | 선택 | 있으면 `:free` 모델을 마지막 백업으로 추가 |
| `GEMINI_PAID_KEY` | 유료 트랙 | 유료 회원용 Gemini 키 (`ALLOW_PAID_TIER=1` 잠금 해제 시에만 사용) |
| `GROQ_PAID_KEY` | 유료 트랙 | 유료 회원용 Groq 키 (`ALLOW_PAID_TIER=1` 잠금 해제 시에만 사용) |
| `ALLOW_PAID_TIER` | 선택(잠금) | **기본값 꺼짐 = 유료 트랙 잠금(₩0).** `1`/`true`/`yes`/`on` 일 때만 유료 트랙 사용 |
| `GROQ_FREE_MODEL` / `GROQ_FREE_MODEL_BACKUP` | 선택 | 기본 `openai/gpt-oss-120b` / `openai/gpt-oss-20b` |
| `GEMINI_FREE_MODEL` / `GEMINI_PAID_MODEL` | 선택 | 기본 `gemini-3.5-flash-lite` / `gemini-3.8-flash` |

> ⚠️ `llama-3.3-70b-versatile` 은 Groq에서 **은퇴**했습니다(2026-12-16 확인). Groq 무료 채팅 모델은
> `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`, `allam-2-7b` 입니다.
> gpt-oss 계열은 추론 토큰이 `max_tokens` 를 잡아먹어 JSON이 잘리므로 서버가 `reasoning_effort: low` 를 함께 보냅니다.

### 사이트에서 부르는 법 (기존 Gemini 직접 호출 → 서버 경유)

기존 `geminiTutor.js` 처럼 **사이트가 자기 지시문·JSON 규격을 그대로 쓰고 싶으면** `outputMode: "raw"` 로 보내고
받은 `data` 를 지금 정규화 함수에 그대로 넘기면 됩니다(지시문을 서버가 건드리지 않음).

```js
// src/lib/tutorApi.js 예시 — 키 없이 서버로만 호출
const TUTOR_API = 'https://younggo-voice-api.vercel.app/api/tutor';

export async function requestTutor({ site, tier, lang, history, studentText, systemPrompt }) {
  const messages = (history || []).slice(-10).map((m) => ({
    role: m.role === 'student' ? 'user' : 'assistant',
    content: String(m.text || '').slice(0, 800),
  }));
  const res = await fetch(TUTOR_API, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ site, tier, lang, messages, systemPrompt, outputMode: 'raw', maxTokens: 520 }),
  });
  const data = await res.json();
  if (!data.ok) return { ok: false, reason: data.error?.code || 'fallback', message: data.error?.message };
  return { ok: true, provider: data.provider, model: data.model, fallback: data.fallback, ...data.data };
}
```

- 응답 규격을 서버 표준(`reply` / `correction` / `tip` / `nextQuestion`)으로 통일해도 되면 `outputMode` 를 빼면 됩니다.
- 무료 5회 체험은 지금처럼 **사이트에서** 세고, 5회를 넘기면 `tier: 'paid'` 로 보내면 됩니다(유료 키가 없으면 자동으로 무료 트랙).

### 안전장치

- 요청당 토큰 상한 `max_tokens 450`(최대 800), 제공자 1곳당 6초·전체 9초 예산 → 통화가 길게 멈추지 않습니다.
- CORS `Access-Control-Allow-Origin: *`, `OPTIONS` 프리플라이트 200.
- 본문 200KB 제한, 잘못된 JSON은 `400 bad_json`.
- 서버는 어떤 응답에도 키 값을 담지 않습니다.

## 5. 성우(보이스) 목록

| 언어 | voice | 이름 · 성별 | 추천 용도 |
|---|---|---|---|
| 한국어 | `ko-KR-SunHiNeural` | 선희 · 여성 | 말문클릭 **하늘**, 기본값 |
| 한국어 | `ko-KR-InJoonNeural` | 인준 · 남성 | 말문클릭 **인준** |
| 한국어 | `ko-KR-HyunsuMultilingualNeural` | 현수 · 남성 | 한/영 섞인 문장 |
| 한국어 | `ko-KR-JiMinNeural` | 지민 · 여성 | 또렷한 낭독체 |
| 한국어 | `ko-KR-SeoHyeonNeural` | 서현 · 여성 | 부드러운 대화체 |
| 한국어 | `ko-KR-BongJinNeural` | 봉진 · 남성 | 차분한 낭독체 |
| 영어 | `en-US-AvaMultilingualNeural` | Ava · 여성 | 다국어, 기본값 |
| 영어 | `en-US-GuyNeural` | Guy · 남성 | 또렷한 대화체 |
| 영어 | `en-US-JennyNeural` | Jenny · 여성 | 친근한 대화체 |
| 영어 | `en-US-EmmaMultilingualNeural` | Emma · 여성 | 다국어 |
| 영어 | `en-US-AndrewMultilingualNeural` | Andrew · 남성 | 다국어 |
| 영어 | `en-GB-SoniaNeural` | Sonia · 여성 | 영국식 발음 |

Edge-TTS의 다른 보이스도 `voice` 값만 바꾸면 사용할 수 있습니다(형식: `ko-KR-SunHiNeural`).
전체 목록은 `edge-tts --list-voices`로 확인할 수 있습니다.

## 6. 로컬에서 실행

```bash
pip install -r requirements.txt
python dev.py            # http://localhost:8000
python dev.py 9000       # 포트 지정
```

`dev.py`는 Vercel 없이 `api/tts.py`(실제 배포되는 함수 그대로)와 `public/`을 함께 띄웁니다.

## 7. 프로젝트 구조

```
younggo-voice-api/
├─ api/
│  ├─ app.py            # Vercel 엔트리포인트 — 경로를 tts/tutor/push 로 나눔
│  ├─ tts.py            # 성우 음성 합성 함수 (/api/tts)
│  ├─ tutor.py          # Free/Paid 2트랙 LLM 라우터 (/api/tutor)
│  └─ push.py           # 0원 Web Push(VAPID) 발송 서버 (/api/push)
├─ public/
│  ├─ index.html        # 음성 테스트 콘솔
│  ├─ tutor.html        # AI 대화(LLM) 테스트 콘솔
│  ├─ push.html         # 웹 푸시 테스트 콘솔
│  └─ push-sw.js        # 서비스워커 예시
├─ tests/
│  ├─ test_tutor.py     # 라우터 단위 테스트(모의 응답·폴백 체인 22개)
│  └─ test_push.py      # 푸시 단위·HTTP 테스트(40개 · 모의 발송)
├─ vercel.json          # / → index.html
├─ pyproject.toml       # [tool.vercel] entrypoint = "api.app:handler"
├─ requirements.txt     # edge-tts==7.4.2, pywebpush==2.5.0
└─ dev.py               # 로컬 미리보기 서버
```

### 테스트

```bash
python3 -m unittest discover -s tests -v   # 62개 · 실제 API/푸시 발송 없음
```

`GROQ_FREE_API_KEY` · `GEMINI_FREE_KEY` 를 환경변수로 두고 `python3 dev.py` 로 띄우면
`http://localhost:8000/tutor.html` 에서 실제 대화까지 확인할 수 있습니다.

## 8. 참고

- 음성 합성은 Microsoft Edge 읽기 엔진을 사용합니다. 개인·교육용으로는 무료로 쓰기 좋지만,
  대량 트래픽이나 상업적 대규모 사용은 Microsoft 약관과 Edge-TTS의 변경에 따라 달라질 수 있습니다.
- 같은 문장은 24시간 동안 CDN에 캐시되어 반복 재생이 빠릅니다.
- 긴 문장이 필요하면 500자 이하로 나누어 여러 번 호출하세요(문장 사이는 자연스럽게 이어집니다).

## 9. 0원 Web Push 발송 서버 `/api/push`

4대 사이트(배틀링고 이식판 · 영고 · 말문클릭 · 플레이온)의 PWA가 **완전히 꺼져 있어도** 폰 상단에 알림을 띄우는
표준 Web Push(VAPID · RFC 8030 / RFC 8291 / RFC 8292 · `aes128gcm`) 발송 엔드포인트입니다.
[pywebpush](https://github.com/web-push-libs/pywebpush) 2.5.0(web-push 표준의 공식 Python 포트)을 사용하며
FCM(Chrome·Edge·삼성 인터넷) · Mozilla(Firefox) · Apple(iOS 16.4+ 홈 화면 PWA) Push 서비스로 직접 보냅니다.
Vercel 무료(Hobby) 함수 안에서 돕니다 — 서버 비용 0원.

- 웹 푸시 테스트 콘솔: `/push.html` (폰에서 열어 구독 → 테스트 알림 발송까지 한 화면)
- 서비스워커 예시: `/push-sw.js`

### Vercel 환경변수 (Settings → Environment Variables · Production/Preview/Development)

| 이름 | 값 | 설명 |
|---|---|---|
| `VAPID_PUBLIC_KEY` | base64url 공개키 (87자) | 브라우저 `pushManager.subscribe({ applicationServerKey })`용 · 공개값 |
| `VAPID_PRIVATE_KEY` | base64url 비밀키(32바이트 raw) 또는 PEM | **비밀값** — Vercel 환경변수에만 둡니다 |
| `VAPID_SUBJECT` | `mailto:henry88587113@gmail.com` | VAPID 연락처 (RFC 8292 claim) |
| `PUSH_ADMIN_SECRET` | 무작위 43자 | `X-Push-Secret` 헤더로 보내는 관리자 시크릿 **비밀값** |
| `PUSH_SECRET_<SITE>` (선택) | 사이트별 시크릿 | 예: `PUSH_SECRET_YOUNGGO` — 있으면 함께 허용 |
| `PUSH_ALLOWED_ORIGINS` (선택) | 쉼표 구분 오리진 또는 `*` | 기본 허용: `https://henry88587113-tech.github.io`, `https://battlelingo.com`, `https://www.battlelingo.com`, `http://localhost:*` |

### 1) 공개키 받기 (브라우저 구독)

```http
GET /api/push?action=vapid
→ 200 { "ok": true, "publicKey": "BFlrc…OWA", "subject": "mailto:henry88587113@gmail.com" }
```

```js
const vapid = await (await fetch('https://younggo-voice-api.vercel.app/api/push?action=vapid')).json();
const reg = await navigator.serviceWorker.ready;
const sub = await reg.pushManager.subscribe({
  userVisibleOnly: true,
  applicationServerKey: urlBase64ToUint8Array(vapid.publicKey), // base64url → Uint8Array
});
const json = sub.toJSON(); // { endpoint, keys: { p256dh, auth } } → 사이트 DB(Firestore)에 저장
```

### 2) 알림 보내기 (관리자)

```http
POST /api/push
X-Push-Secret: <PUSH_ADMIN_SECRET>
Content-Type: application/json

{
  "title": "🔔 숙제 시간이에요",
  "body": "오늘의 단어 20개를 마저 끝내 볼까요?",
  "url": "https://henry88587113-tech.github.io/speak-young-go/#/study",
  "icon": "https://henry88587113-tech.github.io/speak-young-go/icons/icon-192.png",
  "tag": "homework-1218",
  "subscriptions": [
    { "endpoint": "https://fcm.googleapis.com/fcm/send/...", "keys": { "p256dh": "...", "auth": "..." } }
  ]
}
```

응답 (200):

```json
{
  "ok": true, "total": 2, "sent": 1, "failed": 1, "expired": 1,
  "expiredEndpoints": ["https://fcm.googleapis.com/fcm/send/gone..."],
  "results": [
    { "index": 0, "ok": true, "status": 201 },
    { "index": 1, "ok": false, "status": 410, "expired": true, "error": "HTTP 410" }
  ],
  "latency_ms": 412
}
```

- **만료 정리**: 404/410 응답은 `expiredEndpoints`에 들어갑니다. 프론트/DB가 그 endpoint 구독을 지우면 됩니다.
- **저장된 구독 목록**: 서버는 상태를 저장하지 않습니다(서버리스). 사이트 Firestore 등에 저장된 구독 배열을 읽어 `subscriptions`에 담아 보내면 됩니다. 한 번에 최대 100건.
- 본문 필드: `title`(필수 · 200자) · `body`(1000자) · `url`(https 또는 `/상대경로`) · `icon` · `badge` · `tag` · `data`(객체) · `actions`(버튼 ≤2개) · `ttl`(초 · 기본 86400 · 최대 28일) · `requireInteraction` · `renotify` · `timestamp`
- 서비스워커는 `event.data.json()`으로 위 객체를 받아 `showNotification(data.title, { body, icon, badge, tag, data: { url } })`로 띄우면 됩니다(`/push-sw.js` 예시).
- 오류: `401 unauthorized`(시크릿 없음/불일치) · `400`(title_required, subscriptions_required, too_many_subscriptions, invalid_subscription, payload_too_large 등) · `503`(vapid_not_configured, auth_not_configured) · `413`(body_too_large)

### 보안

- `X-Push-Secret`(또는 `Authorization: Bearer`)가 맞아야만 발송합니다. `PUSH_ADMIN_SECRET`이 없으면 서버가 503으로 닫힙니다(열린 릴레이 아님). 상수 시간 비교(`hmac.compare_digest`).
- 시크릿은 공개 프론트 번들에 넣지 말고, 각 사이트의 관리자 전용 저장소(Firestore 관리자 설정 등)에 두고 관리자 화면에서만 불러 쓰세요.
- CORS: 기본은 위 4대 사이트 오리진에만 `Access-Control-Allow-Origin`을 돌려주고, 다른 오리진은 응답 헤더를 주지 않습니다.
- 발송 endpoint는 `https`만 허용하고 localhost · 사설 IP · `.local` 등 내부 주소는 거부합니다.
- 동시 발송 최대 20개 워커 · 전체 예산 8초 · 구독 1건 타임아웃 4.5초 (Vercel Hobby 시간 한도 안쪽)
- VAPID 비밀키·관리자 시크릿은 응답·로그·저장소 어디에도 남지 않습니다(`tests/test_push.py`가 확인).

### 무료 한도

- Vercel 무료(Hobby) 함수 호출 안에서 처리 → 발송 서버 비용 0원. FCM · Mozilla Push · Apple Push 사용료도 없습니다.
- 브라우저(OS)가 꺼져 있어도 Push 서비스가 보관했다가 전달합니다(`ttl` 동안). iPhone은 iOS 16.4+ Safari에서 **홈 화면에 추가한 PWA**만 Web Push를 받습니다.

