from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(slots=True)
class WatchConfig:
    uid: int
    interval_seconds: int = 60
    data_dir: Path = Path("data")
    cookie: Optional[str] = None

    @property
    def state_file(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def dynamics_file(self) -> Path:
        return self.data_dir / "dynamics.jsonl"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
