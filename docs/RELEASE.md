# Validação e publicação do Ponto Manager Web

Os workflows adaptam os papéis de CI e Release do ZIP Escriture para este **repositório web independente**. Não há matriz desktop, acesso a equipamento de ponto, push de commits, merge, deploy ou alteração automática de servidores. Todos os jobs rodam em Ubuntu; imagem para Linux/amd64.

| Entrada | Resultado |
| --- | --- |
| PR com base em `develop` ou `main` | Checkout do merge de teste; build Vue, pytest, fluxo Chromium desktop/mobile com dados sintéticos, Compose e smoke HTTP na imagem. Sem permissão de escrita, secrets, release ou publicação GHCR. |
| Push integrado em `develop` | Revalida o SHA real; cria pré-release GitHub e publica a versão e o alias `develop` no GHCR. Nunca toca em `latest`. |
| Push em `main` | Só prossegue se o SHA for o merge de uma PR `develop → main` **do mesmo repositório** com merge confirmado por uma pessoa. O resumo registra número da PR, autor do merge e SHA. Revalida, cria release estável e promove `latest`. Push direto não publica. |
| Feature ou tag isolada | Não publica. Não há gatilho manual com destino arbitrário. |

## Preparação no GitHub

A aplicação precisa estar na raiz de seu próprio repositório: `frontend/`, `app/`, Dockerfile e `.github/`. Proteja `develop` e `main`, exija a verificação **Testes, interface e imagem Linux**, revise mudanças nos workflows e impeça force-push. Para `main`, exija PR explícita da branch `develop`. O merge humano é a decisão para promover; um único mantenedor pode fazê-lo. A quantidade de revisores obrigatórios (inclusive zero) fica nas regras de proteção do seu repositório. O primeiro push direto que instala `main` não é uma release. Permita ao token de Actions gravar pacotes e releases apenas no job publicador; se o pacote GHCR já existir, vincule-o ao repositório e permita o acesso de Actions. Restrinja gravações concorrentes externas nas tags de versão e canal.

## SemVer e proveniência

`VERSION` contém o piso da linha (inicial: `0.1.0`), não um contador por execução. A primeira estável assume o piso; depois, o workflow incrementa o patch da maior tag estável ancestral, respeitando um novo piso quando se decide uma nova linha. As tags Git gerenciadas são leves e começam por `v`; as tags da imagem são a versão **sem v**. Em `develop`, o sufixo `-dev.N.gSHA12` usa a altura de primeiro pai e a revisão, não o número de tentativa. A linha da pré-release enxerga somente tags estáveis já no histórico de `develop`; integre o histórico de volta para refletir a nova estável. Nunca reescreva o histórico ou recicle uma tag. O workflow não altera a versão do package.json.

O nome da imagem é `ghcr.io/<owner>/<repositório>` em minúsculas. A imagem construída é serializada em OCI, recarregada e exercitada sem rede externa (probe HTTP, JS e assets servidos). Na release, um artefato interno do mesmo run leva o arquivo e SHA-256 até o job autorizado; esse job não reconstrói o container, verifica rótulos/revisão/versão e publica com preservação de digest. O recibo da release contém a referência `ghcr.io/...@sha256:...`, recomendada para implantação/reversão. Os aliases são movidos apenas após conferência da release e do HEAD do canal. A mesma imagem executa a API ou o worker, conforme o comando do Compose.

## Falhas e novas tentativas

Prefira **Re-run failed jobs** para retomar uma publicação parcial usando o OCI original (retenção: sete dias). Tags de outro commit, revisões desatualizadas ou digests conflitantes interrompem a publicação. Uma release finalizada pode ser conferida de novo: o recibo vincula SHA e digest, evitando sobrescrever a versão mesmo se uma reconstrução gerar bytes diferentes. A gravação do pacote, da release e do alias ocorre em serviços separados, sem atomicidade; depois de erro, confira a etapa e o recibo. Não apague tags para forçar uma correção: faça outra PR. A publicação no GitHub só pode ser comprovada por uma execução real depois da instalação dos arquivos.
