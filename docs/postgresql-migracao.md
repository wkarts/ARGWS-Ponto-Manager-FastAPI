# Migração Ponto Manager para PostgreSQL

PostgreSQL é o destino. SQLite é aceito aqui exclusivamente como origem de
uma cópia consistente do Ponto Manager **Web** (schema FastAPI), nunca como
banco de implantação. Não forneça uma base Rust diretamente a esse comando:
ela tem outro layout; aplique primeiro as ferramentas de prévia, conciliação e
migração do legado a uma cópia Web e revise as divergências antes de avançar.

1. Em homologação, pare as escritas na origem. Gere uma cópia portátil com
   `python -m app.backup create ORIGEM DESTINO` na versão SQLite suportada.
   Não copie o arquivo de banco ativo sem os WALs. Guarde o SHA-256 informado,
   proteja a cópia e confirme o comando em uma cópia fictícia.
2. Suba um PostgreSQL dedicado e vazio. Pare a aplicação/worker no destino.
   Forneça a conexão por `PONTO_WEB_POSTGRES_DSN_FILE` (preferível) ou
   `PONTO_WEB_POSTGRES_DSN`; não preencha ambos.
3. Execute na imagem do Ponto Manager:
   `python -m app.postgres_admin import-sqlite CÓPIA --expect-sha256 SHA256`.
   A saída informa contagens por tabela. A transferência não escreve no arquivo
   original, não sobrescreve banco populado e aborta integralmente em
   divergência. Não ignora tabelas/colunas desconhecidas. IDs, sequências,
   contagens e ordenação dos arquivos/entregas são preservados. Se a Bridge
   v3 já estava instalada na origem, o identificador público da empresa, os
   hashes das credenciais, o vínculo de inventário e os recibos permanecem
   válidos no mesmo escopo. Nenhuma associação é inferida pelo UUID antigo
   do relógio e um esquema parcial da Bridge é recusado. Arquivos que
   vieram da base Web permanecem inicialmente legíveis como binários legados.
4. Compare acessos por empresa/estabelecimento, AFD e marcações, apuração,
   histórico, abonos, fechamentos, relatórios e efeitos sobre a folha em
   homologação. Preserve os backups e mantenha a origem sem escritas até
   aprovar a troca; não faça escrita simultânea nas duas versões.

### Backup PostgreSQL

Use `pg_dump --format=custom --no-owner --no-privileges` da família de
versão suportada do servidor; forneça conexão usando configuração libpq e
segredo protegido, não em argumentos nem no histórico do shell. Gere e guarde
separadamente o SHA-256. Valide-o antes de restaurar e confira o inventário com
`pg_restore --list`. Restaure com
`pg_restore --single-transaction --exit-on-error --no-owner --no-privileges`
**em um banco dedicado e novo**, sem `--clean`, e apenas de fonte própria
verificada. Faça testes de leitura pelo aplicativo nesse destino e backup
coordenado dos objetos MinIO quando o armazenamento externo estiver ativo.
Um dump PostgreSQL, sozinho, não conserva objetos referenciados.

### MinIO operacional e restauração coordenada

O stack exige credenciais privadas por arquivo e bucket existente. A criação
de AFD, anexos de abono e CSVs arquivados conserva os metadados e vínculos no
PostgreSQL, mas escreve os novos arquivos no bucket privado. A API não
expõe as chaves do bucket e verifica o SHA-256 dos bytes no download; arquivo
indisponível retorna 503 e conteúdo divergente, 409. Um arquivo copiado do
SQLite continua legível; a cópia do PostgreSQL inclui seus bytes legados.
Uma falha que reverta a transação depois de enviar ao MinIO pode deixar objeto
sem referência. O app não tem permissão de exclusão e o backup não reaproveita
objetos sem referência.

Pause escritas e deixe web/worker parados antes de reunir as duas metades
do mesmo backup. Proteja a cópia usando um diretório privado e cifrado:

- Faça o dump PostgreSQL e anote seu SHA-256.
- Exporte o inventário e os objetos do mesmo estado:
  `python -m app.postgres_objects export DIRETORIO_NOVO`.
- Guarde os dois SHA-256 e os dois conjuntos.
- Restaure primeiro o dump em PostgreSQL novo, depois aponte para um bucket
  privado de ensaio e execute
  `python -m app.postgres_objects restore DIRETORIO --expect-sha256 SHA256_DO_MANIFESTO`.
  Valide igualdade do inventário e dos três tipos de download autenticados
  antes de liberar o sistema. Não sobrescreva a instalação que está em uso.

Para CI com PostgreSQL 17 e MinIO já inicializados: configure
`PM_PG_TEST_DSN` da instância descartável (permissão de criar schema e banco),
`PM_S3_TEST_ENDPOINT`, `PM_S3_TEST_BUCKET`, `PM_S3_TEST_ACCESS_KEY` e
`PM_S3_TEST_SECRET_KEY` exclusivamente de um bucket de ensaio; rode
`pytest -q tests/test_postgres.py`. Sem endpoint, o cenário MinIO real é
marcado como indisponível, não como aprovado. Em runner com cliente libpq
fora do PATH, `PM_PG_TEST_BIN` aponta para a pasta de `pg_dump`/`pg_restore`.
