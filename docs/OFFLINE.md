# Instalação offline da edição testada na PR
**Linux x86-64 com Docker Standalone**. Essa alternativa não exige baixar código-fonte, executar build, usar a conta GHCR, fazer merge ou implantar um relógio. O pacote é gerado na própria validação de PR do repositório, **depois** da prova de instalação com dados fictícios (sem equipamento externo). Seu usuário do GitHub pode precisar estar logado para baixar artefatos do Actions.

## Escolha o perfil

1. Em **GitHub → Actions → CI da PR → Artifacts**, baixe o artefato da execução que corresponde ao SHA revisado:
   - **Homologação:** `ponto-fastapi-homologacao-pr-N-...`, porta loopback 48150, dados e segredos `*-homolog`. É a preparação para o fluxo pré-release de `develop`.
   - **Produção (ensaio):** `ponto-fastapi-producao-ensaio-pr-N-...`, porta loopback 48151, dados e segredos `*-prod`. Testa o perfil destinado a `main`, mas **não é release estável**. Não conecte a bases ou relógios reais.
2. Extraia o ZIP em pasta própria no **host no qual o Docker do Dockge/Portainer roda**. Leia `PERFIL.md`. Os dois pacotes levam a mesma imagem testada, mas têm Compose, exemplo de parâmetros e diretórios diferentes.
3. Confira `REVISAO`: `HEAD_PR` deve coincidir com o head esperado da PR; `MERGE_TESTADO` é o commit temporário validado pelo GitHub, **não um merge real**. Confira também `VERSAO` e `IMAGE-MANIFEST-SHA256`. Execute `bash load-offline.sh`: ele valida checksums, carrega a imagem e confere revisão, ID e versão. Isto **não** inicia serviços.
4. Copie `.env.example` para `.env` com permissão 0600. Planeje sua origem/proxy, dados e segredos conforme `INSTALAR.md`. Use caminhos distintos por perfil, acessíveis ao UID/GID 10001, e crie o segredo de bootstrap no host. Não existe conta, token ou senha de fábrica.
5. Use a stack **compose.offline.yaml** (Dockge, Portainer standalone ou Compose v2), que contém a tag local e `pull_policy: never`. O Compose por digest `compose.homologacao.yaml` ou `compose.producao.yaml` só deve ser usado após o recibo do canal publicado. Mantenha o perfil worker e conexões externas desativados no primeiro teste.
6. Visite a URL configurada e defina seu administrador. Faça [backup SQLite consistente](BACKUP-RESTAURACAO.md) antes de atualização; recupere em volume novo antes de qualquer troca. MinIO é opcional para cópias de backup; não instala banco, não vem com binário no ZIP e não precisa estar ligado para o serviço subir.

Cada pacote passa por validação própria do Compose e por boot com dados sintéticos em volume isolado do GitHub. A validação de imagem anterior ao empacotamento também comprova TLS, transporte AFD fictício, persistência após reinício e restauração SQLite em volume novo. O proxy, dados e chaves de bancada não entram na imagem ou nos pacotes.

O identificador de imagem local, o SHA-256 do arquivo compactado e o digest do manifesto OCI no GHCR são valores diferentes. Este pacote não publica um digest no registro, não muda `:develop`/`:latest`, não cria GitHub Release e não inicia implantação. Artefatos de PR têm retenção limitada; guarde a cópia aprovada.

## Pacotes de canal em Releases

Fora da PR, abra **GitHub → Releases**: escolha o ZIP **homologação** na pré-release de develop, ou **produção** no release estável de main. Baixe também MANIFEST.json e SHA256SUMS do mesmo release e verifique com `sha256sum --check --strict *-SHA256SUMS` antes de extrair. No arquivo REVISAO dos anexos publicados, confira COMMIT_TESTADO e CANAL em vez de HEAD_PR/MERGE_TESTADO. O pacote ainda é de instalação manual: publicar não sobe nenhuma stack automaticamente.
