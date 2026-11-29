"""Build separate Compose profiles from the same verified application image."""

import argparse
import re
from pathlib import Path

PROFILES = {
    "homologacao": ("Homologação", "Validação pré-release de develop"),
    "producao": ("Produção", "Ensaio do perfil estável de main; não é release"),
}


SOURCE_DIRS = {"homologacao": "develop", "producao": "production"}


def profile_source(profile: str) -> Path:
    return Path(__file__).resolve().parents[2] / "deploy" / SOURCE_DIRS[profile]


def generate(dest: Path, profile: str, tag: str, digest: str, repo: str, release: bool = False) -> None:
    title, channel = PROFILES[profile]
    tag_pattern = (r"ponto-manager-local:v[0-9]+\.[0-9]+\.[0-9]+(?:[-.][0-9a-zA-Z.-]+)?"
                   if release else r"ponto-manager-local:pr-[0-9]+-[a-f0-9]{40}")
    if not re.fullmatch(tag_pattern, tag):
        raise ValueError("Tag local inesperada.")
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Informe SHA-256 de manifesto, sem prefixo.")
    if not re.fullmatch(r"ghcr\.io/[a-z0-9_.-]+/[a-z0-9_.-]+", repo):
        raise ValueError("Destino futuro de release inesperado.")

    source = profile_source(profile)
    template = (source / "compose.yaml").read_text(encoding="utf-8")
    template_env = (source / ".env.example").read_text(encoding="utf-8")
    params = dict(re.findall(r"^(PONTO_WEB_(?:PORT|DATA_DIR|SECRETS_DIR))=([^\n]+)$", template_env, re.M))
    port = params["PONTO_WEB_PORT"]
    data_dir = params["PONTO_WEB_DATA_DIR"]
    secrets_dir = params["PONTO_WEB_SECRETS_DIR"]
    online_name = f"compose.{profile}.yaml"

    def with_image(image: str, policy: str) -> str:
        out, count = re.subn(r"^  image: [^\n]+\n  pull_policy: always$", f'  image: "{image}"\n  pull_policy: {policy}', template, flags=re.M)
        if count != 1:
            raise ValueError("O modelo precisa declarar uma única imagem compartilhada com pull_policy.")
        return out

    expr = '${PONTO_WEB_IMAGE_REPO:-' + repo + '}@sha256:${PONTO_WEB_IMAGE_SHA256:?Informe o digest da release}'
    (dest / online_name).write_text(with_image(expr, "always"), encoding="utf-8")
    (dest / "compose.offline.yaml").write_text(with_image(tag, "never"), encoding="utf-8")
    digest_note = ("# Manifesto vinculado ao release. Confira o recibo antes de puxar."
                   if release else "# PR sem publicação no registry. Use compose.offline.yaml e load-offline.sh.")
    env, count = re.subn(r"^PONTO_WEB_IMAGE=.*$", f"{digest_note}\nPONTO_WEB_IMAGE_REPO={repo}\nPONTO_WEB_IMAGE_SHA256={digest}",
                         template_env, flags=re.M)
    if count != 1:
        raise ValueError("O perfil precisa declarar uma referência de imagem.")
    (dest / ".env.example").write_text(env, encoding="utf-8")
    (dest / "ORIGEM-DO-PERFIL.md").write_text(("Referência da stack online de origem. No ZIP, siga primeiro LEIA-ME.md e PERFIL.md.\n\n"
         + (source / "README.md").read_text(encoding="utf-8").replace("[Instalação](../../docs/INSTALAR.md)", "LEIA-ME.md")), encoding="utf-8")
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

- Porta loopback padrão: `{port}`; dados: `{data_dir}`; segredos: `{secrets_dir}`.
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
    generate(args.dest, args.profile, args.tag, args.digest, args.repo, args.release)
