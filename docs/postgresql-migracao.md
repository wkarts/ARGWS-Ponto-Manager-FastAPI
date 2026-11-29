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
   contagens e ordenação dos arquivos/entregas são preservados. Arquivos que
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
