# Rollout controlado de homologação

**Publicar ≠ implantar.** No ponto de partida `fdf69e3d`, havia validação, imagem
OCI, pacotes offline, boot efêmero e prova de restauração no runner. Nenhum
desses passos muda um destino persistente. Os arquivos da referência Escriture
9.4 separam Compose de homologação/produção, volumes e release; aqui o destino
persistente é explícito e a troca de versão tem checagem e retorno seguro. Não
há credenciais do Escriture ou implantação configurada neste repositório.

| Etapa | Resultado |
|---|---|
| CI da PR | Prova runner; nenhum destino real. |
| Pré-release develop ou candidata PR protegida | Disponibiliza imagem se o mantenedor autorizar a publicação. Não roda deploy. |
| Instalação inicial | Operador prepara a stack homolog conforme [INSTALAR.md](INSTALAR.md) e cadastra seu digest/volume. |
| Rollout manual aprovado | Troca um digest por outro na stack homolog enrolada. Nenhuma ação em produção. |

## Configuração que o mantenedor ainda precisa autorizar

1. **Host homolog exclusivo:** Docker Standalone Compose V2, Python 3.12,
   porta apenas loopback, proxy HTTPS dedicado e espaço para dois ou mais
   volumes SQLite privados. Defina usuário/UID de operação para modo
   rootful/rootless conforme a política do host. A imagem usa 10001:10001;
   a conta SSH precisa de acesso só a esta operação e o mapeamento que permita
   ao contêiner ler e gravar nos volumes. Acesso Docker rootful é privilegiado;
   prefira daemon isolado ou rootless dedicado, não a conta/setor de produção.
2. **Conjunto local revisado:** um administrador instala o script
   `scripts/deploy/rollout.py` e o Compose image-only da revisão aprovada em
   caminhos de propriedade do administrador. O acesso SSH não deve poder
   alterar nenhum desses arquivos. O diretório operacional
   `/opt/ponto-homolog-rollout` contém `config.json`, `compose.image.yaml`,
   `secrets/`, `volumes/`, e o registro privado `active.json`. Crie tudo
   explicitamente e verifique permissões, sem reaproveitar diretórios/volumes
   da produção. Nenhuma senha padrão.
3. **Stack previamente ativa e registrada**: inicie o web com digest
   homolog pelo guia de instalação (sem worker), faça o bootstrap inicial,
   apague o segredo e recrie o web. Registre a referência
   `imagem@sha256:<64 hex>` e o nome do diretório em `volumes/` com base
   SQLite `ponto-web.sqlite3`. Exemplo de **formato**, não é um recibo:

   ```json
   {"active":{"pin":"ghcr.io/wkarts/argws-ponto-manager-fastapi-homolog@sha256:<digest-verificado>","volume":"baseline"}}
   ```

   Exemplo de configuração local (substitua o domínio e o IP visto pelo app):

   ```json
   {"project":"ponto-homolog-seu-ambiente","port":48150,"proxy_peer":"127.0.0.1","maintenance_url":"https://homolog.example.invalid/health/live"}
   ```

4. **Manutenção do proxy:** suspenda webhooks/conectores/worker e qualquer
   tráfego direto de loopback. O proxy deve negar tráfego à aplicação com
   HTTP 503 em todo o domínio até fim das verificações. Somente o bloco
   dedicado à manutenção deve devolver o cabeçalho
   `X-Ponto-Rollout-Maintenance: homologacao` (no Nginx, use `add_header
   X-Ponto-Rollout-Maintenance homologacao always;` no bloco que retorna
   `503`). O script exige os dois na URL HTTPS registrada antes da troca e
   antes de confirmar. Um 503 comum da aplicação não autoriza deploy.
   Uma sonda de URL não substitui a regra global do seu proxy. O workflow
   nunca altera proxy nem reabre tráfego sozinho.
5. **SSH restrito:** associe uma chave específica ao comando forçado que
   executa o script instalado, com `restrict` em `authorized_keys`.
   Não habilite shell geral, PTY, agent forwarding, túneis ou escopo de
   produção. O programa aceita só três campos: `deploy|rollback`, pin
   atual e pin solicitado. Digests fora dos pacotes allowlisted e imagens
   sem rótulo de candidata/pré-release do Ponto Manager são rejeitados.
6. **GitHub Environment `ponto-homologacao`:** configure autorização
   de branch `develop` protegida, reviewers obrigatórios e bloqueio de
   autoaprovação quando disponível. Defina `PONTO_HOMOLOG_ENABLE=true`,
   `PONTO_HOMOLOG_SSH_HOST`, `PONTO_HOMOLOG_SSH_PORT`,
   `PONTO_HOMOLOG_SSH_USER` e os secrets
   `PONTO_HOMOLOG_SSH_KEY` e `PONTO_HOMOLOG_KNOWN_HOSTS`. A linha
   known_hosts deve vir do console do host ou canal verificado,
   nunca de aceitação automática em rede. O Docker no host precisa de
   acesso de **leitura** ao pacote privado por digest, se necessário.
   O workflow manual só aparece depois que seu arquivo existir na
   branch padrão do GitHub. A PR não instala o workflow no host, aprova
   Environment, cria usuário, atribui chaves ou publica a imagem.

## Aplicar, verificar e voltar

1. Compare o recibo de publicação, os checks do commit e o digest exato
   do candidato; compare o digest ativo com `active.json`. Não use tags.
2. Entre em manutenção e dispare **Rollout homologação aprovado** em
   `develop`, operação `deploy`, com os dois pins. O revisor verifica
   destino e pin antes de aprovar. Alternativa: executar o mesmo script no
   console da homologação, se o operador tiver autorização explícita.
3. O script confere que só web roda e que o contêiner real usa exatamente
   o pin e o bind aprovados. Adquire lock, verifica a imagem alvo, registra
   journal, para o web, cria snapshot SQLite em pasta nova e inicia o
   candidato. Health e checagem da imagem/volume vêm antes do commit de
   estado. O banco anterior não é substituído. Erro de boot religa o
   estado antigo; se isso também falhar, preserva `pending.json` e a
   manutenção. Não existe override permissivo.
4. Confira `active.json`, health via túnel seguro e um fluxo sintético
   representativo. Só depois remova a manutenção no proxy. Não reutilize
   esses caminhos como se fossem produção.
5. Para retorno pós-ativação repita a janela com `rollback`, pin atual e
   pin anterior. O script **não restaura o snapshot velho por cima dos
   dados novos**: faz uma nova cópia da base atualmente ativa e usa a
   imagem anterior nessa cópia quando o schema for compatível. Se o schema
   divergiu, se a imagem altera o schema ao iniciar, ou o pin não for o
   último anterior, o retorno automático é bloqueado e o estado atual
   permanece; o operador planeja recuperação/migração sem perda ou
   replica os registros novos com ferramenta validada.
6. Interrupção brusca com `pending.json`: mantenha 503 e conectores
   suspensos. Compare o registro ativo e os pins/volumes no journal com
   `docker inspect` e as cópias. Em console autenticado, religue o pin e
   volume do último registro ativo usando a mesma stack Compose e teste
   localmente. Arquive o journal só depois de confirmar esse estado;
   não apague volume por engano. Elimine cópias antigas apenas por política
   externa de retenção revisada. Não há limpeza automática.

## Prova da PR

Os testes de contrato exercitam pins inválidos, destino/scope, falha de
boot, retorno e dados SQLite preservados. No runner GitHub descartável,
a prova de instalação executa push e pull por digest em um registry
privado de loopback, e valida o manifesto que o registry realmente
retornou. Opera Compose e volumes sintéticos; mapeia os nomes permitidos
do GHCR aos digests reais do registry local. Promove uma imagem saudável,
volta mantendo um marcador da base mais nova e recupera a versão
conhecida após falha induzida. O backup armazenado no MinIO antes da troca
é recuperado e verificado byte a byte depois. O ensaio de publicação de
pré-release/estável executa o publicador com API e registry simulados:
valida inventário, digest/alias e recusa sobrescrita sem publicar.
A sonda HTTPS externa e o transporte SSH reais não são acionados nesta PR.
Confirme a conclusão do job no SHA revisado antes de anunciar que passou.
