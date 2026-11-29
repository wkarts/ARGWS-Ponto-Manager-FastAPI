import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Config:
    database: Path = Path("./data/ponto-web.sqlite3")
    connector_url: str = ""
    connector_key: str = field(default="", repr=False)
    allow_local_http: bool = False

    @classmethod
    def from_env(cls):
        return cls(
            Path(os.getenv("PONTO_WEB_DATABASE", "./data/ponto-web.sqlite3")),
            os.getenv("PONTO_WEB_CONNECTOR_URL", ""),
            os.getenv("PONTO_WEB_CONNECTOR_KEY", ""),
            os.getenv("PONTO_WEB_ALLOW_PRIVATE_HTTP", "") == "1",
        )
