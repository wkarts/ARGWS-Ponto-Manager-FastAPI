# Permissões operacionais por empresa

**Configuração → Permissões operacionais** permite ao administrador restringir
um usuário em uma empresa sem trocar seu vínculo de consulta/operação nem sua
Matriz/Filial. Ausência de política significa **manter o papel existente**.
Uma seleção vazia bloqueia as três capacidades abaixo. Alterações valem na
próxima requisição, inclusive para quem já está conectado. Nenhuma concessão
do operador atualmente instalado muda de forma automática.

| Na tela | Capacidade de referência | Limite |
|---|---|---|
| Receber AFD e solicitar coleta | `batidas:manage` | Upload manual e solicitação de coleta, somente se operador do estabelecimento. Não dá acesso aos cadastros de RH nem permite alterar o tratamento. |
| Revisar marcações, ajustar e lançar ocorrências | `tratamentos:manage` | Classificação direta exige também o estabelecimento. Ajustes de dia, grade/lote e lançamento/anulação de ocorrências e abonos exigem também operação da empresa inteira. |
| Confirmar fechamentos individuais e em lote | `fechamentos:manage` | Somente se operador da empresa inteira. Prévia e consulta mantêm o escopo preexistente; não cria regra de dupla aprovação ou reabertura. |

As três famílias vêm das permissões declaradas no desktop
`b62a12f2b81bb64afbe4f1e10095577fa8204a67`, `src-tauri/src/commands/auth.rs:41–51`.
Atribuímos os nomes às operações equivalentes do web. Não transplantamos os
perfis do desktop, nem introduzimos autorização global. A política não
concede um papel, não abre dispositivos de outra filial, não muda o acesso de
leitura (inclusive o acesso preexistente de operadores a comprovantes), não
altera outros cadastros ou banco de horas, e não afeta o token de máquina do
Conector nem a fila já enfileirada. Retirar o vínculo de empresa não remove
a restrição de quem ainda é operador de um estabelecimento dessa empresa.

API do administrador: `POST /api/v1/admin/operational-policy` com
`{username,company_id,rules}`, onde `rules` é a lista explícita ou `null` para
herdar do papel. `GET /api/v1/admin/configuration` lista as regras
personalizadas. A auditoria registra ator, empresa e estados anterior/novo.
A tela só exibe as ações permitidas na última consulta; a gravação reconfirma
sempre papel e capacidade no backend. Não é preciso trocar a senha ou a
sessão para revogar a ação.
