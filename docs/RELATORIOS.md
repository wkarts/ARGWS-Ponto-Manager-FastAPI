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
