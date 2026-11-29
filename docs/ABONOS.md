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

Há um abono ativo por dia. Para corrigir, anule com justificativa e registre o novo valor. O histórico preserva os dois lançamentos e identifica quem os realizou. Competência fechada não admite registro ou anulação; não há reabertura automática. Saldo automático do banco usa a linha já apurada e os guardas de fechamento/reconciliação existentes. Retrato de conferência v4 contém metadados do abono somente quando há lançamento ativo na competência. O CSV de fechamento com abono tem uma coluna separada “Abonado (min)”; a justificativa permanece no histórico, não no CSV ou no retrato.

API autenticada sob `/api/v1/companies/{empresa}/people/{pessoa}`: `GET /allowances?month=YYYY-MM`, `POST /allowances`, `POST /allowances/{id}/void`. Os campos de criação são `day`, `kind` (`minutes` ou `day`), `minutes` (1–1440 apenas para `minutes`) e `reason`. A anulação recebe `reason`. Não se importam justificativas, anexos ou regras de folha nesta entrega.
