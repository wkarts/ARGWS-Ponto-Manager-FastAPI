# Feriados e férias históricas: conferência offline

Use **cópias SQLite**, isoladas da operação: backup consistente do desktop e cópia inicializada do Gestor. O original da origem nunca é alterado. Não use o banco de produção como destino. A ferramenta é CLI local e não autentica por sessão web; o manifesto identifica a conta administradora existente em nome de quem a trilha será registrada. Restrinja acesso aos arquivos e a quem pode executar a ferramenta.

O formato conferido tem `feriados` com contexto, vínculos de empresas/departamentos e regras livres; e `ferias_colaboradores` com datas inclusivas e estados. A apuração do desktop considera férias ativas com estado `ativo` ou `concluido`, mas a transferência histórica é deliberadamente mais restrita: somente concluídas podem ser aplicadas. A prévia permite conferir os demais casos sem gravar.

Exemplo sintético de `calendario.json`:

```json
{
  "version": 1,
  "scope": "reconcile",
  "source_company_id": 1,
  "target_company_id": 5,
  "actor": "admin",
  "start": "2025-09-01",
  "end": "2025-09-30",
  "holiday_ids": [50],
  "vacations": [{
    "source_vacation_id": 70,
    "source_employee_id": 11,
    "target_employee_id": 51
  }]
}
```

IDs legados e de destino são conferidos por empresa. Para férias, nome e vigência do vínculo precisam coincidir; pode haver diferença de um dia no último dia inclusivo do Gestor, mas o próprio dia de desligamento legado é excluído. O período é integral: não encurta férias que cruzam o recorte. Use somente dias já encerrados, até 366 dias inclusivos e até 250 registros. O backup não pode ter WAL/journal ativo.

```sh
python -m app.migration_calendar preview \
  --backup desktop-copia.sqlite --destination gestor-copia.sqlite --map calendario.json
```

A prévia lista IDs selecionados, motivos de bloqueio, quantidade pronta e o recibo, sem nomes, descrições, anotações pessoais ou horários. Há casos só de conferência:

- Feriados globais, departamentais, operacionais, de várias empresas, inativos ou com regra de jornada, compensação ou observação. Apenas **feriado ativo e simples de uma única empresa** é elegível.
- Férias programadas, ativas não concluídas, canceladas, truncadas ou fora de vínculo. Apenas **férias concluídas, ainda registradas como ativas e sem evidência de cancelamento** são elegíveis.
- Sobreposição, ou indício de efeito em turnos adjacentes: feriados contextuais, férias, faltas/ocorrências, aviso, abonos ou marcações. O destino também bloqueia meses fechados e lançamentos de banco no entorno de até seis dias, pois a conferência pode usar dias de uma semana vizinha. Uma coincidência não substitui decisão humana.

Para transferir, selecione apenas itens comprovados, troque para `"scope": "simple_only"` e **gere outra prévia**. Confira antes de executar:

```sh
python -m app.migration_calendar apply \
  --backup desktop-copia.sqlite --destination gestor-copia.sqlite --map calendario.json \
  --receipt RECIBO_DA_PREVIA
```

Se houver bloqueio, nenhuma linha é gravada. O recibo liga o backup, o destino, a seleção e o estado consultado. O mesmo lote íntegro já aplicado retorna sem duplicar. A transferência usa os cadastros existentes de feriado e ausência e a trilha de configuração, preservando fechamentos, banco, marcações e arquivos. Observações de férias, ocorrências, abonos, regras especiais e demais históricos não são recriados.
