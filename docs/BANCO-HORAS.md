# Banco de horas de conferência

Este extrato não é folha, quitação legal, uma política de banco de horas ou um novo fechamento operacional. Usa somente as regras de apuração implementadas no cartão. Não chama o Conector, não fala com o REP e não muda AFD, NSR ou marcações. Não há regra contratual de limites, vencimentos, adicionais, pagamento, desconto, migração ou automação com sistema de folha. Consulte a [matriz](MATRIZ-PARIDADE.md).

## Operação

1. Em **Cartão de ponto → Banco de horas**, selecione empresa, colaborador e competência. Informe o recorte com duas datas inclusivas do mesmo mês e use **Conferir recorte**. O **saldo anterior** soma apenas registros efetivos com data anterior ao início do recorte no mesmo vínculo; o **saldo acumulado** soma o anterior e os movimentos do recorte. Não importa saldo do desktop nem calcula dias nunca conciliados.
2. Abra **Ver prévia automática do recorte**. Positivo é crédito, negativo é débito, zero é neutro. Dia programado sem batidas gera débito na regra atual, portanto confira jornada, marcações e ocorrências antes de lançar. Folga pura sem marcações ou ocorrências não gera linha; feriados, ausências, férias ou jornada cumprida podem gerar saldo neutro.
3. Ajuste pendências antes de conciliar e informe a justificativa. A data de hoje e dias futuros ficam bloqueados. Para o corte, vale a menor data civil dentre os fusos dos REPs cadastrados na empresa; se não houver equipamento, usa-se `America/Bahia`. A data concluída não garante que um AFD tardio já tenha chegado.
4. **Lançar prévia** ou **Reconciliar automáticos** modifica apenas os automáticos divergentes do recorte. Uma linha anterior fica no arquivo de substituições com dados originais, quem a substituiu, motivo e ligação à nova linha, se houver. Só a versão vigente contribui para o saldo. Retentativa sem mudança não duplica linhas. Os ajustes, compensações e cartões fechados não são apagados.
5. Um **ajuste manual** precisa de data concluída dentro do vínculo, minutos com sinal e motivo. Se o ajuste estiver errado, inclua um ajuste no sentido oposto, sem apagar o anterior. Após falha de rede, use a tentativa repetida apresentada na mesma tela ou verifique o extrato antes de criar outra.
6. Para **compensar**, consulte o saldo persistido até a data efetiva. Quem tem crédito pode consumir parte ou o total; para débito, pode compensar parte ou o total. O sistema grava uma linha de sinal oposto, com justificativa, autor, saldo antes/depois e referência à prévia. Não muda o cartão, registra quitação trabalhista, dispara pagamento ou faz desconto. O limite técnico de uma solicitação é 100.000 minutos, sem ultrapassar o saldo observado.
7. Para **estornar**, abra a operação original, confira e confirme. O estorno usa a mesma data efetiva, grava a linha contrária e mantém vínculo com o original. Ele é integral e só pode ocorrer uma vez por operação. Se uma reapuração ou ajuste retroativo retirar o lastro de uma compensação vigente, o extrato alerta, e novas compensações ficam bloqueadas até correção ou estorno. Não é permitido incluir compensação nova antes de outra compensação vigente posterior. É possível estornar mesmo quando o cartão diverge do fechamento.
8. Um cartão fechado não congela o saldo do banco. Se a prévia da competência divergir do fechamento, a conciliação automática e uma nova compensação naquela competência ficam bloqueadas. O retrato original permanece imutável. Ajustes manuais ou estornos no banco não eliminam a divergência do cartão.

## Contrato HTTP e trilha

Base: `/api/v1/companies/{company_id}/people/{employee_id}/time-bank`. Leitor pode consultar; operador da empresa e administrador podem lançar.

- `GET ?month=YYYY-MM[&start=AAAA-MM-DD&end=AAAA-MM-DD]`: extrato vigente, saldo anterior/movimentos/acumulado, alerta de compensações sem lastro, status de prévia (`empty`, `current`, `outdated`, `blocked`) e estado do cartão fechado. Sem datas explícitas, o recorte vai até o último dia concluído da competência.
- `POST /reconcile`: mês, datas, motivo, `expected_hash` da consulta e `replace` explícito para alterar automáticos divergentes. Revalida em transação; leitura desatualizada recebe 409, repetição sem mudança retorna `changed:0`.
- `POST /adjustments`: `day`, `minutes`, `reason`, `request_id` (UUID). Mesmo UUID, autor e dados devolvem o registro existente.
- `GET /compensations?day=AAAA-MM-DD`: saldo disponível, direção, limite, `expected_hash` e bloqueios na data.
- `POST /compensations`: `day`, `operation` (`consume_credit` ou `cover_debit`), `amount` (magnitude positiva), `expected_hash`, `reason`, `request_id`. `POST /compensations/{id}/reverse` recebe `day`, `expected_hash`, `reason`, `request_id`. Retentativa usa o mesmo UUID, autor e conteúdo; um identificador repetido para conteúdo diferente recebe 409. Concorrência é serializada e confirmações de saldo antigas não podem gerar novos lançamentos.
- `GET /history?month=YYYY-MM`: linhas automáticas substituídas e referência à auditoria. A preservação da linha completa vale para substituições feitas a partir desta versão; as anteriores continuam conforme os dados parciais que já existiam na auditoria. Não reconstitui original inacessível.

A trilha é local ao SQLite, não uma assinatura digital ou depósito de auditoria externo. Faça backup e homologue com cópia e amostras conhecidas antes de tratar saldo histórico do sistema legado.

## Conciliação por seleção

Em **Cartão de ponto → Banco por seleção**, escolha até 10 vínculos da mesma
empresa e duas datas da competência. A prévia compara somente automáticos
atuais e propostos no recorte; o extrato individual mantém ajustes,
compensações e valores acumulados de forma separada.

O lote é atômico. Mudança após a revisão, dia em andamento, pendência,
divergência do fechamento ou compensação que já esteja sem lastro ou perderia
lastro (mesmo em data posterior ao recorte) impede gravar todos os vínculos.
Substituir automáticos divergentes exige marcar a confirmação expressa e
justificar. As linhas anteriores e sua autoria ficam no histórico individual.
O recibo UUID autoriza somente a repetição exata da solicitação pelo mesmo
operador; não cria novos lançamentos se a resposta se perder.

Contrato: `POST /api/v1/companies/{id}/time-bank-batches/preview` com
`month,start,end,employees`; confirme em `POST .../time-bank-batches` com
`expected_hash,reason,replace,request_id`. Leitor geral da empresa pode
conferir; operador da empresa/admin registra. Não apaga nem reprocessa
lançamento em outra empresa ou fora da seleção, mesmo quando os dias coincidam
com os do módulo desktop. Nenhuma cobrança, cálculo de folha ou acionamento
do relógio.
