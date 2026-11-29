import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    database: Path = Path("./data/ponto-web.sqlite3")

    @classmethod
    def from_env(cls):
        # No Connector destination or credential comes from the process environment.
        return cls(Path(os.getenv("PONTO_WEB_DATABASE", "./data/ponto-web.sqlite3")))
