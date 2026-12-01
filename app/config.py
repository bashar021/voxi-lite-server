"""Settings read from environment variables, plus the fixed lists Voxi Lite supports."""
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# From the Voxi Lite model card. Only payal and arjun accept styles like "payal@happy".
VOICES = {"payal", "arjun", "varun", "vijay", "vysh", "sanjana", "vishnu",
          "harper", "ethan", "amelia", "oliver"}
LANGUAGES = ("hi", "ta", "en", "hinglish", "tanglish")


@dataclass(frozen=True)
class Settings:
    model_dir: Path
    cache_dir: Path
    api_key: str | None   # None = no auth (local development only)
    threads: int


def load_settings() -> Settings:
    return Settings(
        model_dir=Path(os.environ.get("MODEL_DIR", ROOT / "models" / "voxi-lite")).resolve(),
        cache_dir=Path(os.environ.get("CACHE_DIR", ROOT / "audio_cache")).resolve(),
        api_key=os.environ.get("TTS_API_KEY") or None,
        threads=int(os.environ.get("VOXI_THREADS", "4")),
    )
