"""Generate a new private operator-owned secret bundle. Never overwrites an install."""
import argparse
import os
from pathlib import Path
import secrets


def create(root: Path):
    if os.geteuid() != 0:
        raise SystemExit("Execute como root para configurar os UIDs dos serviços.")
    os.umask(0o077)
    root.mkdir(mode=0o700, exist_ok=False)
    pw = secrets.token_urlsafe(40)
    cfg = {
        "postgres": (999, {"admin.password": secrets.token_urlsafe(40), "app.password": pw}),
        "app": (10001, {"postgres.dsn": f"postgresql://ponto_web:{pw}@postgres/ponto",
                        "bootstrap": secrets.token_urlsafe(40), "s3.user": "ponto-"+secrets.token_hex(10),
                        "s3.password": secrets.token_urlsafe(40)}),
        "minio": (10001, {"root.user":"ponto-admin-"+secrets.token_hex(8), "root.password":secrets.token_urlsafe(40)}),
        "pgadmin": (5050, {"password":secrets.token_urlsafe(40)}),
        "redis": (999, {"redis.conf":"appendonly yes\nrequirepass "+secrets.token_hex(44)}),
    }
    for service, (uid, items) in cfg.items():
        folder = root / service
        folder.mkdir(mode=0o700)
        for key, value in items.items():
            file = folder / key
            with file.open("x", encoding="utf-8") as f:
                f.write(value+"\n")
            file.chmod(0o400)
            os.chown(file, uid, uid)
        os.chown(folder, uid, uid)
    root.chmod(0o711)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("root", type=Path)
    create(args.parse_args().root)
