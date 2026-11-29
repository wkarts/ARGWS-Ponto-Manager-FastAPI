# Operações do REP via Conector (Bridge v2)

Em **Operações do REP**, selecione a empresa, o estabelecimento e o equipamento. O Gestor registra uma solicitação; o Conector local a consulta por HTTPS de saída e só atende as operações permitidas no seu vínculo e no seu equipamento. Nenhuma URL local, porta, driver ou credencial do REP é informada pela nuvem. O mesmo dispositivo não recebe duas operações ao mesmo tempo no Gestor; a coleta AFD v1 e seu checkpoint não mudam.

| Operação | Condições adicionais |
|---|---|
| Consultar conexão | Retorna o estado do teste local do Conector. Não é a mesma coisa que o último heartbeat. |
| Conferir colaborador | Escolha o colaborador já cadastrado e o seu ID exato no REP. Nome e matrícula de exportação única precisam coincidir. Se não coincidirem, a consulta não associa a pessoa nem exibe o cadastro divergente. |
| Cadastrar novo colaborador | Só administrador, confirmação digitada e perfil REP da pessoa ativa. O Conector não substitui cadastro existente quando não consegue preservar campos locais. Não envia senhas, crachás nem templates biométricos. |
| Remover colaborador do REP | Só administrador, confirmação digitada e vínculo já confirmado pelo resultado da conferência ou cadastro. Não apaga pessoa, cartões nem marcações no Gestor. |
| Consultar/cadastrar empregador | Cadastro inicial exige administrador, confirmação digitada e documento da empresa ativa, reaproveitado da Exportação para REP. O Conector confirma que não há empregador antes de gravar para não limpar dados fiscais existentes. O recurso só aparece como suportado se anunciado pelo Conector; resultado de leitura no Gestor não exibe CPF/CNPJ, endereço ou inscrições acessórias. Alterações não representadas devem permanecer locais. |
| Sincronizar data/hora | Só administrador e confirmação digitada. O Conector usa o tempo de sua instalação; o Gestor não envia um relógio arbitrário. |

Operadores de RH da empresa podem consultar e solicitar leituras. Leitores apenas acompanham a situação; perfil restrito ao estabelecimento não passa automaticamente a ver os cadastros de RH. O Conector também precisa habilitar o recurso localmente; o Gestor não promete suporte por modelo a partir do cadastro. Catálogo ausente/antigo indica suporte **não confirmado**. A lista publicada pelo próprio Conector expira em 15 minutos.

Não há relay livre: nada de rota/método informados pelo Gestor, comandos arbitrários, raw exchange, credencial de rede, alteração do destino local, biometria ou descoberta de rede. Edição sensível dos cadastros ou recursos não listados continua na interface local. Ative tudo somente após conferir credenciais, vínculo e firmware com o responsável; os testes desta PR usam fixtures, não relógio real.

## Contrato interoperável

Prefixo de agentes: `/api/v2/ponto-manager/conector`. Somente HTTPS + Bearer opaco existente do estabelecimento e `rep_id` pareado. `POST /capabilities` opcional: `{rep_id,operations:[...nomes]}`. Sem cadastro global de suporte. `POST /commands/claim` recebe `{rep_id}` e responde 204, ou `{command_id,rep_id,lease_token,lease_expires_at,operation,payload}`. A concessão é única, até 360 segundos, com vencimento UTC; não é reemitida depois de vencida. Operações conhecidas:

- `get_status` com `{}`; resultado `{online: boolean}`.
- `get_employee` e `remove_employee` com `{employee_id}`, ID no REP de 1 a 12 dígitos. Zeros de preenchimento não criam outro vínculo no Henry. Para remover, o payload exige também `expected_name` e `expected_registration` do vínculo confirmado (ambos validados no Conector antes da remoção). Consulta retorna `{employee: null | {id, registration, name, active}}`.
- `upsert_employee` usa `{id,registration,name,active,pis?}` proveniente do cadastro; se informar PIS, tem de ser o mesmo identificador físico. Matrícula até 32 bytes e nome até 52 bytes. Não envia `verify_biometric` na requisição do Gestor. O Conector não atualiza existentes pela ponte no recorte em que os campos de segurança não podem ser lidos com fidelidade.
- `get_employer` com `{}`; resultado `{employer: null | {id,tax_id,legal_name,trade_name?,address?,cno?,cei?,active}}`; documento pode ser nulo na leitura.
- `upsert_employer` usa `{id,tax_id,legal_name,active}` com ID numérico correspondente ao CPF ou CNPJ (11 ou 14 dígitos) e razão social do cadastro; o Gestor não envia endereço ou registros incompletos.
- `synchronize_clock` com `{}`.

`POST /commands/{command_id}/complete` recebe `{rep_id,lease_token,status,result}`, com status `ok`, `denied`, `unavailable` ou `uncertain`, e resultado tipado conforme acima ou `{}` para gravações e estados negativos. Responde `{command_id,status:"accepted"}` somente após registro transacional. Repetição exata da conclusão persistida é leitura idempotente; resultado divergente, lease vencido ou outro vínculo não é aceito. A aplicação descarta o payload de solicitação após concluir/vencer. Uma gravação incerta exige conferência local e revisão por administrador, sem reexecutar a anterior. A administração só desbloqueia novas solicitações; a revisão não afirma o resultado físico.

Para operadores, os endpoints de painel em `/api/v1/devices/{id}/rep-bridge` respeitam os grants do Gestor e usam `request_id` UUID para evitar duplicidade de requisição (não utilizar nova chave diante de erro de rede). Rotas AFD existentes continuam na versão 1.

## Prova cruzada com o Conector Rust

No checkout do Conector que contém o teste `receiver_v2_https_real_api_simulated_rep`, aponte `PONTO_FASTAPI_PYTHON` para o Python 3.12 com `requirements-test.txt` desta aplicação e passe o **comando do teste sintético** ao wrapper `scripts/qa/with-fastapi-bridge.sh` deste repositório. Ele cria uma SQLite nova, CA e certificado leaf para 127.0.0.1, credencial efêmera e os helpers de fila/consulta, e encerra o servidor ao final. Só funciona em loopback. Não use esta ferramenta com binário de produção, credenciais de clientes ou um relógio real.

O processo filho recebe `PM_FASTAPI_FIXTURE_PARAMS` em JSON (`base_url`, `pem`, `rep_id`, `token`, `queue_helper`, `inspect_helper`). As credenciais só valem na bancada. O helper `queue` recebe a operação e JSON sintético e imprime o ID; o helper `inspect` recebe o ID e devolve a situação de painel. O teste do Conector usa os handlers reais contra um simulador TCP e confere o resultado na API real, sem desabilitar a validação TLS. A prova que roda exclusivamente nesta PR (`scripts/qa/bridge-https.py`) também usa TLS, porém não substitui a prova cruzada com o executável Rust.
