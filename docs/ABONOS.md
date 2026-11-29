# Abonos no cartão de ponto

Abra **Cartão de ponto → Ausência / férias → Abonos por dia**. Selecione colaborador e competência, informe a data de referência e registre com justificativa. Para turno com virada, use a data de início, como no cartão e no banco. O abono é de **um dia**; para férias ou ausência justificada por período, use o formulário próprio.

| Ocorrência | Efeito no piloto |
| --- | --- |
| Parcial em minutos | Aplica o menor valor entre os minutos autorizados e o déficit. Mantém atraso/saída antecipada se restar déficit. |
| Integral | Zera o déficit e as indicações de atraso/saída antecipada. Eventual saldo positivo anterior continua, sem crédito adicional. |
| Folga, feriado ou saldo já positivo | Sem déficit, não há minutos de abono a aplicar. |
| Férias, ausência por período ou aviso | A ocorrência anterior prevalece; não há dupla compensação. |
| Batidas ímpares, janela não finalizada ou outra pendência | O abono permanece registrado, mas não se aplica até a necessidade de revisão ser resolvida. |

A conta do saldo reproduz as ramificações de abono da apuração desktop consultada. No desktop, o campo de trabalhado é aumentado com o abono; no piloto, o cartão mantém as **horas trabalhadas reais**, mostra o abono separadamente e expõe o equivalente da soma em `allowance.accounted_worked`. Um abono integral não silencia batidas incompletas. Não são criadas marcações artificiais nem horas extras. Desta forma o lançamento não altera AFD/REP, histórico de batidas ou checkpoint.

Há um abono ativo por dia. Para corrigir, anule com justificativa e registre o novo valor. O histórico preserva os dois lançamentos e identifica quem os realizou. Competência fechada não admite registro ou anulação; não há reabertura automática. Saldo automático do banco usa a linha já apurada e os guardas de fechamento/reconciliação existentes. O retrato com abono (v4, ou v5 quando contém escala 12×36) inclui metadados de cálculo somente para lançamentos ativos. O CSV de fechamento com abono tem uma coluna separada “Abonado (min)”; justificativa e comprovante não saem no CSV ou no cartão.

**Comprovante opcional:** vincule um único PDF, PNG ou JPEG de até **2 MiB** no registro. A gravação do abono e do arquivo é atômica. Operador da empresa ou administrador pode baixar o arquivo; leitor e perfil restrito a estabelecimento não recebem metadados nem acesso. O arquivo continua no histórico, mesmo após anulação ou fechamento. O download verifica SHA-256, registra usuário e data e nunca abre embutido na página. Aceitar extensão e assinatura básica não significa executar antivírus, validar assinatura digital ou comprovar conteúdo. Anexe somente evidência necessária à operação, e proteja as cópias do banco (que contêm os bytes privados); não copie atestados ou arquivos reais para bancada, chat ou Git.

API autenticada sob `/api/v1/companies/{empresa}/people/{pessoa}`: `GET /allowances?month=YYYY-MM`, `POST /allowances`, `POST /allowances/{id}/void`, `GET /allowances/{id}/evidence`. Os campos de criação são `day`, `kind` (`minutes` ou `day`), `minutes` (1–1440 apenas para `minutes`), `reason` e opcionalmente `evidence: {filename, content_b64}`. O download não é público, responde como anexo binário; a anulação recebe `reason`. Anexos e justificativas do aplicativo antigo não são importados automaticamente.
