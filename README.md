# PaisaVoice TTS

A small API around the Voxi Lite voice model. The calling agent sends text and
gets back speech, as a whole file or streamed for live calls. Identical requests
are served from a disk cache, so common answers are generated only once.

## Set up (once)

```bash
./scripts/setup.sh          # Python 3.11, the model (~1 GB), all packages
cp .env.example .env        # then put a real secret in TTS_API_KEY
```

In VS Code: open this folder, and pick `.venv/bin/python` as the interpreter if asked.

## Run

```bash
source .venv/bin/activate
set -a; source .env; set +a
uvicorn app.main:create_app --factory --port 8080
```

Or press F5 in VS Code and choose **TTS server**.

## Test

```bash
pytest -q    # uses a fake model, so it runs in seconds
```

## API

All endpoints except `/health` need the key, as `Authorization: Bearer <key>` or
`X-API-Key: <key>` (WebSocket: `?key=<key>` also works).

| Endpoint | What it does |
|---|---|
| `GET /health` | `{"status": "ok"}` |
| `GET /test` | Browser page to try streaming and see first-audio vs total latency |
| `GET /v1/voices` | Voices, styled voices and languages |
| `POST /v1/speech` | Whole reply as audio. Header `X-Cache: HIT` or `MISS`. |
| `POST /v1/speech?stream=1` | Same, streamed as it renders (HTTP chunked). First audio in a few hundred ms instead of waiting for the whole clip. `pcm16`/`mulaw` only; cache bypassed (`X-Cache: BYPASS`). |
| `WS /v1/speech/stream` | Live reply: binary audio frames, then a JSON `done` event |

Request body (`POST`) or message (`WS`):

```json
{"text": "Aapka appointment Friday 6 PM ko confirm hai.",
 "lang": "hinglish", "voice": "payal",
 "format": "mulaw", "sampleRate": 8000, "requestId": "optional, WS only"}
```

- `lang`: `hi`, `ta`, `en`, `hinglish`, `tanglish`
- `voice`: e.g. `payal`, `arjun`; styles like `payal@happy` or `payal@sad-soft`
- `format`: `wav`, `pcm16` or `mulaw` (streaming: `pcm16` or `mulaw` only)
- `sampleRate`: `8000` (phone), `16000` or `24000`

Errors always look like `{"error": {"code": "...", "message": "..."}}`
(WebSocket: `{"event": "error", "code": "...", "message": "..."}`).

```bash
curl -X POST http://127.0.0.1:8080/v1/speech \
  -H "X-Api-Key: change-me-to-a-long-random-secret" \
  -H "Content-Type: application/json" \
  -d '{"text":"नमस्ते, आप कैसे हैं?","lang":"hi","voice":"payal","format":"wav","sampleRate":24000}'
```

Streamed, for live calls (first audio sooner; raw audio, so play or pipe it):

```bash
curl -N -X POST "http://127.0.0.1:8080/v1/speech?stream=1" \
  -H "X-Api-Key: change-me-to-a-long-random-secret" \
  -H "Content-Type: application/json" \
  -d '{"text":"Aapka appointment Friday 6 PM ko confirm hai.","lang":"hinglish","voice":"payal","format":"mulaw","sampleRate":8000}' \
  --output reply.mulaw
```

## Notes

- One process makes one reply at a time. For more at once, add workers:
  `--workers 2` (each loads its own copy of the model, about 1.5 GB).
- If you update the model, empty `audio_cache/` so old audio isn't served.
- Callers should be told they are hearing a synthetic voice (Voxi Lite licence terms).
