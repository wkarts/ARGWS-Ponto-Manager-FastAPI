# Ponto Manager Web · edição FastAPI de homologação

Aplicação web independente para conferência de jornadas e coleta de marcações. O navegador usa a API na mesma origem. A interface Vue/Vite mantém empresa ativa, menu lateral e área de trabalho; o backend FastAPI/Pydantic e o monitor passivo opcional são processos separados, com persistência SQL local. Não substitui automaticamente o desktop nem se apresenta como folha oficial.

## Instalar e usar no navegador

Para instalar **antes do merge ou sem GHCR**, baixe o [pacotes offline do Actions para homologação e ensaio de produção](docs/OFFLINE.md), carregue a imagem no mesmo daemon Docker usado pelo Dockge/Portainer e use o Compose fornecido no pacote, sem build nem pull.

Para usar uma imagem disponível em registro no Dockge ou Portainer (Docker Standalone/Compose v2), siga [Instalar e homologar](docs/INSTALAR.md) com o manifesto de imagem, volume persistente e segredo de primeiro acesso. Esse caminho **não exige compilar fontes nem cadastrar o primeiro usuário pela CLI**. Somente use uma imagem com digest efetivamente emitido pelo GitHub; a presença desta documentação não significa que uma imagem foi publicada.

1. Abra o endereço da instalação. Em uma base nova, complete **/setup**: token de primeiro acesso, nome do administrador e senha nova. Use HTTPS na rede; HTTP apenas em loopback. Nunca envie o token por URL nem use senha padrão.
2. Entre como administrador e abra **Configuração**. Cadastre a empresa, os usuários, os vínculos de consulta/operação e o REP. Para AFD manual basta nome e fuso do equipamento. Informe o UUID do REP no estabelecimento correto. O Gestor não agenda a leitura física.
3. Importe um AFD de teste em **Arquivos AFD** e revise **Marcações**. Configure os funcionários e regras de trabalho no cartão. O REP fica associado a um único estabelecimento. A coleta física ocorre apenas no Conector local; até homologar use dados sintéticos.
4. Quando o Conector relata um intervalo sem marcações, isso é **aviso**, não erro. A guia Coletas mostra “Nenhuma marcação encontrada no intervalo” e o checkpoint permanece inalterado. Confirme conectividade e período antes de mudar configurações.

### Desenvolvimento com o código-fonte (opcional)

Use Python 3.12 em ambiente virtual, `python -m pip install -r requirements.txt`; com Node 24, faça `npm --prefix frontend ci && npm --prefix frontend run build`. Para servir: `python -m uvicorn app.main:app --host 127.0.0.1 --port 48150`. Configure o segredo de implantação descrito no manual, depois abra o navegador. A CLI `python -m app.cli --help` continua disponível a administradores locais, mas não é pré-requisito do fluxo web. Já o Compose de desenvolvimento `compose.yaml` constrói a partir do código e **não é** o manifesto image-only usado em servidores.

O Conector instalado na rede do estabelecimento coleta o REP local e **inicia** a conexão HTTPS ao endereço público do Gestor. O navegador e o servidor web não discam, varrem ou escrevem na LAN do cliente. Não abra portas para dentro do estabelecimento. Em **Configuração**, gere um token específico para a matriz ou para cada filial e copie-o para o **Conector local**. O servidor guarda somente o hash; não existe URL ou chave global no ambiente e filiais não herdam tokens. O upload manual continua independente.

### Entrada pelo navegador

Depois do primeiro acesso, abra o endereço normal do sistema e entre com usuário e senha. A sessão pode ser encerrada em **Sair**. APIs antigas com credenciais Basic e APIs do Conector com Bearer não usam essa sessão. Consulte [Sessões no navegador](docs/SESSOES-WEB.md) para HTTPS, prazo e revogação.

## Contratos e segurança dos dados

- AFD manual ingressa como bytes, tamanho limitado a 8 MiB. O SHA-256 e o
  arquivo persistido correspondem aos bytes recebidos, inclusive BOM e
  terminadores. A entrega push preserva os bytes decodificados do payload que o Conector
  declara normalizado; não prova igualdade com bytes do hardware,
  assinatura ou validade fiscal/trabalhista do original.
- Entrega push: `POST /api/v1/ponto-manager/conector/afd`, via HTTPS, Bearer do estabelecimento, `delivery_id`, `rep_id`, `filename`, `content_b64` e SHA-256 dos bytes decodificados. Um ACK só ocorre após persistência; o mesmo pacote reenviado recebe `duplicate`. O intervalo de coleta, a fila de reenvio e a exclusividade de acesso ao REP pertencem ao Conector local; a API não dispara leitura física.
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
| Administração e permissões | Instalação, login e saída no navegador, sessões revogadas ao trocar senha; empresas, operadores, vínculos e equipamentos pela interface. API Basic e Conector Bearer permanecem compatíveis. Não integra SSO/MFA nem gestão central de sessões por administrador. |
| Coleta e importação | Upload, recuperação do original recebido, listagem, recepção HTTPS idempotente por estabelecimento, ingestão incremental, marcas e revisão auditável. |
| Tratamento | Considerar/desconsiderar NSR; inclusão/anulação individual ou em lote com justificativa. Grade mensal de seis campos por dia com navegação por teclado e prévia do lote. O registro original não é reescrito. |
| Conferência | Cadastro de colaborador por identificador de AFD e vínculo; vigências de jornada semanal fixa diurna (um ou dois pares por dia), feriados por contexto, férias e ausência justificada. Há regimes avançados de folga mensal e diarista e modalidades delimitadas de aviso. Turno com virada D/D+1 e plantões 12×36 diurnos/noturnos por data de referência são opt-in, com fuso e janela de atribuição explícitos; veja os limites em [Jornadas](docs/JORNADAS.md). |
| Apuração e relatórios | Cartão mensal por colaborador com pares, esperado/trabalhado/saldo, atrasos, extras e saída antecipada. Impressão da versão exibida e CSV do fechamento de conferência por colaborador/mês. O relatório de horas permite recorte por data inclusive na virada da competência. Há [prévia e fechamento atômico por seleção](docs/RELATORIOS.md#fechamento-por-seleção). |
| Banco de horas de conferência | Extrato por colaborador e recorte de uma competência; prévia, saldo anterior e acumulado, conciliação automática, ajuste, compensação parcial/total e estorno vinculados. Sem integração à folha nem fechamento operacional do banco. |
| Exportação de cadastros REP | TXT da empresa e dos colaboradores em cinco perfis verificados contra o gerador desktop: [guia](docs/EXPORTACAO-REP.md). Não equivale a AFDT/AEJ nem a homologação no equipamento. |
| Pendências de paridade | Adicionais noturnos, efeitos de convenção ou feriados em plantões 12×36, trocas dinâmicas não homologadas, contextos não cobertos, abonos complexos/cumulativos, regras contratuais do banco de horas, relatórios legais, homologação do dispositivo físico, diretório externo/SSO e MFA, administração centralizada de sessões, gestão administrativa completa, integrações genéricas e transposição do histórico além dos subconjuntos supervisionados. Não use jornada fixa para simular essas regras. |
| Implantação | Testes sintéticos; equipamento real, autorização de produção e desempenho de alto volume ainda não verificados. |

Use homologação separada, sem reconfigurar o coletor que opera um REP em produção.
Para [backup e restauração](docs/BACKUP-RESTAURACAO.md), use uma cópia SQLite consistente e recupere em volume separado. Para reverter a homologação, pare o serviço novo e desabilite o destino novo no Conector local. Só reative o responsável anterior pela coleta depois de conferir os checkpoints; retenha o SQLite e os AFDs para
auditoria. Não apagar o volume.

## Validação

Na raiz, compile o frontend, instale `requirements-test.txt` e execute
`python -m pytest -q`. Os testes injetam entregas HTTPS sintéticas conforme o contrato do Conector, sem comunicação com equipamento.

## Como conferir uma competência

Em **Cartão de ponto**, selecione a empresa, cadastre um colaborador (identificador precisa coincidir exatamente com o AFD), sua admissão e uma jornada com data inicial. A grade UI aplica os pares aos dias marcados; a API aceita pares diferentes por dia da semana. Dias anteriores ao vínculo não geram falta. Dia sem escala vigente é pendência, e não carga estimada. Não há normalização automática entre CPF e PIS.

1. Lance feriados da empresa e períodos individuais de férias/ausência justificada quando aplicáveis. Dias de férias preservam as batidas originais, mas não somam trabalho na conferência. Na ausência justificada, o trabalho realizado permanece e o saldo negativo é neutralizado.
2. Confira todas as batidas dos equipamentos da mesma empresa. Caso haja quantidade ímpar, horários coincidentes ou fusos diferentes no mesmo dia, a grade solicita análise em vez de inventar um horário.
3. No fechamento, o servidor recalcula em transação e exige o mesmo SHA-256 da prévia. Dados alterados exigem nova conferência. O fechamento é um retrato imutável para conferência; não autentica assinatura, não paga horas e não substitui o fechamento do banco de horas. Marcações tardias não o sobrescrevem: a prévia atual passa a indicar a divergência.
4. **Ver versão fechada** restaura o retrato; **Baixar CSV fechado** exporta seus totais diários. A impressão indica se foi usada a versão atual ou fechada.

O mesmo conteúdo de AFD pode ter duas origens registradas: upload do original e texto entregue pelo Conector. Ambos os recibos aparecem mesmo se os bytes coincidirem.

### Banco de horas de conferência

Em **Cartão de ponto → Banco de horas**, escolha o colaborador, a competência e o recorte. Leia a [regra de conciliação e os limites](docs/BANCO-HORAS.md). Os modos não portados permanecem na [matriz de migração](docs/MATRIZ-PARIDADE.md); não há migração ou remoção do sistema legado.

### Smoke visual reproduzível

Com o frontend compilado, dependências Python instaladas e Playwright Node/Chromium disponíveis, execute `sh scripts/qa/browser-smoke.sh`. `PLAYWRIGHT_MODULE` pode apontar para a instalação do Playwright; `PONTO_SMOKE_OUT` pode apontar para um diretório já existente para salvar PNGs desktop/mobile. O script cria e descarta um banco fictício, não tenta acessar o REP e não se conecta à produção.

### Ciclo de entrega

Consulte [o fluxo de CI e publicação](docs/RELEASE.md). PR de funcionalidade para `develop` valida código; promoção de `develop` para `main` ocorre em PR separada. A versão em GitHub não significa que um servidor ou relógio tenha sido atualizado.

A homologação move somente o alias GHCR `:develop`; não toca `:latest`. O alias estável é reservado ao fluxo de promoção aprovado para `main`.

A [matriz de paridade](docs/MATRIZ-PARIDADE.md) separa funcionalidades portadas e pendentes. Recursos ainda pendentes **não foram cancelados**.

Cadastros organizacionais, vigência dos vínculos e prioridade de feriados: [Organização](docs/ORGANIZACAO.md).

Tratamento individual/em lote e relatórios: [Marcações manuais](docs/TRATAMENTO-MARCACOES.md) · [Central de relatórios](docs/RELATORIOS.md).


O [painel de operação](docs/PAINEL-OPERACAO.md) mostra marcações, recebimentos e fila por empresa. A [justificativa de um único dia](docs/ABONOS.md) distingue minutos efetivamente trabalhados daqueles abonados. Em cópias **offline**, há [prévia de cadastro com mapeamento explícito](docs/MIGRACAO-CADASTRO.md) e uma [conciliação de histórico por competência](docs/MIGRACAO-HISTORICO.md). Com recibo separado, a segunda pode gravar somente batidas manuais inequívocas; não recria AFD, decisões, saldos ou fechamentos de origem. O [calendário offline](docs/MIGRACAO-CALENDARIO.md) concilia e pode transferir feriados simples de uma empresa e férias concluídas, sem transpor políticas especiais.


[Matriz e filiais](docs/ESTABELECIMENTOS.md): o token de recepção é independente por unidade. Um operador autorizado pode **solicitar** uma coleta; a solicitação fica na fila e só chega ao Conector quando ele mesmo faz a consulta HTTPS de saída. Nenhum serviço da nuvem abre conexão na LAN. Veja o contrato dos comandos em [ponte de coleta](docs/COMANDOS-CONECTOR.md). O [Bridge v2 de operações REP](docs/PONTE-OPERACOES-REP.md) estende a ponte em catálogo explícito, com autorização local, sem encaminhar rotas arbitrárias.

A [migração de jornada](docs/MIGRACAO-JORNADA.md) exige provar os vínculos atuais e definir a vigência futura de uma semana fixa diurna, sem retroagir. A [migração de fechamentos legados](docs/MIGRACAO-FECHAMENTOS.md) preserva o JSON e a trilha disponível em arquivo histórico separado; não cria um fechamento nativo nem importa arquivos HTML de caminhos do desktop.
