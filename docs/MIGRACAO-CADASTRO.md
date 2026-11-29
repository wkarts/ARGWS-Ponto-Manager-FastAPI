# Importação supervisionada de cadastro a partir do Manager desktop

O comando local `app.migration_people` copia **somente o cadastro mínimo de colaboradores explicitamente selecionados**, de uma cópia SQLite offline do desktop para uma instalação FastAPI **de homologação**. É complementar ao [inventário somente leitura](MATRIZ-PARIDADE.md#inventário-da-base-sem-migração-automática). Não migra empresa, departamento, função, centro de custo, equipamento, jornada, afastamento, batida, arquivo AFD, contrato, aviso, fechamento, senha, fila ou saldo de banco de horas. Não toca no banco Laravel/MySQL. Não há API, rotina automática ou operação no relógio.

## Origem demonstrada e limites

A leitura do desktop na revisão `b62a12f2b81bb64afbe4f1e10095577fa8204a67` confirmou a junção `funcionarios.empresa_id` → `empresas.id`, os campos `funcionarios.id/nome/ativo/data_admissao/data_demissao` e que `documento` e `matricula` são campos separados, não um identificador AFD comprovado. Esses dois campos nem são lidos. Tabelas com outros nomes, colunas geradas/substituídas, registros ambíguos e cópias com WAL/journal pendente são recusados. A compatibilidade é **com esse recorte do esquema**, não com toda release ou personalização possível.

A data de admissão é obrigatória e precisa vir no formato `AAAA-MM-DD`. Se houver desligamento, o mapa deve informar o **último dia inclusivo no FastAPI**. A data precisa ser a registrada na origem ou o dia anterior, sempre após ou na admissão. Isso força conferência: o desktop pode excluir a própria data de demissão e tem exceções por aviso; o novo cadastro inclui seu dia final. Não há conversão automática nem reconstrução de aviso histórico. Inativo sem data de desligamento, nome/vigência inválidos ou outra diferença precisam ser resolvidos à parte; não invente datas. O cadastro mínimo não representa todos os estados do colaborador no desktop.

## 1. Prepare cópias e mapeamento

1. Gere uma cópia SQLite consistente pelo procedimento de backup do desktop; não copie só o arquivo principal de um banco ativo em WAL. Use-a offline, em volume somente leitura quando possível (limite 512 MiB). A origem nunca é aberta para escrita.
2. Prepare uma **instalação de teste**, cadastre a empresa de destino, pare web/worker e faça cópia fechada da SQLite de destino em pasta protegida. Use somente essa cópia na importação; preserve a anterior para comparação e reversão. O destino precisa existir, ter o esquema FastAPI e conter a empresa escolhida.
3. Confira os IDs de ambas as empresas por separado na respectiva instalação. Monte um mapa JSON privado (permissão 0600, até 250 linhas/128 KiB). Para cada ID legado informe o identificador AFD confirmado por operador autorizado, **string de 11 ou 12 dígitos, com zeros à esquerda**. Não use nome, matrícula, CPF ou PIS como chute automático para o AFD. Identificadores podem coincidir em empresas distintas; jamais em duas linhas do mesmo mapa. Não copie o ID de pessoa legado para a PK nova.

Exemplo exclusivamente fictício:

```json
{
  "version": 1,
  "source_company_id": 41,
  "target_company_id": 2,
  "rows": [
    {"source_employee_id": 400, "target_afd_identifier": "00000000001"},
    {"source_employee_id": 500, "target_afd_identifier": "000000000002", "dismissed_inclusive": "2023-04-05"}
  ]
}
```

## 2. Faça a prévia, confira e aplique

No ambiente Python 3.12 com dependências do próprio FastAPI:

```sh
python -m app.migration_people preview \
  --backup ./legado-offline.sqlite --destination ./ponto-web-homolog.sqlite --map ./mapa-privado.json
```

Confira `source_company_id`, `target_company_id`, `total_source_company`, `selected`, `would_insert`, `unchanged` e a correspondência ID por ID com a seleção real. Uma diferença entre total e selecionados é **lote parcial explícito**, não importação completa. A prévia não insere dados e só imprime IDs internos, contagens e recibo. Não imprime nomes, campos de documento ou identificador AFD. Retenha mapa e recibo/aplicação em registro privado da operação, nunca no Git/chat; IDs também podem identificar pessoas internamente.

Após conferência, copie a string `receipt` **daquela prévia**, no formato `SHA256:SHA256`:

```sh
python -m app.migration_people apply \
  --backup ./legado-offline.sqlite --destination ./ponto-web-homolog.sqlite --map ./mapa-privado.json \
  --receipt '<recibo-da-prévia-conferida>'
```

O recibo é verificação de integridade e versão, **não assinatura, permissão ou senha**. Vincula a cópia do backup, as empresas, o arquivo/caminho da instalação de destino, a seleção e o estado cadastral encontrado. Se outro processo cria só parte do lote ou altera associação/empresa entre prévia e execução, confira novamente e gere outra prévia. Um identificador já existente com nome ou vigência diferente é conflito, nunca sobrescrito. Idempotência: a reaplicação com o mesmo plano, se **todo o lote** já estiver idêntico no mesmo destino, retorna as mesmas associações e zero inserções. Uma única transação aplica tudo ou nada; erro ao gravar uma linha reverte as anteriores. Guarde o mapa de IDs gerado e valide, no navegador de homologação, cada colaborador e empresa sem ajustar a base original.

Se estiver só com a imagem, o mesmo módulo existe nela: rode apenas em contêiner descartável `docker run --rm --network none` com os backups/mapas montados somente leitura, o diretório privado da **cópia FastAPI de homologação** gravável para UID/GID 10001 e a referência exata por digest da imagem. Não compartilhe diretórios ou credenciais com a produção. Faça prévia e execução usando o mesmo caminho interno. Não coloque a cópia do SQLite nem o mapa no contexto de build.

**Reversão de homologação:** descarte a cópia de teste importada ou volte para outra cópia do backup FastAPI anterior, preservando ambas se precisar auditar. Nunca reverta apagando IDs ou registros avulsos de uma base em uso. Após o cadastro, a movimentação histórica continua não migrada; nenhuma entrega ou conciliação histórica deve ser anunciada só por terem sido importados nomes e vínculos.
