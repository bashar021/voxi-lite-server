"""API tests with a fake engine, so they run in seconds without the model."""
import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.main import create_app

KEY = "test-key"
AUTH = {"Authorization": f"Bearer {KEY}"}
LINE = {"text": "Aapka appointment Friday 6 PM ko confirm hai.", "lang": "hinglish", "voice": "payal"}


class FakeEngine:
    def __init__(self):
        self.calls = 0

    def synthesize(self, text, lang, voice):
        self.calls += 1
        return np.zeros(2400, dtype=np.float32)          # 0.1 s at 24 kHz

    def stream(self, text, lang, voice):
        yield np.zeros(1200, dtype=np.float32)
        yield np.zeros(1200, dtype=np.float32)

    def encode(self, audio, fmt, sample_rate):
        samples = int(len(audio) * sample_rate / 24000)
        return bytes(samples * (2 if fmt == "pcm16" else 1))


@pytest.fixture
def engine():
    return FakeEngine()


@pytest.fixture
def client(engine, tmp_path):
    settings = Settings(model_dir=tmp_path, cache_dir=tmp_path / "cache", api_key=KEY, threads=1)
    with TestClient(create_app(engine=engine, settings=settings)) as c:
        yield c


def test_health_needs_no_key(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_test_page_is_served(client):
    r = client.get("/test")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "streaming latency tester" in r.text


def test_cors_header_present(client):
    r = client.post("/v1/speech", json=LINE, headers={**AUTH, "Origin": "http://example.com"})
    assert r.headers.get("access-control-allow-origin") == "*"


def test_missing_key_is_rejected(client):
    r = client.post("/v1/speech", json=LINE)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHORIZED"


def test_unknown_voice_is_a_validation_error(client):
    r = client.post("/v1/speech", json={**LINE, "voice": "nobody"}, headers=AUTH)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert r.json()["error"]["details"][0]["field"] == "voice"


def test_wav_reply(client):
    r = client.post("/v1/speech", json=LINE, headers=AUTH)
    assert r.status_code == 200
    assert r.headers["content-type"] == "audio/wav"
    assert r.content[:4] == b"RIFF"


def test_phone_format_size(client):
    r = client.post("/v1/speech", json={**LINE, "format": "mulaw", "sampleRate": 8000}, headers=AUTH)
    assert r.status_code == 200
    assert len(r.content) == 800  # 0.1 s at 8 kHz, 1 byte per sample


def test_second_identical_request_comes_from_cache(client, engine):
    first = client.post("/v1/speech", json=LINE, headers=AUTH)
    second = client.post("/v1/speech", json=LINE, headers=AUTH)
    assert (first.headers["x-cache"], second.headers["x-cache"]) == ("MISS", "HIT")
    assert second.content == first.content
    assert engine.calls == 1


def test_stream_sends_audio_then_done(client):
    with client.websocket_connect(f"/v1/speech/stream?key={KEY}") as ws:
        ws.send_json({**LINE, "format": "mulaw", "sampleRate": 8000, "requestId": "r1"})
        assert len(ws.receive_bytes()) == 400
        assert len(ws.receive_bytes()) == 400
        done = ws.receive_json()
        assert done["event"] == "done" and done["requestId"] == "r1" and done["audioBytes"] == 800


def test_http_stream_sends_raw_audio(client):
    r = client.post("/v1/speech?stream=1", json={**LINE, "format": "mulaw", "sampleRate": 8000}, headers=AUTH)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("audio/basic")
    assert r.headers["x-cache"] == "BYPASS"
    assert len(r.content) == 800  # two 400-byte chunks streamed back-to-back


def test_http_stream_rejects_wav(client):
    r = client.post("/v1/speech?stream=1", json={**LINE, "format": "wav"}, headers=AUTH)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_http_stream_needs_key(client):
    r = client.post("/v1/speech?stream=1", json={**LINE, "format": "mulaw", "sampleRate": 8000})
    assert r.status_code == 401


def test_stream_rejects_wav(client):
    with client.websocket_connect(f"/v1/speech/stream?key={KEY}") as ws:
        ws.send_json({**LINE, "format": "wav"})
        assert ws.receive_json()["event"] == "error"


def test_stream_needs_key(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/v1/speech/stream") as ws:
            ws.receive_json()
