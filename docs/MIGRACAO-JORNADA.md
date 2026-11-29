# Copiar uma jornada semanal do desktop para uma competência futura

O desktop vincula o colaborador à jornada atual por `funcionarios.jornada_id` e lê os dias em `jornada_dias.jornada_id`. Ao editar o modelo, atualiza `jornadas_trabalho` e apaga/recria os dias. **Esses dados não provam qual jornada valia em um mês anterior.** Datas de cadastro/alteração e admissão não servem como vigência histórica. Esta operação não importa histórico nem reconcilia um mês já apurado.

O utilitário trabalha **somente em cópias SQLite isoladas e offline**, sem enviar dados pela web. Confirme no desktop a empresa, a pessoa e o modelo vigente e, na cópia Web, a empresa, a pessoa e o identificador AFD. Ele copia **um vínculo e uma grade de cada vez**, sem criar pessoas ou substituir uma jornada Web. O vínculo precisa estar ativo, apontar para o ID escolhido e pertencer à mesma empresa que o modelo no arquivo de origem. Na cópia Web, nome e admissão precisam coincidir e o identificador AFD tem de ser confirmado no mapa. Modelo sem empresa definida não é automaticamente atribuído a ninguém.

## Prévia e gravação

1. Prepare um backup consistente do desktop e uma cópia **separada**, atualizada e fechada, do SQLite Web. Não use o volume em operação. Trabalhe sem WAL/journal pendente e mantenha a cópia original para retorno.
2. Monte um arquivo JSON local como este, substituindo IDs, ator e data pelos dados confirmados. A data é o primeiro dia de uma **competência inteiramente futura**. A admissão nunca substitui esse campo.

```json
{
  "version": 1,
  "source_company_id": 7,
  "source_employee_id": 13,
  "source_schedule_id": 5,
  "target_company_id": 2,
  "target_employee_id": 8,
  "target_afd_identifier": "012345678901",
  "actor": "admin-auditoria",
  "effective": "2027-01-01",
  "confirm_snapshot_not_history": true
}
```

3. Veja dias, horários, cargas, tolerâncias e a data efetiva na prévia. Só depois use o recibo retornado para gravar naquela cópia:

```bash
python -m app.migration_schedule preview --backup desktop.sqlite --destination copia-web.sqlite --map jornada.json
python -m app.migration_schedule apply --backup desktop.sqlite --destination copia-web.sqlite --map jornada.json --receipt 'RECIBO_DA_PREVIA'
```

Se a origem, o mapeamento ou o contexto de destino mudar, gere outra prévia. O recibo não é credencial: o acesso aos próprios arquivos já é necessário. A gravação é transacional e registra o ator, o SHA-256 da origem e IDs da cópia no log de configuração. A prévia não grava. Nova tentativa após uma gravação não cria duplicata: o utilitário encontra a agenda existente e bloqueia. Compare o cartão na cópia antes de planejar qualquer uso operacional.

## O que a cópia cobre

- Grade fixa diurna de segunda a domingo, um ou dois pares em ordem, dias de folga sem horários, tolerâncias de entrada/saída e carga nominal de cada dia. Carga zero ou não informada na vigência Web significa somar os pares.
- Aceita apenas o tratamento padrão demonstrado no código fonte: modo AFD automático, intervalo marcado, tolerância padrão de intervalo, sem regras flexíveis, móvel, alternada, parcial ou diarista. Divergência entre intervalo declarado e pares, duplicidade, política desconhecida, pares invertidos e virada bloqueiam.
- Não copia configurações de banco/folha, saldo, batidas, feriados, ocorrências, feriados contextuais, aviso, escala D/D+1, 12×36 ou horários alternativos. Agenda que já existe no destino, aviso registrado, marcações/ocorrências/abonos/saldo futuro e fechamento na competência futura ou posterior bloqueiam. Não há substituição, reabertura, chamada ao Conector ou alteração no backup.
