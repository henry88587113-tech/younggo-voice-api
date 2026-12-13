# 🎙️ younggo-voice-api

영고 · 말문클릭 · 플레이온 AI 아바타용 **성우급 자연스러운 무료 음성 합성 API**입니다.
[Edge-TTS](https://github.com/rany2/edge-tts)(Microsoft Edge 읽기 엔진)를 **Vercel 서버리스 함수**로 감싸서,
API 키도, 사용료도 없이 한국어·영어 음성을 MP3로 돌려줍니다.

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

## 4. 성우(보이스) 목록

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

## 5. 로컬에서 실행

```bash
pip install -r requirements.txt
python dev.py            # http://localhost:8000
python dev.py 9000       # 포트 지정
```

`dev.py`는 Vercel 없이 `api/tts.py`(실제 배포되는 함수 그대로)와 `public/`을 함께 띄웁니다.

## 6. 프로젝트 구조

```
younggo-voice-api/
├─ api/
│  └─ tts.py            # Vercel 서버리스 함수 (BaseHTTPRequestHandler)
├─ public/
│  └─ index.html        # 브라우저 테스트 콘솔
├─ vercel.json          # /api/tts → api/tts.py, / → index.html
├─ requirements.txt     # edge-tts==7.4.2
└─ dev.py               # 로컬 미리보기 서버
```

## 7. 참고

- 음성 합성은 Microsoft Edge 읽기 엔진을 사용합니다. 개인·교육용으로는 무료로 쓰기 좋지만,
  대량 트래픽이나 상업적 대규모 사용은 Microsoft 약관과 Edge-TTS의 변경에 따라 달라질 수 있습니다.
- 같은 문장은 24시간 동안 CDN에 캐시되어 반복 재생이 빠릅니다.
- 긴 문장이 필요하면 500자 이하로 나누어 여러 번 호출하세요(문장 사이는 자연스럽게 이어집니다).
