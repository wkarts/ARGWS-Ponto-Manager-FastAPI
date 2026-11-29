# Stack PostgreSQL e MinIO do Ponto Manager FastAPI

Use os perfis de homologação e produção com volumes e segredos distintos.
Não aponte este Compose para a revisão SQLite. PostgreSQL é obrigatório no
runtime; SQLite é apenas origem legada. MinIO armazena os arquivos do aplicativo
e não expõe API ou administração ao host. O aplicativo recebe apenas a
credencial do bucket, e o login no banco não é superusuário.
PgAdmin e Redis são opcionais; Redis não é requisito para iniciar esta aplicação.

Para a primeira inicialização, a partir desta pasta:

```sh
cp .env.develop.example .env
sudo python3 ./init-stack-secrets.py ./secrets-develop # ZIP de instalação
# Em checkout Git: sudo python3 ../../scripts/infra/init-stack-secrets.py ./secrets-develop
```

Preencha as referências por digest do canal e a origem pública HTTPS no `.env`.
O web é ouvido em loopback para seu proxy. Abra pgAdmin pelo perfil `tools`,
somente em loopback/túnel SSH. Não exponha essa porta diretamente à internet.
A integração ao login do próprio ERP ainda não substitui esse acesso
administrativo separado. O processo normal de instalação não ativa Redis.

A migração de dados é executada apenas contra um destino vazio com cópia
verificada e backup. Não transforme o volume SQLite em um volume PostgreSQL
nem remova o banco legado. O corte requer reconciliar AFD, vínculos, objetos
armazenados e fechamentos, e testar restauração de ambos os volumes em
ambiente independente.

No ZIP, `IMAGES.tsv` vincula cada tag e digest. Online, use `.env.example`
como base; offline, rode `bash load-offline.sh` e use `.env.offline.example`
como base. A opção offline não tenta puxar imagens. Inicie `docker compose up -d`
após gerar os segredos; acrescente `--profile worker` ou `--profile tools` se
necessário. Confira saúde do web e leia o procedimento de restauro antes do corte.
