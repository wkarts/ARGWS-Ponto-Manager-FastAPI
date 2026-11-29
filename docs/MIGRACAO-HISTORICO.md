# Migração offline do histórico de marcações

Este utilitário serve para **conferir** o histórico do desktop em uma cópia SQLite e, se solicitado separadamente, importar somente marcações manuais de origem inequívoca. Não é endpoint web e não executa no Conector. Pare o serviço apenas se necessário para obter cópia consistente; mantenha o original intocado e use uma **cópia do destino inicializado**, fora da produção. Faça backup de origem e destino, e proteja os arquivos como dados de pessoal.

## Mapa explícito

Cadastre e confira a empresa e os colaboradores no destino antes. Exemplo sintético (`historico.json`):

```json
{
  "version": 1,
  "source_company_id": 1,
  "target_company_id": 5,
  "month": "2026-11",
  "scope": "reconcile",
  "rows": [
    {"source_employee_id": 11, "target_employee_id": 51, "timezone": "America/Bahia"}
  ]
}
```

O mapeamento é um para um, não é inferido por CPF, nome, matrícula ou NSR. Confira os IDs: o utilitário também verifica empresa, nome e vigência para evitar trocas. O fuso IANA da origem é explícito; ele não é inferido do dispositivo. Por cautela, o dia legado de desligamento não entra na transferência, pois o desktop pode interpretá-lo diferente do último dia inclusivo no Gestor.

```sh
python -m app.migration_history preview \
  --backup desktop-copia.sqlite --destination gestor-copia.sqlite --map historico.json
```

A prévia não grava dados. Ela mostra quantidades por categoria e resultado da conferência da seleção, sem retornar nomes, horários, documentos, NSR ou conteúdo AFD. Marcas sem colaborador resolvido ou com vínculo de outra empresa são contadas dentro das importações da empresa de origem, mas não são associadas automaticamente. A comparação por colaborador, dia e minuto civil das linhas AFD normalizadas aponta coincidências: **não confirma que representam a mesma batida, o mesmo NSR, a mesma máquina ou bytes originais**. Registros fora da competência, importações sem linhas no período e batidas órfãs que não podem ser atribuídas à empresa ficam fora do recorte.

## O que pode ser aplicado

Se a prévia estiver conferida e a intenção for realmente mover o subconjunto manual, coloque `"scope": "manual_only"` no mapa e rode **outra** prévia. `reconcile` não autoriza nenhuma gravação. Com `manual_only`, use o `receipt` da nova prévia:

```sh
python -m app.migration_history apply \
  --backup desktop-copia.sqlite --destination gestor-copia.sqlite --map historico.json --receipt RECIBO_DA_PREVIA
```

- Entram somente manuais simples, ativas, validadas, dentro do vínculo e sem ambiguidade no fuso. A precisão aceita é de minuto; `HH:mm:00` preserva o mesmo minuto. Não entram linhas com NSR, equipamento ou indício AFD; ajustes, justificativas, supressões, inativações, reativações e coincidências no legado também ficam excluídos.
- O recibo vincula cópia, empresas, seleção e estado observado no destino. Conflito com marca AFD ou manual no minuto (inclusive ignorada ou anulada), competência fechada ou borda de semana com mês vizinho fechado bloqueia o lote inteiro. Mudanças desde a prévia pedem novo recibo. Uma repetição idêntica já aplicada não duplica a marcação. Correções posteriores precisam de nova conferência, não são sobrescritas.
- O lote é atômico, sem novas tabelas. Ele registra a operação no tratamento auditado de marcações com referência ao ID legado. Não copia observações ou outros dados pessoais para stdout. O efeito aparece no **cartão de ponto** como manual; não modifica fechamentos, banco de horas consolidado, AFD, NSR ou checkpoints.
- `afd_importacoes.conteudo_bruto` é texto do desktop, não comprovação de bytes originais. `afd_marcacoes` guarda linhas interpretadas e seu estado de processamento; `batidas` pode representar ajuste, descarte ou deduplicação. **Nenhum desses registros é promovido a AFD original.** Arquivos originais preservados à parte podem seguir o fluxo normal de importação AFD depois de validar empresa, equipamento e leiaute. Não fabrique arquivos ou NSR com base no SQLite.

O escopo é de uma competência por vez, até 250 mapeamentos, backup de até 512 MiB, sem WAL/journal de origem em uso e com limite de linhas por recorte. Use o arquivo realmente desconectado da aplicação, não um banco de produção ativo. Rotinas de férias, abonos, jornadas, banco e fechamentos históricos não fazem parte desta etapa.
