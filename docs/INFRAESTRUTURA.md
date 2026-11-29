# Infraestrutura e operação do Ponto Manager Web

## O que veio como referência do Escriture

A referência orientou a separação de desenvolvimento/produção, imagens base revisáveis, Compose por imagem, pacote offline, volumes privados, diagnóstico e recuperação. O Ponto Manager mantém seu próprio código, nome e contrato. Não importamos código privado, imagem, licença, token, pasta de dados ou configuração daquele projeto.

- **Banco transacional:** SQLite local continua sendo a fonte de verdade do ponto; não instalar Postgres, não migrar marcações por causa do Compose. Use um único nó Docker, disco local, e mantenha SQLite/WAL no mesmo volume.
- **Objetos:** MinIO é uma opção independente de armazenamento de cópias portáteis de backup. O web e o worker não se conectam ao MinIO; desligar o servidor de objetos não interrompe o ponto, e arquivos ativos não migram automaticamente. Um MinIO no mesmo host não substitui cópia externa criptografada.
- **Administração:** CLI no host para status, snapshots, verificação e preparar restauração em novo diretório. Não há serviço de banco ou porta administrativa extra. MinIO tem apenas operações administrativas locais no Compose privado.

## Git, imagens e lançamento

| Entrada | Resultado |
| --- | --- |
| PR para `develop` | Testes, lint, build da Vue, OCI importável, prova de instalação e backup/restauração em runner descartável e artefato Docker offline. Não publica GHCR. |
| PR para `main` | Só aceita promoção da `develop` do mesmo repo, com os mesmos checks. Revisão, proteção de branch e merge humano continuam necessários. |
| Push oficial em `develop` | Pré-release/alias develop, após validação. |
| Push oficial em `main` | Release estável somente após comprovar a PR de promoção já mesclada; publica os mesmos bytes OCI validados. |

Para fixar o build, configure no CI as variáveis não secretas `PONTO_NODE_BASE` e `PONTO_PYTHON_BASE` como imagens revisadas com `@sha256:<digest>`. Os mesmos argumentos funcionam no Compose de build e em `docker build --build-arg PONTO_NODE_BASE=... --build-arg PONTO_PYTHON_BASE=... .`. Sem configuração, preservamos as bases nativas públicas Node 24/Python 3.12. Não hospede cópias das imagens privadas do Escriture. Para reproduzir o ambiente offline, importe o **artefato final** verificado da PR, conforme [OFFLINE.md](OFFLINE.md), em vez de recompilar dependências ou retaguear outra revisão. `compose.image.yaml` continua exigindo digest de manifesto; não use SHA do Git no campo de digest.

Proteja `develop` e `main` nas regras do GitHub, marque a verificação CI como obrigatória, exija PR, bloqueie force-push e confira os status antes de promover. Este código não altera regras remotas, não habilita merge automático e não instala Docker/CloudPanel.

## Instalar como ambientes separados

Siga [INSTALAR.md](INSTALAR.md). Para produção, use uma **stack independente**, outro diretório de dados e segredos, porta loopback exclusiva e o digest publicado do canal estável. Mantenha o mesmo `compose.image.yaml` e defina conscientemente `PONTO_WEB_IMAGE_REPO`, `PONTO_WEB_IMAGE_SHA256`, `PONTO_WEB_DATA_DIR`, `PONTO_WEB_SECRETS_DIR` e `PONTO_WEB_PORT`. Exemplo de caminhos separados: `./data-homolog` e `./data-prod`. Nunca torne WAL/SHM compartilhado entre duas stacks. Nada deste projeto precisa acessar banco MySQL/Laravel.

## Administrar e restaurar SQLite

Execute como operador autorizado do daemon Docker, no diretório do Compose. Arquivos de banco podem conter registros pessoais; mantenha o diretório de backup privado, e **não** distribua o banco junto ao pacote instalador.

```sh
scripts/deploy/db-admin.sh status
scripts/deploy/db-admin.sh backup
scripts/deploy/db-admin.sh verificar /caminho/privado/backup.sqlite3 SHA256
scripts/deploy/db-admin.sh restaurar /caminho/privado/backup.sqlite3 SHA256 /caminho/nova-base-de-ensaio
```

O comando `backup` usa a API SQLite Backup em vez de copiar um banco com WAL ativo. Salva no volume privado e informa SHA e nome. `verificar` monta a pasta somente para leitura e exige permissão de leitura para UID 10001. `restaurar` exige SHA conhecido e caminho ainda inexistente, valida a estrutura e prepara a cópia no novo caminho sem substituir a instalação atual. Ajuste explicitamente dono/permissões apenas na pasta nova para UID/GID 10001, e suba uma stack descartável com a base restaurada para validar antes de qualquer corte operacional. No pacote offline, selecione `PONTO_COMPOSE_FILE=compose.offline.yaml` e carregue a imagem com `load-offline.sh` primeiro. O script está na raiz do pacote como `./db-admin.sh`.

## MinIO opcional e fechado

Use o Compose de objetos `compose.objects.yaml` **separado** e revise a compatibilidade/licença/política de atualização da imagem MinIO que sua equipe aprovar. O release fornece uma imagem verificada para o Compose opcional. A imagem selecionada deve disponibilizar `minio`, `mc`, shell e utilitários Linux de checksum; use versão aprovada pinada por digest. A API e o console não são publicados no host. A rede interna liga somente o servidor à ferramenta de transferência descartável. Arquivos de credenciais são montados separadamente, nunca na aplicação.

```sh
sudo install -d -o 10001 -g 10001 -m 0700 objects objects-secrets backup-transfer
sudo sh -ec 'set -C; umask 077; openssl rand -hex 16 > objects-secrets/user;
  openssl rand -hex 32 > objects-secrets/password;
  chown 10001:10001 objects-secrets/user objects-secrets/password; chmod 0400 objects-secrets/user objects-secrets/password'
export PONTO_OBJECT_IMAGE='ghcr.io/wkarts/argws-ponto-manager-fastapi-minio@sha256:<digest-de-OBJECTS-IMAGE-ONLINE>'
docker compose -p ponto-objetos --profile objects -f compose.objects.yaml up -d objects
docker compose -p ponto-objetos -f compose.objects.yaml run --rm --no-deps object-transfer init
```

1. Crie e verifique um backup portátil, anote o SHA-256 e copie para o diretório privado `backup-transfer/CHAVE.sqlite3`, com CHAVE igual ao checksum de 64 hexadecimais e leitura pelo UID 10001.
2. Use o comando `docker compose -p ponto-objetos -f compose.objects.yaml run --rm --no-deps object-transfer put CHAVE` para gravar. `list` lista objetos. `get CHAVE` baixa para a pasta de transferência, confere o hash e nunca sobrescreve um arquivo local.
3. Examine e restaure em diretório novo usando a CLI SQLite. Para retenção/expurgo, prefira backup externo/testado e política documentada; não há remoção automática neste Compose.
4. No ZIP, carregue as imagens com `load-offline.sh` e use `compose.objects.offline.yaml` para essa extensão. O cofre não é iniciado com o Compose da aplicação. Sem o perfil opcional, web e worker usam SQLite no próprio volume, sem PostgreSQL ou Redis.

A imagem de objetos é construída das revisões fixadas de MinIO e mc, testada em rede privada, arquivada e promovida pelos mesmos bytes. Inclui os códigos-fonte e licenças upstream em `/usr/share/ponto-objects-source`. A versão por SHA no GHCR e o Compose do ZIP usam o manifesto verificado. Revise os termos upstream antes de redistribuir a imagem. O pacote não muda a tecnologia de persistência.

A base Python de execução fica em `ghcr.io/wkarts/argws-ponto-manager-fastapi-base`: recebe uma tag por hash da definição do estágio de runtime, dependências e arquitetura. O fluxo reutiliza a base por digest; só publica nova base quando a chave muda ou ainda não existe no registry. Para atualizar a imagem oficial de origem, revise e mude o pin de `PONTO_PYTHON_BASE`. A base não é um serviço do Compose e não precisa ser baixada para instalar a imagem final.

Referência das variáveis de segredo: [documentação Docker oficial MinIO](https://github.com/minio/minio/blob/master/docs/docker/README.md).
