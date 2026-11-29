"""Build separate Compose profiles from the same verified application image."""

import argparse
import re
from pathlib import Path

PROFILES = {
    "homologacao": ("homolog", 48150, "Homologação", "Validação pré-release de develop"),
    "producao": ("prod", 48151, "Produção", "Ensaio do perfil estável de main; não é release"),
}


def generate(template: str, dest: Path, profile: str, tag: str, digest: str, repo: str, release: bool = False) -> None:
    suffix, port, title, channel = PROFILES[profile]
    tag_pattern = (r"ponto-manager-local:v[0-9]+\.[0-9]+\.[0-9]+(?:[-.][0-9a-zA-Z.-]+)?"
                   if release else r"ponto-manager-local:pr-[0-9]+-[a-f0-9]{40}")
    if not re.fullmatch(tag_pattern, tag):
        raise ValueError("Tag local inesperada.")
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Informe SHA-256 de manifesto, sem prefixo.")
    if not re.fullmatch(r"ghcr\.io/[a-z0-9_.-]+/[a-z0-9_.-]+", repo):
        raise ValueError("Destino futuro de release inesperado.")

    rendered = (
        template.replace(":-48150}", f":-{port}" + "}")
        .replace("./data-homolog", f"./data-{suffix}")
        .replace("./secrets-homolog", f"./secrets-{suffix}")
        .replace("ghcr.io/wkarts/argws-ponto-manager-fastapi-homolog", repo)
    )
    online_name = f"compose.{profile}.yaml"
    offline, count = re.subn(r"^  image: .*$", f'  image: "{tag}"\n  pull_policy: never', rendered, flags=re.M)
    if count != 1:
        raise ValueError("O modelo precisa declarar uma única imagem compartilhada.")
    (dest / online_name).write_text(rendered, encoding="utf-8")
    (dest / "compose.offline.yaml").write_text(offline, encoding="utf-8")
    digest_note = ("# Manifesto vinculado ao release. Confira o recibo antes de puxar."
                   if release else "# PR sem publicação no registry. Use compose.offline.yaml e load-offline.sh.")
    (dest / ".env.example").write_text(
        f"""# Parâmetros do pacote {title}. Copie para .env e proteja com chmod 0600.
# Sem credenciais. Crie o token de setup por arquivo no host do Docker.
COMPOSE_PROJECT_NAME=ponto-web-{suffix}
PONTO_WEB_PORT={port}
PONTO_WEB_DATA_DIR=./data-{suffix}
PONTO_WEB_SECRETS_DIR=./secrets-{suffix}
PONTO_WEB_BOOTSTRAP_TOKEN_FILE=/run/ponto-secrets/bootstrap
PONTO_WEB_BOOTSTRAP_TOKEN=
PONTO_WEB_BOOTSTRAP_ORIGIN=
PONTO_WEB_PROXY_IPS=127.0.0.1

{digest_note}
PONTO_WEB_IMAGE_REPO={repo}
PONTO_WEB_IMAGE_SHA256={digest}

# MinIO opcional, separado da aplicação. Imagem aprovada não vem no pacote.
PONTO_OBJECT_IMAGE=
PONTO_OBJECT_DATA_DIR=./objects-{suffix}
PONTO_OBJECT_CREDENTIALS_DIR=./objects-secrets-{suffix}
PONTO_OBJECT_TRANSFER_DIR=./backup-transfer-{suffix}
""",
        encoding="utf-8",
    )
    if release:
        channel = "Pré-release de develop" if profile == "homologacao" else "Release estável de main"
        (dest / "PERFIL.md").write_text(
            f"# Ponto Manager Web: {title}\n\n**{channel}.** Validado para o canal publicado.\n\n"
            "Confira VERSAO, REVISAO e IMAGE-MANIFEST-SHA256 e siga LEIA-ME.md. "
            "A imagem offline não precisa baixar dependências, iniciar worker ou resolver GHCR.\n",
            encoding="utf-8",
        )
        return
    (dest / "PERFIL.md").write_text(
        f"""# Ponto Manager Web: {title}

**{channel}.** Este artefato é produzido na validação de uma PR.
A mesma imagem testada também é distribuída no outro perfil, com configurações diferentes.
Não é tag, publicação GHCR, instalação em seu servidor nem autorização para cortar produção.

- Porta loopback padrão: `{port}`; dados: `./data-{suffix}`; segredos: `./secrets-{suffix}`.
- Compose para **este** pacote: `compose.offline.yaml`. Importe com `bash load-offline.sh`.
- `{online_name}` é o modelo por digest. Use somente após obter o recibo de um
  release publicado no canal correto e substituir origem e digest conforme o recibo.
- Confira `REVISAO`, `VERSAO`, `IMAGE-ID`, `IMAGE-MANIFEST-SHA256` e `SHA256SUMS`.
- Siga `LEIA-ME.md` para instalar sem rede; mantenha os dois perfis em pastas
  e projetos Compose diferentes. O worker e MinIO não são iniciados por padrão.
- MinIO é apenas um cofre opcional de backups, sem portas públicas. Ele não
  substitui SQLite e não é necessário para subir este pacote; veja `INFRAESTRUTURA.md`.
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("profile", choices=PROFILES)
    p.add_argument("dest", type=Path)
    p.add_argument("tag")
    p.add_argument("digest")
    p.add_argument("repo")
    p.add_argument("--release", action="store_true")
    args = p.parse_args()
    generate(Path("compose.image.yaml").read_text(encoding="utf-8"), args.dest, args.profile, args.tag, args.digest, args.repo, args.release)
