# Arquivo offline de retratos do desktop

O fechamento mensal do desktop possui competência, colaborador, intervalo, totais, estado e o resumo JSON da apuração. Regerar pode substituir o JSON da mesma competência. A auditoria guarda metadados de geração, não o resumo anterior nem um ator. O caminho do HTML no desktop não contém bytes nem checksum. O Gestor arquiva o que está comprovado na **cópia fornecida**, sem inferir versões anteriores, assinatura, equivalência de folha ou fechamento legal.

Use backup SQLite consistente **desconectado**, sem WAL/journal ativo, e destino inicializado **em outra cópia SQLite**, fora da produção. Confira empresas e cadastre os colaboradores no destino. O manifesto vincula os IDs explicitamente e exige coincidência de nome e vigência do vínculo. A conta administradora de destino é indicada para a trilha local. Isto não é uma autenticação web, e quem executa a CLI precisa ter acesso autorizado às cópias.

Exemplo sintético de manifesto:

```json
{
  "version": 1,
  "scope": "reconcile",
  "source_company_id": 5,
  "target_company_id": 1,
  "actor": "admin",
  "rows": [{
    "source_closing_id": 89,
    "source_employee_id": 11,
    "target_employee_id": 50,
    "month": "2025-11"
  }]
}
```

```sh
python -m app.migration_closing preview \
  --backup desktop-copia.sqlite --destination gestor-copia.sqlite --map fechamentos.json
```

A prévia não cria tabelas, não grava dados e não imprime nomes, batidas ou texto do arquivo. Confere competência e limites do mês, pessoa, totais coerentes com o resumo, JSON e eventos de auditoria com vínculo inequívoco. O modo `reconcile` não pode aplicar. Se houver retrato nativo, compara apenas os totais com campos em comum; igualdade não comprova equivalência. Divergência não sobrescreve nem altera o nativo.

Para arquivar o lote conferido, use `"scope":"archive"`, gere **nova prévia** e use seu recibo:

```sh
python -m app.migration_closing apply \
  --backup desktop-copia.sqlite --destination gestor-copia.sqlite --map fechamentos.json \
  --receipt RECIBO_DA_PREVIA
```

O arquivo conserva o texto JSON e a trilha disponível no backup em UTF-8, sem reformatar, com SHA-256 por documento e resumo de integridade da trilha. A origem fica somente leitura. O destino grava em tabelas de **arquivo histórico**, não em `closing`, e registra a importação na auditoria local. Reaplicação idêntica não duplica; uma segunda versão diferente para a mesma pessoa/competência não substitui a primeira. O lote é atômico, incluindo a criação inicial das tabelas. Resumo ausente, data ambígua, totais inconsistentes, auditoria contraditória ou escopo divergente bloqueiam o lote.

**Relatórios → Histórico do desktop** mostra os totais da competência separados do fechamento nativo. Leitores da empresa veem o resumo; operadores dessa empresa e administradores podem baixar os JSONs e conferir a trilha. O Gestor verifica a integridade antes de entregar cada anexo. O download não renderiza o documento; não segue nem abre caminhos do desktop. A carga original da auditoria pode conter texto de caminho do desktop e dados de pessoal; trate-a como arquivo privado. Contas limitadas a estabelecimento não passam a ter acesso a relatórios da empresa toda. Os hashes comprovam integridade dos bytes arquivados, não autenticação legal.

Limites: 125 retratos por manifesto, 2 MiB por resumo e até 250 eventos de 128 KiB por retrato, com máximo de 32 MiB por lote. HTML, arquivos AFD, banco de horas e fechamento nativo não são modificados.
