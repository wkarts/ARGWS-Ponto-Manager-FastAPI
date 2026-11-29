# Ponto Manager Web — develop

Use este Compose no Docker Standalone, Dockge ou Portainer. O canal `:develop`
só está disponível depois de publicado. Para uma versão fixa, substitua
`PONTO_WEB_IMAGE` pela referência pública com `@sha256:…` da release.

Copie `.env.example` para `.env`, prepare os diretórios locais privados e o
bootstrap conforme [Instalação](../../docs/INSTALAR.md), e rode:

```sh
docker compose config --quiet
docker compose pull web
docker compose up -d --wait web
```

A porta local padrão é **48150**. Preserve `data-homolog` e o nome da
stack nas atualizações. Reiniciar o container não baixa outra imagem;
atualize a stack com pull/up. Para instalar fora da rede, use o ZIP da release.
No ZIP, consulte `LEIA-ME.md` e `INFRAESTRUTURA.md`.
