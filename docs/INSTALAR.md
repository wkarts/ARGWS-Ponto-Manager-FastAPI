# Instalação de homologação e produção: FastAPI + Vue

Use um **Docker Standalone Linux/amd64**, um nome de stack, um diretório e uma porta exclusivos. Não reutilize banco MySQL/Laravel, volume de produção, AFDs de funcionários ou relógios ligados ao desktop. A instalação começa sem contas prontas, sem dados de exemplo e **somente com o web**. A interface vem compilada na imagem, sem Node, Git, pip ou CLI do aplicativo no host. Esta receita não é para Docker Swarm, clusters com volumes distribuídos ou SQLite em NFS/SMB.

## 1. Identifique a imagem, não adivinhe uma tag

Na página **Releases** do GitHub, escolha a pré-release de `develop` para
homologação ou a release estável de `main` para produção. Use o Compose e o
`.env.example` do respectivo ZIP. No modo online, escolha o Compose por digest;
`PONTO_WEB_IMAGE_REPO` recebe só o nome e `PONTO_WEB_IMAGE_SHA256` os 64 caracteres
hexadecimais após `@sha256:`. Não use SHA de commit, ID Docker ou hash do ZIP.
Para instalação comum, também há modelos em [deploy/develop](../deploy/develop)
e [deploy/production](../deploy/production) com `PONTO_WEB_IMAGE` apontando
respectivamente para `:develop` e `:latest` após a publicação. O modelo de
produção usa porta 48151 e diretórios `data-prod` e `secrets-prod`.
Para instalar antes da primeira pré-release sem publicar nada, use o pacote
offline da PR ou o build local documentado abaixo.

A publicação usa o token nativo do GitHub Actions. **Instalar a imagem pública
não requer `docker login` nem PAT.** A visibilidade do repositório não garante
a visibilidade do pacote GHCR. Depois de publicada a release, confira o pacote
em **Packages** e faça este teste sem reaproveitar credenciais do Docker:

```sh
config_anonimo=$(mktemp -d)
docker --config "$config_anonimo" pull 'ghcr.io/wkarts/argws-ponto-manager-fastapi@sha256:<digest-da-release>'
resultado=$?
rmdir "$config_anonimo"
test "$resultado" -eq 0
```

Se o pull der `denied`/`unauthorized`, confira o digest e a visibilidade do
pacote. Só o mantenedor deve torná-lo público, se autorizado. Não configure PAT
no Compose para contornar essa verificação. Antes desse teste, não trate a
disponibilidade anônima como confirmada.

## 2. Prepare volumes e o segredo no host do Docker

Exemplo para **instalação nova**, Docker rootful sem remapeamento de UID. Verifique que os caminhos não pertencem a outro projeto; com Docker rootless/userns, o administrador precisa mapear o UID/GID do contêiner **10001:10001** para os IDs correspondentes no host. Não mude permissões recursivamente em diretórios existentes para consertar outra instalação.

```sh
BASE=/opt/stacks/ponto-web-homolog
sudo install -d -m 0750 "$BASE"
sudo install -d -o 10001 -g 10001 -m 0700 "$BASE/data-homolog"
sudo install -d -o root -g 10001 -m 0750 "$BASE/secrets-homolog"
sudo sh -ec 'set -C; umask 077; openssl rand -hex 32 > "$1/bootstrap";
  chown root:10001 "$1/bootstrap"; chmod 0440 "$1/bootstrap"' sh "$BASE/secrets-homolog"
```

O comando de criação não substitui um token existente. O diretório de dados precisa de **escrita e travessia** para UID 10001 (SQLite, WAL/SHM e locks). O de segredos é somente leitura no web e não é montado no worker. Confirme permissões com `sudo stat -c '%u:%g %a %n' "$BASE"/{data-homolog,secrets-homolog,secrets-homolog/bootstrap}` em Bash. Não use `chmod 777`, não rode o serviço como root e não coloque o token na URL, log ou repositório.

## 3. Suba o web, sem worker

Use o **Compose por digest do ZIP da release** (ou o [compose.image.yaml](../compose.image.yaml) da mesma revisão). Esse arquivo usa **só imagem, nunca build**. Configure as variáveis abaixo (sem as aspas angulares):

```dotenv
PONTO_WEB_IMAGE_REPO=ghcr.io/wkarts/argws-ponto-manager-fastapi
PONTO_WEB_IMAGE_SHA256=<64 hexadecimais do recibo>
PONTO_WEB_PORT=48150
PONTO_WEB_DATA_DIR=/opt/stacks/ponto-web-homolog/data-homolog
PONTO_WEB_SECRETS_DIR=/opt/stacks/ponto-web-homolog/secrets-homolog
PONTO_WEB_BOOTSTRAP_TOKEN_FILE=/run/ponto-secrets/bootstrap
```

- **Dockge:** crie a stack `ponto-web-homolog`, cole o YAML no editor Compose e as variáveis em `.env`. Os caminhos absolutos de bind são os **do host do daemon**, também quando Dockge está em contêiner. Implante a stack; não escolha o perfil `worker`.
- **Portainer:** no endpoint **Docker Standalone**, faça **Stacks → Add stack → Web editor**, nome exclusivo, cole o YAML e preencha **Environment variables**. Clique em **Deploy the stack**. Não habilite atualização automática, webhook nem perfil de worker. Os binds absolutos evitam depender do diretório temporário do editor. [Guia oficial de stacks](https://docs.portainer.io/user/docker/stacks/add).
- **Compose V2 pela CLI:** na pasta da stack, salve o YAML como `compose.yaml` e as variáveis em `.env` (modo 0600). Execute `docker compose config --quiet && docker compose pull web && docker compose up -d --wait web`. Com o arquivo chamado `compose.image.yaml`, use `docker compose -f compose.image.yaml` em todos esses comandos. O Compose de build do repositório é outro arquivo.

Só a porta **127.0.0.1:48150** do host é publicada. Use o endereço local no host ou o proxy reverso HTTPS existente, por exemplo o CloudPanel. Não é necessário criar credencial de deploy nem conectar o GitHub Actions ao servidor.

**Proxy TLS opcional:** use uma origem HTTPS dedicada; defina `PONTO_WEB_BOOTSTRAP_ORIGIN=https://ponto.exemplo.br` sem barra final. Preserve o Host original e **sobrescreva** X-Forwarded-Proto com o esquema do proxy. Defina `PONTO_WEB_PROXY_IPS` com o IP exato do peer confiável do proxy visto pelo Uvicorn (pode ser o gateway da bridge, não o IP do navegador); não use `*` e não exponha a porta. Configure limite de tentativas de login no proxy. Se seu proxy Docker não alcança o loopback do host, não abra a porta como remendo: use uma rede dedicada de proxy com controle e sem publicação pública direta, ou use o túnel.

## 4. Primeiro acesso e evidência

1. A raiz deve levar a **Primeiro acesso**. O operador autorizado consulta o segredo em terminal privado com `sudo cat "$BASE/secrets-homolog/bootstrap"`; use-o no formulário, escolha o usuário e uma **outra senha**, de 14–128 caracteres ASCII imprimíveis, e confirme. Não há login/senha padrão.
2. Ao voltar à raiz, autentique-se com as novas credenciais. `/setup` agora retorna 404; o token não recupera senha, não recria administrador e não habilita alteração de contas existentes.
3. Remova **apenas o arquivo do token** de uma instalação concluída, zere o campo `PONTO_WEB_BOOTSTRAP_TOKEN_FILE` (e o token direto, se usado) e recrie/reimplante o serviço. Preserve as pastas de dados e segredos. Teste o acesso de novo com o mesmo login; instalações existentes não devem retornar ao formulário.
4. A stack web deve estar `healthy`. A API recebe entregas HTTPS iniciadas no estabelecimento. Não existe URL ou credencial da LAN em `.env`. Não é necessário iniciar trabalhador de coleta no servidor; a exportação original de AFD e o acesso web funcionam sem o Conector. Quando autorizado, gere a credencial em **Configuração → Estabelecimentos**, vincule o REP correto e configure o endereço HTTPS do Gestor no **Conector local**. Rotação invalida imediatamente a chave anterior. O perfil Compose `worker` de compatibilidade é apenas monitor passivo, somente leitura: não chama a LAN e não processa coletas.

## Worker, diagnóstico e reversão

O perfil `worker` é opcional e não é exigido pela ponte. Ele opera **somente como monitor de leitura de SQLite**: renova seu heartbeat privado depois de uma consulta bem-sucedida. Um heartbeat ausente/velho (>150 s) dá falha de saúde do monitor, não do REP. Não existe poller de equipamentos no servidor. Solicitações ficam persistidas até o Conector do estabelecimento buscá-las por HTTPS (ou até expirarem); acompanhe as entregas e o escopo na guia Coletas.

Registre commit, digest, comportamento testado e versão anterior. Para uma cópia consistente simples, **pare web e worker**, arquive a pasta de dados integral (incluindo SQLite/WAL/SHM, se presentes) em destino **privado fora do volume**, conserve dono/permissões e teste restauração em **outra pasta vazia**. Recrie os serviços só após a cópia. Não execute `down -v` nem remova banco/AFDs para corrigir saúde. Ao reverter uma versão que alterou schema, use digest anterior com **cópia compatível de antes da atualização**, sem sobrescrever a pasta que contém os dados mais recentes. Rollback do piloto não altera o coletor anterior.

## Build local (sem pacote GHCR)

Com o checkout do commit revisado, `compose.yaml` original da raiz continua aceitando `docker compose -p ponto-build-homolog build web && docker compose -p ponto-build-homolog up -d --wait web`. Usa volume **nomeado** do projeto, não os binds da stack de imagem. Em instalação nova, configure o token direto em `.env` privado ou monte explicitamente seu arquivo somente leitura em `web` e aponte `_FILE` ao caminho interno. Reserve porta diferente se ambas as stacks coexistirem. Não renomeie um projeto que já tenha dados esperando encontrar o mesmo volume. Build local **não é** prova de publicação/visibilidade no GHCR e não exige merge.


Para produção separada, administração SQLite e MinIO opcional, consulte [Infraestrutura e operação](INFRAESTRUTURA.md).
