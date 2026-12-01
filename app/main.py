"""PaisaVoice TTS API.

Run:  uvicorn app.main:create_app --factory --port 8080
"""
import logging
import secrets
import time
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Header, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.cache import AudioCache
from app.config import LANGUAGES, ROOT, VOICES, Settings, load_settings
from app.engine import Engine, Speaker, VoxiEngine

log = logging.getLogger("paisavoice.tts")

MEDIA_TYPES = {"wav": "audio/wav", "pcm16": "audio/L16", "mulaw": "audio/basic"}


class SpeechRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    lang: Literal["hi", "ta", "en", "hinglish", "tanglish"] = "hi"
    voice: str = "payal"
    format: Literal["wav", "pcm16", "mulaw"] = "wav"
    sampleRate: Literal[8000, 16000, 24000] = 24000

    @field_validator("text")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("text is empty")
        return v

    @field_validator("voice")
    @classmethod
    def known_voice(cls, v: str) -> str:
        if v.split("@", 1)[0] not in VOICES:
            raise ValueError(f"unknown voice, choose one of {sorted(VOICES)}")
        return v


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def _error(status: int, code: str, message: str, details=None) -> JSONResponse:
    body = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return JSONResponse(body, status_code=status)


def create_app(engine: Engine | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    if settings.api_key is None:
        log.warning("TTS_API_KEY is not set: the API is open. Set it before exposing the server.")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.speaker = Speaker(engine or VoxiEngine(settings.model_dir, settings.threads))
        app.state.cache = AudioCache(settings.cache_dir)
        yield

    app = FastAPI(title="PaisaVoice TTS", version="0.1.0", lifespan=lifespan)

    # Open CORS by default so the browser test page (and any browser client) can call
    # the API. Auth is by header/key, not cookies, so "*" is safe here; set CORS_ORIGINS
    # to a comma-separated allowlist to restrict it.
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins),
                       allow_methods=["*"], allow_headers=["*"])

    def key_ok(provided: str | None) -> bool:
        if settings.api_key is None:
            return True
        return provided is not None and secrets.compare_digest(provided, settings.api_key)

    def require_key(authorization: str | None, x_api_key: str | None) -> None:
        bearer = authorization[7:] if authorization and authorization.startswith("Bearer ") else None
        if not key_ok(x_api_key or bearer):
            raise ApiError(401, "UNAUTHORIZED", "Missing or wrong API key")

    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError):
        return _error(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        details = [{"field": ".".join(map(str, e["loc"][1:])), "problem": e["msg"]} for e in exc.errors()]
        return _error(422, "VALIDATION_ERROR", "Invalid request", details)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/test")
    async def test_page():
        """A small browser page to try streaming and see the latency. Served here so it
        is same-origin with the API (no CORS needed)."""
        page = ROOT / "web" / "stream-test.html"
        if not page.exists():
            raise ApiError(404, "NOT_FOUND", "test page not installed")
        return FileResponse(page, media_type="text/html")

    @app.get("/v1/voices")
    async def voices(authorization: str | None = Header(None), x_api_key: str | None = Header(None)):
        require_key(authorization, x_api_key)
        return {"voices": sorted(VOICES), "styledVoices": ["arjun", "payal"], "languages": list(LANGUAGES)}

    @app.post("/v1/speech")
    async def speech(req: SpeechRequest, stream: bool = False,
                     authorization: str | None = Header(None), x_api_key: str | None = Header(None)):
        """Whole reply in one response. Repeated requests are served from the cache.

        With ?stream=1 the audio is streamed as it renders (HTTP chunked), so the
        caller gets the first words in a few hundred ms instead of waiting for the
        whole clip. Streaming needs a raw telephony format (pcm16 or mulaw); wav
        carries a length in its header and cannot be streamed, so it is rejected.
        The cache is bypassed on the streaming path."""
        require_key(authorization, x_api_key)
        if stream:
            if req.format == "wav":
                raise ApiError(422, "VALIDATION_ERROR", "streaming needs format pcm16 or mulaw")

            async def body():
                async for chunk in app.state.speaker.speak_stream(
                        req.text, req.lang, req.voice, req.format, req.sampleRate):
                    yield chunk

            return StreamingResponse(body(), media_type=MEDIA_TYPES[req.format],
                                     headers={"X-Cache": "BYPASS"})
        key = req.model_dump()
        audio = app.state.cache.get(key)
        hit = audio is not None
        if not hit:
            t0 = time.perf_counter()
            try:
                audio = await app.state.speaker.speak(req.text, req.lang, req.voice, req.format, req.sampleRate)
            except Exception:
                log.exception("synthesis failed")
                raise ApiError(500, "SYNTHESIS_FAILED", "Could not generate audio")
            app.state.cache.put(key, audio)
            log.info("synthesized lang=%s voice=%s chars=%d ms=%.0f", req.lang, req.voice,
                     len(req.text), (time.perf_counter() - t0) * 1000)
        return Response(audio, media_type=MEDIA_TYPES[req.format],
                        headers={"X-Cache": "HIT" if hit else "MISS"})

    @app.websocket("/v1/speech/stream")
    async def speech_stream(ws: WebSocket):
        """Live replies. Send a JSON SpeechRequest (format pcm16 or mulaw, plus an
        optional requestId); receive binary audio frames, then a JSON "done" event.
        Several requests can be sent on one connection."""
        header_key = ws.headers.get("x-api-key")
        bearer = ws.headers.get("authorization", "")
        bearer = bearer[7:] if bearer.startswith("Bearer ") else None
        if not key_ok(header_key or bearer or ws.query_params.get("key")):
            await ws.close(code=1008, reason="Missing or wrong API key")
            return
        await ws.accept()
        try:
            while True:
                msg = await ws.receive_json()
                request_id = msg.pop("requestId", None) if isinstance(msg, dict) else None
                try:
                    req = SpeechRequest(**msg)
                except (ValidationError, TypeError) as exc:
                    await ws.send_json({"event": "error", "requestId": request_id,
                                        "code": "VALIDATION_ERROR", "message": str(exc)})
                    continue
                if req.format == "wav":
                    await ws.send_json({"event": "error", "requestId": request_id,
                                        "code": "VALIDATION_ERROR",
                                        "message": "streaming needs format pcm16 or mulaw"})
                    continue
                t0 = time.perf_counter()
                first_ms, sent = None, 0
                try:
                    async for frame in app.state.speaker.speak_stream(
                            req.text, req.lang, req.voice, req.format, req.sampleRate):
                        if first_ms is None:
                            first_ms = round((time.perf_counter() - t0) * 1000)
                        await ws.send_bytes(frame)
                        sent += len(frame)
                except WebSocketDisconnect:
                    raise
                except Exception:
                    log.exception("streaming synthesis failed")
                    await ws.send_json({"event": "error", "requestId": request_id,
                                        "code": "SYNTHESIS_FAILED", "message": "Could not generate audio"})
                    continue
                await ws.send_json({"event": "done", "requestId": request_id,
                                    "firstAudioMs": first_ms, "audioBytes": sent})
        except WebSocketDisconnect:
            pass

    return app
