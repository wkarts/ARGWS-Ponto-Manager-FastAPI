"""Private S3 object storage for bytes managed by the PostgreSQL application."""
from dataclasses import dataclass, field
from functools import lru_cache
from hashlib import sha256
from urllib.parse import urlsplit
import os
from pathlib import Path
import re

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


class ObjectUnavailable(RuntimeError):
    pass


class ObjectIntegrityError(RuntimeError):
    pass


@dataclass(frozen=True)
class ObjectStore:
    endpoint: str
    bucket: str
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)

    @classmethod
    def from_env(cls):
        names = ("PONTO_WEB_S3_ENDPOINT", "PONTO_WEB_S3_BUCKET",
                 "PONTO_WEB_S3_ACCESS_KEY_FILE", "PONTO_WEB_S3_SECRET_KEY_FILE")
        endpoint, bucket, user_file, secret_file = (os.environ.get(n) for n in names)
        if not any((endpoint, bucket, user_file, secret_file)):
            if os.environ.get("PONTO_WEB_REQUIRE_S3", "0") != "0":
                raise ValueError("MinIO/S3 obrigatório: configure endpoint, bucket e arquivos de credencial.")
            return None
        if not all((endpoint, bucket, user_file, secret_file)):
            raise ValueError("Configuração incompleta do MinIO/S3.")
        parsed = urlsplit(endpoint)
        if (parsed.scheme not in {"https", "http"} or not parsed.hostname
                or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
            raise ValueError("Endpoint MinIO/S3 inválido.")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket):
            raise ValueError("Nome de bucket MinIO/S3 inválido.")
        username = Path(user_file).read_text(encoding="utf-8").strip()
        secret = Path(secret_file).read_text(encoding="utf-8").strip()
        if not username or not secret:
            raise ValueError("Arquivos de credencial MinIO/S3 não podem estar vazios.")
        return cls(endpoint.rstrip("/"), bucket, username, secret)

    @staticmethod
    def key(company_id, kind, digest):
        if not isinstance(company_id, int) or company_id <= 0 or kind not in {"afd", "allowance", "report"}:
            raise ValueError("Escopo do objeto inválido.")
        if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            raise ValueError("SHA-256 do objeto inválido.")
        return f"operacional/{company_id}/{kind}/{digest}"

    def check(self):
        try:
            _client(self).head_bucket(Bucket=self.bucket)
        except (ClientError, BotoCoreError):
            raise ObjectUnavailable("Armazenamento de arquivos indisponível.") from None

    def put(self, company_id, kind, digest, raw):
        key = self.key(company_id, kind, digest)
        if not raw or sha256(raw).hexdigest() != digest:
            raise ObjectIntegrityError("Integridade do arquivo não confirmada.")
        try:
            _client(self).put_object(Bucket=self.bucket, Key=key, Body=raw, IfNoneMatch="*",
                                     ContentType="application/octet-stream", Metadata={"sha256": digest})
        except ClientError as err:
            if err.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
                raise ObjectUnavailable("Armazenamento de arquivos indisponível.") from None
            # Only accept an existing object after comparing the bytes to the authoritative digest.
            self.get(company_id, kind, digest, key, len(raw))
        except BotoCoreError:
            raise ObjectUnavailable("Armazenamento de arquivos indisponível.") from None
        return key

    def get(self, company_id, kind, digest, key, size):
        if key != self.key(company_id, kind, digest) or not isinstance(size, int) or not 0 < size <= 32 * 1024 * 1024:
            raise ObjectIntegrityError("Integridade do arquivo não confirmada.")
        try:
            obj = _client(self).get_object(Bucket=self.bucket, Key=key)
            with obj["Body"] as body:
                if obj.get("ContentLength") != size:
                    raise ObjectIntegrityError("Integridade do arquivo não confirmada.")
                raw = body.read(size + 1)
        except (ClientError, BotoCoreError):
            raise ObjectUnavailable("Armazenamento de arquivos indisponível.") from None
        if len(raw) != size or sha256(raw).hexdigest() != digest:
            raise ObjectIntegrityError("Integridade do arquivo não confirmada.")
        return raw


@lru_cache(maxsize=8)
def _client(store):
    return boto3.session.Session().client(
        "s3", endpoint_url=store.endpoint, region_name="us-east-1",
        aws_access_key_id=store.access_key, aws_secret_access_key=store.secret_key,
        config=Config(connect_timeout=3, read_timeout=8, retries={"total_max_attempts": 2, "mode": "standard"},
                      s3={"addressing_style": "path"}, request_checksum_calculation="when_required",
                      response_checksum_validation="when_required"),
    )


def read_file(db, row, company_id, kind, column, size_column=None):
    fields = row.keys()
    if "object_key" in fields and row["object_key"] is not None:
        objects = getattr(db, "objects", None)
        if not objects:
            raise ObjectUnavailable("Armazenamento de arquivos indisponível.")
        return objects.get(company_id, kind, row["sha256"], row["object_key"], row[size_column or "object_size"])
    raw = row[column]
    if (not isinstance(raw, bytes) or sha256(raw).hexdigest() != row["sha256"]
            or size_column and len(raw) != row[size_column]):
        raise ObjectIntegrityError("Integridade do arquivo não confirmada.")
    return raw
