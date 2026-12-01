"""Spoken-answer cache: the same request never gets synthesized twice."""
import hashlib
import json
from pathlib import Path


class AudioCache:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.dir = directory

    def _path(self, key: dict) -> Path:
        raw = json.dumps(key, sort_keys=True, ensure_ascii=False).encode()
        return self.dir / f"{hashlib.sha256(raw).hexdigest()}.bin"

    def get(self, key: dict) -> bytes | None:
        path = self._path(key)
        return path.read_bytes() if path.exists() else None

    def put(self, key: dict, data: bytes) -> None:
        path = self._path(key)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)  # atomic, so a half-written file is never served
