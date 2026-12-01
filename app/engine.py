"""Wraps Voxi Lite. Everything that touches the model lives here."""
import asyncio
import io
import os
import sys
import wave
from pathlib import Path
from typing import AsyncIterator, Iterator, Protocol

import numpy as np
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool


class Engine(Protocol):
    """What the API needs from a TTS model. Tests swap in a fake."""
    def synthesize(self, text: str, lang: str, voice: str) -> np.ndarray: ...
    def stream(self, text: str, lang: str, voice: str) -> Iterator[np.ndarray]: ...
    def encode(self, audio: np.ndarray, fmt: str, sample_rate: int) -> bytes: ...


class VoxiEngine:
    def __init__(self, model_dir: Path, threads: int):
        os.environ["VOXI_THREADS"] = str(threads)
        os.environ["VOXI_MODEL_DIR"] = str(model_dir)
        sys.path.insert(0, str(model_dir))
        # VoxiLite() loads its files from the current folder (per its model card).
        # Every other path in this app is absolute, so changing folder is safe.
        os.chdir(model_dir)
        from voxi import VoxiLite, encode
        self._tts = VoxiLite()
        self._encode = encode
        self._tts.synthesize("नमस्ते।", lang="hi", voice="payal")  # warm-up

    def synthesize(self, text, lang, voice):
        return self._tts.synthesize(text, lang=lang, voice=voice)

    def stream(self, text, lang, voice):
        return self._tts.stream(text, lang=lang, voice=voice)

    def encode(self, audio, fmt, sample_rate):
        return self._encode(audio, fmt, sample_rate)


def _wav(pcm16: bytes, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm16)
    return buf.getvalue()


class Speaker:
    """Runs the model off the event loop, one request at a time.

    Voxi Lite synthesis is serialised inside a process, so a lock keeps requests
    in order. To serve more replies at once, run more worker processes.
    """

    def __init__(self, engine: Engine):
        self.engine = engine
        self._lock = asyncio.Lock()

    async def speak(self, text: str, lang: str, voice: str, fmt: str, sample_rate: int) -> bytes:
        async with self._lock:
            audio = await run_in_threadpool(self.engine.synthesize, text, lang, voice)
        if fmt == "wav":
            return _wav(self.engine.encode(audio, "pcm16", sample_rate), sample_rate)
        return self.engine.encode(audio, fmt, sample_rate)

    async def speak_stream(self, text: str, lang: str, voice: str, fmt: str,
                           sample_rate: int) -> AsyncIterator[bytes]:
        async with self._lock:
            async for chunk in iterate_in_threadpool(self.engine.stream(text, lang, voice)):
                yield self.engine.encode(chunk, fmt, sample_rate)
