# API / Integrações → Bridge do Ponto Manager

Uma credencial HTTPS por empresa, gerada no painel administrativo. Ela dá acesso aos REPs previamente vinculados no cadastro dessa empresa, na matriz ou nas filiais; não é necessário configurar o Bridge por relógio. O Conector inicia todas as conexões. Nenhuma descoberta de rede, URL da LAN, execução genérica ou integração ADP é exposta.

A credencial é exibida uma vez. Apenas o hash é guardado; emitir, rotacionar e revogar deixam auditoria sem o segredo. Chaves antigas de estabelecimento continuam independentes. Migre sem dois Conectores ativos no mesmo REP. Se precisar desfazer, pare o v3 e revogue a credencial da empresa antes de voltar às chaves dos estabelecimentos.

## Wire HTTPS v3

Prefixo: `/api/v3/ponto-manager/conector`. Bearer `pmc_` + 43 caracteres base64url. Não envie empresa ou filial nos POSTs; a empresa vem do token, a filial do cadastro. POSTs mantêm `rep_id` apenas no corpo, sem query.

- `GET /reps?cursor=<UUID>`: cursor opcional, devolve `{company_id:<UUID público estável>,reps:[{id:<UUID>,name,connector_device_id?:<UUID local>,establishment_id:<string opaca>,establishment_name}],next_cursor:<UUID ou null>}`, máximo 100; somente REPs vinculados, sem dados de rede. A rotação/revogação não modifica o UUID da empresa.
- `GET /state?rep_id=<UUID>`, `POST /afd`, `POST /status`: mesmo contrato de [v1](CONTRATO-RECEPTOR-AFD.md). Uma empresa não pode reutilizar o `delivery_id` em duas unidades via v3; repetições exatas são idempotentes. O ACK só sai após gravar.
- `POST /commands/claim`, `POST /commands/{id}/complete`: [coleta AFD](COMANDOS-CONECTOR.md) sem mudança de corpo.
- `POST /rep/capabilities`, `POST /rep/commands/claim`, `POST /rep/commands/{id}/complete`: [operações tipadas v2](PONTE-OPERACOES-REP.md), sem mudanças de corpo.

Token inválido/revogado: 401; HTTP sem TLS ou REP fora de escopo: 403; corpo fora do contrato: 422. Chaves `pmr_` não autenticam em v3; chaves `pmc_` não autenticam em v1/v2. Filas/concessões, checkpoints, histórico e permissões humanas são os mesmos. AFD manual é independente. Tabelas novas são aditivas; dados existentes não são migrados para chave central.

## Sem seleção de relógios na Bridge

O cadastro de **Configuração → Equipamentos** e sua API administrativa
`POST /api/v1/admin/devices` são o inventário autorizado. A instalação
autenticada informa empresa, estabelecimento, nome e, quando disponível, o
`connector_device_id` obtido do inventário real do Conector. O formulário
continua com **um** campo opcional de UUID. Um integrador autorizado também
pode enviá-lo na criação pela API, sem digitação. A CLI aceita
`--connector-device-id`. O token da Bridge é somente de transporte, não pode
criar equipamentos nem conceder acesso.

O catálogo v3 publica esse identificador no próximo GET, sem nova credencial ou
pareamento, inclusive para um novo REP de filial. O Conector só adota registros
com correspondência exata e não ambígua no seu inventário local; um REP de
outra instalação sem correspondência local não exige intervenção. Nunca
interpretar nome, IP, ordem, `establishment_id` ou `id` da resposta como
identidade física. `id` é o identificador remoto utilizado em `rep_id` para
status, AFD e comandos. Se o cadastro fornece apenas `connector_device_id`, o
receptor registra o mesmo valor como identidade de transporte **por contrato de
criação**. Se o integrador já dispõe de um identificador remoto próprio,
informe também `connector_uuid`; as identidades podem ser diferentes.

Cadastros históricos ou integradores antigos que apenas informam
`connector_uuid` continuam com o contrato anterior, sem inferência nem
backfill: o campo local fica ausente do catálogo e um vínculo já confirmado
continua válido. Um relógio cadastrado só na LAN, nunca autorizado no inventário
da empresa, **não** é incorporado por descoberta de rede. A integração sem
intervenção exige que a fonte autorizada forneça seu UUID real no cadastro
normal; o token não amplia esse escopo.

Se a fonte autorizada já conhece o equipamento existente e seu UUID local,
pode reconciliá-lo uma única vez via
`PUT /api/v1/admin/devices/{device_id}/connector-identity` (JSON:
`company_id`, `establishment_id`, `connector_device_id`). Só a administração
de inventário acessa a operação, não a Bridge. Repetir a mesma associação é
idempotente; trocar um vínculo confirmado ou duplicar um UUID resulta em 409.
O UUID de recepção e os recibos existentes não são substituídos.
