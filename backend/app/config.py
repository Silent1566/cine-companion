import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("CINE_DATA_DIR", "./data")))
    api_token: str | None = field(default_factory=lambda: os.getenv("CINE_API_TOKEN"), repr=False)
    host: str = field(default_factory=lambda: os.getenv("CINE_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.getenv("CINE_PORT", "8765")))
    static_dir: Path | None = field(default_factory=lambda: Path(os.environ["CINE_STATIC_DIR"]) if os.getenv("CINE_STATIC_DIR") else None)
