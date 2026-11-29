# Ponto Manager Web: primeiro incremento FastAPI

Aplicação web independente para conferência de jornadas e coleta de marcações. O navegador usa a API na mesma origem. A interface Vue/Vite mantém empresa ativa, menu lateral e área de trabalho; o backend FastAPI/Pydantic e o trabalhador de coleta são processos separados, com persistência SQL local. Não substitui automaticamente o desktop nem se apresenta como folha oficial.

## Operação

1. Na raiz deste projeto, use Python 3.12 e `python -m pip install -r requirements.txt`
   em um ambiente virtual. Com Node 24, execute também
   `npm --prefix frontend ci && npm --prefix frontend run build` antes de servir
   a interface.
2. Crie um usuário sem credenciais de fábrica: `python -m app.cli account gestor --admin`.
   Para contas de operação, omita `--admin` e use `python -m app.cli grant LOGIN ID operator`
   ou `viewer`. As senhas são solicitadas pelo terminal, têm hash scrypt e não
   aparecem como argumentos.
3. Crie uma empresa com `python -m app.cli company "Empresa de teste"`. Use o ID
   impresso em `python -m app.cli device ID "REP AFD manual"`.
4. Rode `python -m uvicorn app.main:app --host 127.0.0.1 --port 48150` e abra
   o endereço local. Se acessar remotamente, não publique a porta: use TLS,
   limite tentativas de autenticação no proxy, restrinja clientes e proteja o
   volume de dados. A interface usa autenticação HTTP Basic; não equivale às
   sessões, primeiro acesso e política de autenticação completa do legado.
5. Para homologação da coleta, vincule um UUID autorizado no cadastro do
   dispositivo e configure a URL e a chave HTTP do Conector exclusivamente no
   servidor. Processamento automático só ocorre ao iniciar `python -m app.worker`;
   agendamento nasce desligado (`--interval 0`). A opção `--interval 300` o liga
   por REP. Não ligue simultaneamente o coletor legado e este para o mesmo REP.
6. Docker: `docker compose up -d web`; para a CLI, anteponha
   `docker compose exec web`. O segundo processo só é ativado com
   `docker compose --profile worker up -d` ou `docker compose up -d worker`.
   Preserve e faça backup consistente do volume SQLite. Não use sistema de
   arquivos de rede para compartilhá-lo entre hosts.

O Conector Rust continua falando TCP com o REP; o navegador conversa só com o
FastAPI na mesma origem. O servidor fala com o Conector por HTTPS; autorizar
HTTP privado explícito é opção de laboratório/rede privada, não um fallback.
Não há operação de escrita no relógio, descoberta, proxy de frames ou biometria.
Não coloque chaves do REP, do Conector ou AFDs reais no repositório.

## Contratos e segurança dos dados

- AFD manual ingressa como bytes, tamanho limitado a 8 MiB. O SHA-256 e o
  arquivo persistido correspondem aos bytes recebidos, inclusive BOM e
  terminadores. A coleta remota preserva o texto UTF-8 entregue em
  `Ok.content` pelo Conector; não prova igualdade com bytes do hardware,
  assinatura ou validade fiscal/trabalhista do original.
- O worker usa `POST /api/devices/{id}/afd/download` com `X-API-Key`. Sem
  checkpoint envia `{"full":true}`; com checkpoint envia `nsr_start=último+1`.
  Jobs têm lease persistente por REP e tentativas limitadas. Lacuna ou
  conflito aborta a transação; vazio não move o checkpoint. Importação
  manual nunca muda o checkpoint do automático.
- Namespace da deduplicação é o REP mapeado; hash do arquivo evita repetir
  sua persistência, e NSR + hash da linha detecta conflitos. Não reúse o
  mapeamento de um REP para outro. Configure novo dispositivo se o
  equipamento for substituído/reiniciar numeração até haver política
  compatível para o caso. A revisão registra uma decisão com justificativa
  sem alterar as marcações originais.
- O parser cobre o recorte 1510 tipo 3 e 671 tipos 3/7 visto no Manager;
  exige dados numéricos e timestamp válido. Não é um certificador de
  leiaute/assinatura. Homologue com fixtures sanitizadas por modelo e o
  REP correspondente antes de liberar coleta real.
- A API de escrita não é CORS pública. Permissões por empresa, proteção
  contra requisição de outro site e cache desabilitado para respostas.
  AFDs podem conter identificadores funcionais e PII: restrinja acesso e
  permita backup somente ao administrador autorizado.

## Coberto e pendente

| Área | Neste incremento |
| --- | --- |
| Administração e permissões | Bootstrap por CLI, empresas, dispositivo e associação empresa/usuário; sem paridade de SSO, UI de administração ou gestão de sessões. |
| Coleta e importação | Upload, recuperação do original recebido, listagem, worker com agendamento e fila, ingestão incremental, marcas e revisão auditável. |
| Tratamento | Considerar/desconsiderar NSR com justificativa. O registro original não é reescrito. |
| Conferência | Cadastro de colaborador por identificador de AFD e vínculo; vigências de jornada semanal fixa diurna (um ou dois pares por dia), feriados por empresa, férias e ausência justificada. |
| Apuração e relatórios | Cartão mensal por colaborador com pares, esperado/trabalhado/saldo, atrasos, extras e saída antecipada. Impressão da versão exibida e CSV do fechamento de conferência por colaborador/mês. |
| Ainda fora do escopo | Escalas noturnas, dinâmicas e alternadas; troca de folgas, aviso prévio, contextos de jornada avançados, feriados de outros escopos, abono parcial, banco de horas, relatórios legais e exportação REP, sessão/SSO, gestão administrativa completa, integrações genéricas e migração das bases antigas. Não use jornada fixa para simular essas regras. |
| Implantação | Testes sintéticos; equipamento real, autorização de produção e desempenho de alto volume ainda não verificados. |

Não reaponte o serviço de produção nem migre a base existente para este recorte.
O rollback do piloto é parar web/worker novos e reativar o responsável anterior
pela coleta após verificar os checkpoints; retenha o SQLite e os AFDs para
auditoria. Não apagar o volume.

## Validação

Na raiz, compile o frontend, instale `requirements-test.txt` e execute
`python -m pytest -q`. O teste do Conector simula a API HTTP com a estrutura
de resposta verificada no código Rust, sem comunicação com equipamento.

## Como conferir uma competência

Em **Cartão de ponto**, selecione a empresa, cadastre um colaborador (identificador precisa coincidir exatamente com o AFD), sua admissão e uma jornada com data inicial. A grade UI aplica os pares aos dias marcados; a API aceita pares diferentes por dia da semana. Dias anteriores ao vínculo não geram falta. Dia sem escala vigente é pendência, e não carga estimada. Não há normalização automática entre CPF e PIS.

1. Lance feriados da empresa e períodos individuais de férias/ausência justificada quando aplicáveis. Dias de férias preservam as batidas originais, mas não somam trabalho na conferência. Na ausência justificada, o trabalho realizado permanece e o saldo negativo é neutralizado.
2. Confira todas as batidas dos equipamentos da mesma empresa. Caso haja quantidade ímpar, horários coincidentes ou fusos diferentes no mesmo dia, a grade solicita análise em vez de inventar um horário.
3. No fechamento, o servidor recalcula em transação e exige o mesmo SHA-256 da prévia. Dados alterados exigem nova conferência. O fechamento é um retrato imutável para conferência; não autentica assinatura, não paga horas e não substitui o fechamento do banco de horas. Marcações tardias não o sobrescrevem: a prévia atual passa a indicar a divergência.
4. **Ver versão fechada** restaura o retrato; **Baixar CSV fechado** exporta seus totais diários. A impressão indica se foi usada a versão atual ou fechada.

O mesmo conteúdo de AFD pode ter duas origens registradas: upload do original e texto entregue pelo Conector. Ambos os recibos aparecem mesmo se os bytes coincidirem.

### Smoke visual reproduzível

Com o frontend compilado, dependências Python instaladas e Playwright Node/Chromium disponíveis, execute `sh scripts/qa/browser-smoke.sh`. `PLAYWRIGHT_MODULE` pode apontar para a instalação do Playwright; `PONTO_SMOKE_OUT` pode apontar para um diretório já existente para salvar PNGs desktop/mobile. O script cria e descarta um banco fictício, não tenta acessar o REP e não se conecta à produção.

### Ciclo de entrega

Consulte [o fluxo de CI e publicação](docs/RELEASE.md). PR de funcionalidade para `develop` valida código; promoção de `develop` para `main` ocorre em PR separada. A versão em GitHub não significa que um servidor ou relógio tenha sido atualizado.

A homologação move somente o alias GHCR `:develop`; não toca `:latest`. O alias estável é reservado ao fluxo de promoção aprovado para `main`.
