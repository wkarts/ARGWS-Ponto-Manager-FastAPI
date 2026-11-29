# API / Integrações → Bridge do Ponto Manager

Uma credencial HTTPS por empresa, gerada no painel administrativo. Ela dá acesso aos REPs previamente vinculados no cadastro dessa empresa, na matriz ou nas filiais; não é necessário configurar o Bridge por relógio. O Conector inicia todas as conexões. Nenhuma descoberta de rede, URL da LAN, execução genérica ou integração ADP é exposta.

A credencial é exibida uma vez. Apenas o hash é guardado; emitir, rotacionar e revogar deixam auditoria sem o segredo. Chaves antigas de estabelecimento continuam independentes. Migre sem dois Conectores ativos no mesmo REP. Se precisar desfazer, pare o v3 e revogue a credencial da empresa antes de voltar às chaves dos estabelecimentos.

## Wire HTTPS v3

Prefixo: `/api/v3/ponto-manager/conector`. Bearer `pmc_` + 43 caracteres base64url. Não envie empresa ou filial nos POSTs; a empresa vem do token, a filial do cadastro. POSTs mantêm `rep_id` apenas no corpo, sem query.

- `GET /reps?cursor=<UUID>`: cursor opcional, devolve `{company_id:<UUID público estável>,reps:[{id:<UUID>,name,establishment_id:<string opaca>,establishment_name}],next_cursor:<UUID ou null>}`, máximo 100; somente REPs vinculados, sem dados de rede. A rotação/revogação não modifica o UUID da empresa.
- `GET /state?rep_id=<UUID>`, `POST /afd`, `POST /status`: mesmo contrato de [v1](CONTRATO-RECEPTOR-AFD.md). Uma empresa não pode reutilizar o `delivery_id` em duas unidades via v3; repetições exatas são idempotentes. O ACK só sai após gravar.
- `POST /commands/claim`, `POST /commands/{id}/complete`: [coleta AFD](COMANDOS-CONECTOR.md) sem mudança de corpo.
- `POST /rep/capabilities`, `POST /rep/commands/claim`, `POST /rep/commands/{id}/complete`: [operações tipadas v2](PONTE-OPERACOES-REP.md), sem mudanças de corpo.

Token inválido/revogado: 401; HTTP sem TLS ou REP fora de escopo: 403; corpo fora do contrato: 422. Chaves `pmr_` não autenticam em v3; chaves `pmc_` não autenticam em v1/v2. Filas/concessões, checkpoints, histórico e permissões humanas são os mesmos. AFD manual é independente. Tabelas novas são aditivas; dados existentes não são migrados para chave central.
