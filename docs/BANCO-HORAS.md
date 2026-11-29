# Banco de horas de conferência

Este extrato não é folha, quitação legal, uma política de banco de horas ou um novo fechamento operacional. Aplica-se somente ao recorte diurno fixo já suportado no cartão. O processo não chama o Conector, não fala com o REP e não muda AFD, NSR ou marcações. Não há cálculo de limites contratuais, vencimento, adicionais, saldo transportado, folha ou migração de dados do desktop. Veja a [matriz](MATRIZ-PARIDADE.md).

## Operação

1. Em **Cartão de ponto → Banco de horas**, selecione empresa, colaborador e competência. Selecione datas dentro do mesmo mês e use **Conferir recorte**. As datas são inclusivas.
2. Abra **Ver prévia automática do recorte**. Positivo é crédito, negativo é débito; zero é neutro. Um dia programado e sem batidas é débito na regra de conferência atual, portanto confirme carga, marcações, ausências e feriados antes de lançar. Folga pura, sem marcações ou ocorrências, não gera linha. Feriado, ausência, férias ou jornada cumprida podem gerar linha neutra. A mesma regra da apuração produz o saldo, não uma regra trabalhista adicional.
3. Ajuste as pendências da apuração antes de conciliar. A data de hoje e dias futuros ficam bloqueados: conta-se o dia civil mais cedo dentre os fusos dos REPs cadastrados para a empresa. Se não há REP cadastrado, usa-se `America/Bahia`. Isso não garante que um AFD tardio já tenha chegado.
4. O operador justifica e confirma **Lançar prévia** ou **Reconciliar automáticos**. A substituição, quando necessária, atinge só linhas automáticas divergentes do colaborador dentro das datas consultadas. Repetição sem alteração não duplica linhas nem auditoria. Um ajuste manual nunca é apagado ou absorvido pelo automático.
5. Para **Registrar ajuste manual**, escolha uma data concluída dentro do vínculo e informe minutos inteiros com sinal e motivo. Um erro de rede não comprova falha de gravação: use a tentativa repetida apresentada na mesma tela, ou confira o extrato antes de criar outro lançamento. Se o ajuste registrado estiver errado, lance compensação explícita com justificativa, sem editar o anterior.
6. O saldo apresentado soma automáticos e manuais do **recorte**, não o saldo histórico da pessoa. Ausência de cartão fechado não significa banco conciliado, e vice-versa. Se a prévia mensal divergir de um fechamento existente, automáticos desse mês ficam bloqueados e o retrato original intacto. Um ajuste manual continua separado e não sana a divergência do cartão.

## Contrato HTTP e trilha

A base dos endpoints é `/api/v1/companies/{company_id}/people/{employee_id}/time-bank`. Leitores da empresa podem consultar; operador daquela empresa ou administrador podem lançar.

- `GET ?month=YYYY-MM[&start=AAAA-MM-DD&end=AAAA-MM-DD]`: saldo persistido, origem de cada lançamento, estado da conciliação (`empty`, `current`, `outdated`, `blocked`), versão de referência e status separado do cartão fechado. Sem datas, a consulta vai até o último dia concluído do mês.
- `POST /reconcile`: mês, datas, motivo, `expected_hash` retornado pelo GET e `replace` explícito para modificar automáticos divergentes. A leitura da prévia e a escrita são revalidadas no banco em transação. Se o estado mudou entre consulta e lançamento, devolve 409; retentativa sem mudança retorna `changed:0`.
- `POST /adjustments`: `day`, `minutes`, `reason` e `request_id` (UUID). Guarde o identificador com a solicitação até receber a confirmação. Repetir mesmo UUID, autor e dados no mesmo colaborador devolve a linha gravada; reutilizá-lo com dados diferentes devolve 409.
- A trilha local grava autor, justificativa, horário, empresa, colaborador e recorte. Nas substituições grava valores/digests anteriores e novos. Preserve o backup SQLite. Não há tela de exportação da trilha nesta etapa, e a trilha não é assinatura digital ou depósito imutável externo.
