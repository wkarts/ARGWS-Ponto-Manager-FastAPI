# Inclusão manual e tratamento em lote

Em **Cartão de ponto → Ajustes de marcações**, escolha colaborador e competência. O dia restringe a consulta e a escolha da batida; o lote pode reunir até 100 operações em dias diferentes **da mesma competência e do mesmo vínculo**. Confira o fuso IANA da inclusão: o navegador apenas sugere um valor. A hora é local. Horas inexistentes ou ambíguas em transições de fuso e inclusões fora do vínculo são rejeitadas.

1. Escolha incluir manual, anular manual, desconsiderar AFD ou voltar a considerar AFD.
2. Informe a justificativa da operação e adicione à lista. Nada é gravado nessa etapa.
3. Confira motivos, dias, horas e fontes e clique em **Aplicar lote**. Se a conexão cair, **Reenviar mesmo lote** reutiliza a chave original. A escolha de outra competência, pessoa ou saída da aba descarta a lista local; confira o histórico antes de refazer um envio de resultado incerto.

Para substituir uma hora, primeiro anule a manual (ou desconsidere o AFD), depois inclua a hora correta no mesmo lote. As operações são avaliadas na ordem exibida. Um conflito desfaz o lote inteiro. Nenhuma operação cria um NSR, edita um AFD, altera seu checkpoint, ou remove a marcação original. O cartão identifica inclusões como **(manual)**. O histórico paginado da aba registra autor, data/hora UTC, ordem e motivo de cada item, inclusive anulações. Decisões individuais de AFD feitas fora dos lotes continuam no histórico de revisão do equipamento.

O fechamento da competência bloqueia novos lotes daquele colaborador/mês. Reenvios idênticos já aplicados retornam o recibo original. Ajustes em competências vizinhas podem modificar a avaliação semanal de uma jornada que cruza meses; a prévia indica divergência quando mudar, sem reescrever o fechamento. O extrato do banco não é atualizado por um lote: use o fluxo próprio de conciliação.

## API

Escopo: `/api/v1/companies/{empresa}/people/{colaborador}/punch-amendments`.

- `GET ?month=2026-11&day=2026-11-23`: batidas AFD e manuais ativas do dia, estado de fechamento e últimos dez lotes do mês. `before=<next_before>` continua o histórico. Leitura para os perfis com acesso à empresa.
- `POST`: operador autorizado. Exemplo sintético:

```json
{
  "month": "2026-11",
  "request_key": "exemplo-sintetico-001",
  "changes": [
    {"action":"ignore","device_id":1,"nsr":80,"reason":"Saída duplicada conferida"},
    {"action":"add","day":"2026-11-23","time":"17:00","timezone":"America/Bahia","reason":"Saída confirmada na conferência"}
  ]
}
```

`void` referencia exclusivamente `manual_id`; `accept`/ `ignore` referenciam exclusivamente o par equipamento/NSR. A chave é única por colaborador e vinculada a autor e conteúdo normalizado. Retorno: `batch_id` e `count`. Conflitos e referências fora do escopo não inserem nenhum item. Este recurso trata a conferência operacional local; não emite arquivo fiscal, folha ou certificado de conformidade.
