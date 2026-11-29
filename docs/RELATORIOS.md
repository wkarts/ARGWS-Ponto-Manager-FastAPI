# Central de relatórios operacionais

Em **Relatórios**, selecione a empresa no topo, uma competência e a consulta:

| Consulta | O que entra | Como conferir |
| --- | --- | --- |
| Horas | Colaboradores cujo cartão tem dias no mês, inclusive marcação fora do vínculo que o motor sinalize. | Totais do mesmo cartão: previsto, trabalhado, saldo, extra, atraso, saída antecipada e quantidade de pendências. **Ver detalhe** mostra dias e as horas das marcações. |
| Pendências | Somente colaboradores com ocorrência no campo de pendências do cartão atual. | O detalhe mostra apenas os dias apontados e seus motivos. Ausência de marcação em dia que o motor contabiliza sem pendência **não é** incluída como erro novo. Os totais da linha se referem ao cartão mensal, não ao subtotal de dias pendentes. |
| Arquivo de fechamentos | Fechamentos de conferência já gravados para aquela empresa e competência. | Lista responsável, data/hora UTC e identificador. Totais, nome e dias vêm do JSON lacrado na época; a leitura confere SHA-256. Não recalcula, não fecha, não reabre e não substitui o cartão. |

A duração exibida é **h:mm**, inclusive saldo negativo. O CSV usa minutos inteiros assinados, UTF-8 com BOM, campos entre aspas e `;` como separador. Campos de texto com prefixo interpretável como fórmula recebem apóstrofo; controles/separadores de linha dentro do texto são normalizados. Não são exportados CPF/PIS, linha AFD bruta nem credenciais. A interface mostra nome e horários, portanto trate CSV, impressões e PDFs salvos como informações de pessoal.

**Lotes:** 5, 10 ou 25 itens por vez; o backend impõe 25 no máximo. As consultas atuais avaliam no máximo esse número de colaboradores por página. Um lote de pendências pode ter zero resultados **e ainda ter próximo lote**; a tela diferencia as duas situações. A paginação usa o último ID consultado, não deslocamento, e recomeça quando se altera a competência, a consulta ou a empresa. Cada consulta lê um retrato transacional local; não há congelamento global entre páginas/arquivos. Quando necessário reproduzir uma versão, use o arquivo de fechamentos, não uma nova consulta de horas. A prévia atual e um CSV baixado depois podem divergir se houver novos dados.

**Saída:** com a lista aberta, **CSV deste lote** e **Imprimir este lote** não incluem as demais páginas. Após **Ver detalhe**, os mesmos controles passam a exportar/imprimir somente aquele colaborador/fechamento. A impressão usa a página HTML em A4 paisagem, sem navegação da aplicação; o navegador permite salvar PDF. Não há pacote PDF assinado, acesso público, disparo de e-mail, exportação de folha ou homologação fiscal/trabalhista.

**API somente leitura:** `GET /api/v1/companies/{empresa}/reports/{hours|issues|closings}?month=AAAA-MM&after=0&limit=10`. O retorno indica `scanned`, `next_after` e `rows`. Para o detalhe, acrescente `/{key}` ao caminho, mantendo a competência. Em fechamentos a chave é o ID do fechamento; nos demais é o ID do colaborador. Adicione `format=csv` à lista ou ao detalhe para baixar o mesmo recorte. A autorização é a do cartão da empresa, incluindo operadores/leitores vinculados e administrador; IDs de outra empresa não dão acesso a linhas nem ao CSV. Não exporta arquivos legais REP (AFD/AEJ), não representa pagamento nem substitui o fechamento oficial.

## Fechamento por seleção

Em **Relatórios → Fechamento em lote**, selecione a competência e até 25 colaboradores da empresa ativa. A prévia lista separadamente prontos, pendências, ausência de dados, mês em curso e retrato anterior divergente. Selecionar e consultar não grava. O botão de confirmação fica habilitado só para operadores da empresa ou administradores. Perfil com acesso a um único estabelecimento não ganha escopo de RH.

A confirmação confere novamente todas as pessoas, a competência, cada cartão e a integridade de retratos anteriores. Qualquer pendência ou mudança após a prévia recusa **todo** o lote. A competência só está habilitada após acabar em todos os fusos dos REPs cadastrados naquela empresa (ou `America/Bahia` sem REP). Mesmo assim uma janela de plantão ainda em curso permanece pendência do cartão. Retratos já fechados e idênticos são reconhecidos sem duplicação. A gravação do lote é atômica na mesma tabela de fechamentos, com ator, timestamp e SHA-256 individuais. Relatórios e CSV leem os mesmos documentos preservados. Não é fechamento financeiro de banco/folha.

API sob `/api/v1/companies/{empresa}`: `POST /closing-batches/preview` recebe `month` e `employees` (IDs distintos); `POST /closing-batches` exige também `expected_hash`, devolvido na prévia. Não expanda os lotes por adivinhação de IDs; a seleção é explícita, limitada, e deve pertencer integralmente à empresa. Caso algum cartão já fechado divirja do atual, consulte a versão original; nenhum fluxo substitui o retrato.
