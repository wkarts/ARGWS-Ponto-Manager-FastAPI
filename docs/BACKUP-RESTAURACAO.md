# Backup e restauração do Gestor FastAPI

O serviço guarda as informações em SQLite. **Não copie só o .sqlite3 de um volume ativo:** alterações persistidas ainda podem estar no WAL. Faça uma cópia consistente pela própria imagem, sem instalar dependências:

```sh
docker compose exec -T web mkdir -p /data/backups
docker compose exec -T web python -m app.backup create \
  /data/ponto-web.sqlite3 /data/backups/ponto-AAAA-MM-DD.sqlite3
docker compose exec -T web python -m app.backup verify \
  /data/backups/ponto-AAAA-MM-DD.sqlite3 --expect-sha256 HASH_INFORMADO_NA_CRIAÇÃO
```

Os comandos operam sobre o serviço `web` da stack correta. A cópia é feita pela API de backup do SQLite, com integridade e vínculos conferidos. O comando cria arquivo 0600 e recusa sobrescrever qualquer destino; escolha a cada backup um nome novo. Use volume local Docker com suporte a hard link. Não use o espaço no mesmo volume como única cópia: retenha o arquivo verificado e o hash separadamente em armazenamento privado. Ele contém dados de pessoal, arquivos AFD, comprovantes e hashes de credenciais; não exponha em Git, e-mail ou storage público.

## Restaurar sem sobrescrever a base em operação

1. Confirme o SHA-256 do arquivo portátil. Prepare **outro diretório privado**, no servidor de homologação/recuperação, e outra stack Compose (nome e porta distintos). Dê ao diretório acesso somente ao UID/GID 10001 e ao operador do host, seguindo o [guia de implantação](INSTALAR.md).
2. Copie o backup para esse diretório novo com nome `ponto-web.sqlite3` e modo 0600. Não leve `-wal`, `-shm` ou arquivos de outro banco. Use `PONTO_WEB_DATA_DIR` dessa nova stack apontando só para o diretório restaurado. Preserve a base ativa, o arquivo de origem e o manifesto antigo.
3. Suba a imagem exata aprovada, sem expor a instância à produção. Entrar com as contas restauradas não deve reabrir `/setup`. Confira a empresa, versão dos fechamentos, arquivos e checkpoint antes de qualquer corte. O teste automatizado usa volume separado, credenciais sintéticas e repetição HTTPS; não é recomendação para redirecionar produção.
4. A cópia pode restaurar um estado anterior de revogação de usuários/tokens. Antes de expor a instância restaurada, revise contas, rotacione credenciais e tokens do Conector quando necessário e compare checkpoints. Não conecte dois coletores ao mesmo REP.

O subcomando `verify` não repara ou escreve dados; o utilitário não tem opção de restaurar por cima de um banco existente. Regras de janela, retenção e acesso ao backup pertencem ao responsável pela operação.
