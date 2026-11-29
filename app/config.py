import os
from dataclasses import dataclass
from pathlib import Path

from .postgres import PostgresTarget


@dataclass(frozen=True)
class Config:
    database: Path | PostgresTarget = Path("./data/ponto-web.sqlite3")

    @classmethod
    def from_env(cls):
        # No Connector destination or credential comes from the process environment.
        dsn, secret = os.getenv("PONTO_WEB_POSTGRES_DSN"), os.getenv("PONTO_WEB_POSTGRES_DSN_FILE")
        if dsn and secret:
            raise ValueError("Configure apenas uma origem de DSN PostgreSQL.")
        if secret:
            dsn = Path(secret).read_text(encoding="utf-8").strip()
            if not dsn:
                raise ValueError("Arquivo DSN PostgreSQL vazio.")
        if dsn:
            return cls(PostgresTarget(dsn))
        if os.getenv("PONTO_WEB_REQUIRE_POSTGRES", "0") != "0":
            raise ValueError("PostgreSQL obrigatório: informe PONTO_WEB_POSTGRES_DSN ou seu arquivo.")
        return cls(Path(os.getenv("PONTO_WEB_DATABASE", "./data/ponto-web.sqlite3")))
