# Validação e publicação do Ponto Manager Web

Os workflows adaptam os papéis de CI e Release do ZIP Escriture para este **repositório web independente**. Não há matriz desktop, acesso a equipamento de ponto, push de commits, merge, deploy ou alteração automática de servidores. Todos os jobs rodam em Ubuntu; imagem para Linux/amd64.

| Entrada | Resultado |
| --- | --- |
| PR com base em `develop` ou `main` | Checkout do merge de teste; build Vue, pytest, fluxo Chromium desktop/mobile com dados sintéticos, Compose e smoke HTTP na imagem. Sem permissão de escrita, secrets, release ou publicação GHCR. |
| Push integrado em `develop` | Revalida o SHA real; cria pré-release GitHub com pacote offline de homologação e publica a versão e o alias `develop` no GHCR. Nunca toca em `latest`. |
| Push em `main` | Só prossegue se o SHA for o merge de uma PR `develop → main` **do mesmo repositório** com merge confirmado por uma pessoa. O resumo registra número da PR, autor do merge e SHA. Revalida, cria release estável com pacote offline de produção e promove `latest`. Push direto não publica. |
| Feature ou tag isolada | Não publica. Não há gatilho manual com destino arbitrário. |

## Preparação no GitHub

A aplicação precisa estar na raiz de seu próprio repositório: `frontend/`, `app/`, Dockerfile e `.github/`. Proteja `develop` e `main`, exija a verificação **Testes, interface e imagem Linux**, revise mudanças nos workflows e impeça force-push. Para `main`, exija PR explícita da branch `develop`. O merge humano é a decisão para promover; um único mantenedor pode fazê-lo. A quantidade de revisores obrigatórios (inclusive zero) fica nas regras de proteção do seu repositório. O primeiro push direto que instala `main` não é uma release. Permita ao token de Actions gravar pacotes e releases apenas no job publicador; se o pacote GHCR já existir, vincule-o ao repositório e permita o acesso de Actions. Restrinja gravações concorrentes externas nas tags de versão e canal.

## SemVer e proveniência

`VERSION` contém o piso da linha (inicial: `0.1.0`), não um contador por execução. A primeira estável assume o piso; depois, o workflow incrementa o patch da maior tag estável ancestral, respeitando um novo piso quando se decide uma nova linha. As tags Git gerenciadas são leves e começam por `v`; as tags da imagem são a versão **sem v**. Em `develop`, o sufixo `-dev.N.gSHA12` usa a altura de primeiro pai e a revisão, não o número de tentativa. A linha da pré-release enxerga somente tags estáveis já no histórico de `develop`; integre o histórico de volta para refletir a nova estável. Nunca reescreva o histórico ou recicle uma tag. O workflow não altera a versão do package.json.

O nome da imagem é `ghcr.io/<owner>/<repositório>` em minúsculas. A imagem construída é serializada em OCI, recarregada e exercitada sem rede externa (probe HTTP, JS e assets servidos). Na release, um artefato interno do mesmo run leva o arquivo e SHA-256 até o job autorizado; esse job não reconstrói o container, verifica rótulos/revisão/versão e publica com preservação de digest. O recibo da release contém a referência `ghcr.io/...@sha256:...`, recomendada para implantação/reversão. Os aliases são movidos apenas depois de verificar anexos, release publicada e HEAD do canal. A mesma imagem executa a API ou o worker, conforme o comando do Compose.

## Anexos de release por canal

Na página **Releases**, a pré-release de `develop` terá somente o ZIP de homologação;
o release estável de `main` terá somente o ZIP de produção. Cada um é acompanhado
por `-MANIFEST.json` e `-SHA256SUMS` no mesmo canal. O manifesto registra o
commit, versão, perfil, digest OCI, ID Docker e hash do ZIP; o conteúdo pronto
para instalação inclui Compose offline, Compose por digest, `.env.example` sem
segredos, imagem Docker e documentação. O MinIO continua opcional e seu binário
não faz parte do ZIP. A prova de boot usa o próprio pacote, em Docker descartável.

O ZIP usa os bytes da imagem OCI validada, sem recompilar o aplicativo. Um release
novo fica em **rascunho** até que os três anexos estejam presentes com os hashes
certos. Nenhum anexo existente é sobrescrito. Os dois artefatos de uma PR não são
esses anexos publicados e não carregam uma aprovação de produção.

## Falhas e novas tentativas

Prefira **Re-run failed jobs** para retomar uma publicação parcial usando o OCI original (retenção: sete dias). Tags de outro commit, revisões desatualizadas ou digests conflitantes interrompem a publicação. Uma release finalizada pode ser conferida de novo com os mesmos bytes. Se a reconstrução mudar o digest ou um anexo já existir com hash diferente, falhe sem substituir; retome com o OCI original e confira o inventário antes de qualquer promoção. A gravação do pacote, da release e do alias ocorre em serviços separados, sem atomicidade; depois de erro, confira a etapa e o recibo. Não apague tags para forçar uma correção: faça outra PR. A publicação no GitHub só pode ser comprovada por uma execução real depois da instalação dos arquivos.

## Candidata pré-merge da PR #1

Exceção **separada da release de canal**: `.github/workflows/candidate.yml` jamais é disparado por `pull_request` ou num push normal de feature/develop/main. Produz só `ghcr.io/wkarts/argws-ponto-manager-fastapi-homolog:pr-1-sha-<40 hex>` e o respectivo digest. Sem Release ou tag Git, sem alterar `:latest`, `:develop`, `:main`, pacote de produção ou VPS. Publicação e implantação são passos e decisões diferentes.

O **workflow_dispatch só é acionável se este arquivo já existir na branch padrão** ([GitHub Actions: workflow_dispatch](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch)). Disponibilizá-lo somente na PR não faz aparecer *Run workflow*. Mesmo depois de instalado na padrão, o disparo precisa apontar para a **ref protegida de homologação**, nunca para a padrão:

```sh
gh workflow run candidate.yml --repo wkarts/ARGWS-Ponto-Manager-FastAPI \
  --ref homologacao/fastapi-pr-1 -f expected_sha=<SHA-de-40-hex-da-PR-1>
```

**Como um mantenedor pode autorizar uma publicação antes do merge, sem tocar develop/main:** prepare antes uma ruleset ativa/aplicável ao **nome exato** `homologacao/fastapi-pr-1`, inclusive quando a branch ainda não existe. Restrinja **criação e atualização** ao mantenedor/time designado; bloqueie force-push/remoção pelos demais. Confira as permissões Actions e do pacote isolado; se não conseguir garantir a proteção efetiva da ref, **não use o caminho de push**. Um push de código não revisado com permissão de packages seria perigoso. Leia todos os workflows e scripts do SHA e confira o autor, mudanças e checks da PR. O próprio gate se recusa a seguir sem `ref_protected`, mas essa indicação sozinha não certifica quais regras o mantenedor configurou.

Só depois de revisão **e de decisão explícita de gerar o pacote**: em checkout com `origin` conferido apontando para o repo acima, use sua própria credencial de mantenedor (não o `GITHUB_TOKEN` de outro workflow). Confira a saída e **substitua** o marcador pelo SHA completo que você revisou; não copie automaticamente o HEAD móvel.

```sh
git remote get-url origin
gh pr view 1 --repo wkarts/ARGWS-Ponto-Manager-FastAPI --json state,headRefName,headRefOid,baseRefName,isCrossRepository
git fetch origin refs/pull/1/head
revisado='<SHA-completo-revisado>'
test "$(git rev-parse FETCH_HEAD)" = "$revisado" && \
  git push origin "$revisado:refs/heads/homologacao/fastapi-pr-1"
```

A criação/atualização **não forçada** dessa única branch é a autorização operacional do workflow `push`; um push para a branch de trabalho **não** o dispara. Não crie ref de homologação automaticamente em workflows da PR. Se o SHA já está na branch e o workflow não estiver na padrão, refazer o mesmo push não gera evento: use **Re-run failed jobs** da execução existente se apropriado, ou valide um próximo SHA revisado e fast-forward. Não force o push, não apague branch para disparar. Sem permissão de proteção/publicação, use a instalação de build local.

O gate confere o SHA do evento/input, o SHA da ref, e a **PR #1 aberta, mesmo repo, de feat/ponto-web-fastapi para develop**. Exige mantenedor/admin inclusive ao reexecutar. Validação e smoke sem permissão de escrita; apenas o último job recebe `packages: write`, com conteúdo e PR somente leitura, e só copia os mesmos bytes OCI do artefato usando Skopeo. A permissão de Packages é por job, não uma ACL de tag: a restrição do alvo é também implementada no script e depende de revisão/proteção da ref. Apenas um run concorrente por candidata. Se a tag já existir com outro digest, falha, não a sobrescreve. O passo de instalação testa configuração por digest e, **sem registry público**, carrega o mesmo OCI no Docker local para provar stack image-only/UID, setup, reinício, persistência e worker isolado. O publicador reconfirma PR/ref antes da gravação e antes do recibo; registro e GitHub não são transacionais. Se o head mudar durante a cópia, um digest antigo pode existir sem recibo aprovado: não o implante.

O recibo do run identifica commit e `imagem@sha256:…`. Só anuncie “disponível” depois de run bem-sucedido e pull pelo usuário/endpoint pretendido; pacote GHCR pode nascer privado. Não amplie a visibilidade automaticamente. Veja [instalação no Dockge/Portainer](INSTALAR.md).

A montagem destes anexos roda em job separado sem permissões de escrita; o
publicador recebe a imagem e o pacote já testados da mesma execução e revisa
novamente o inventário. A PR também ensaia os dois pacotes de release com a
imagem temporária, sem credenciais nem tentativa de chamar o publicador.
