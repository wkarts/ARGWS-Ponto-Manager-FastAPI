# Matriz de migração do Ponto Manager

Inventário funcional para decidir a migração com o proprietário. “Pendente” nunca significa “retirar”. Não aposentar o aplicativo existente, não reutilizar identificadores de equipamento e não mudar o responsável pela coleta até a integração em paralelo *sem dupla leitura*, conciliação histórica e autorização operacional.

**Como ler:** “parcial” indica fluxo equivalente apenas no recorte explicitado, não paridade. Os testes do piloto usam dados sintéticos; estabilidade em um laboratório não é homologação pelo setor de pessoal. Cada ampliação deve incluir caso legado de referência, teste sintético, exclusão entre empresas, comparação antes/depois e plano de retorno.

| Família | Retrato inicial (histórico) | Pendências da primeira revisão e critério de validação |
|---|---|---|
| Início e contexto | Menu operacional e seleção da empresa | Dashboard de acompanhamento, atalhos e início por perfil; comparar as ações disponíveis a cada papel. |
| Empresas e pessoas | CLI de empresa; cadastro mínimo com identificador AFD, admissão/desligamento | Cadastro completo de empresas, funcionários, departamentos, funções, centros de custo e mudanças de vínculo. Confrontar a pessoa correta em troca de departamento e múltiplos contratos. |
| Estrutura de horário | Pares diurnos por dia da semana, com vigência, carga e tolerâncias | Horários próprios, escalas rotativas/alternadas, diaristas, folgas dinâmicas, dias parciais e regras por contexto. Não simular regimes ausentes como jornada fixa. |
| Calendário e ocorrências | Feriado por empresa, férias e período de ausência justificada | Feriado global, multiempresa/departamento e contexto operacional com prioridade; tipos de eventos e justificativas completos, anexos, abono parcial e aviso prévio. Validar com sobreposições e troca de mês. |
| Equipamentos e importação | Mapeamento de um REP autorizado, AFD manual/Conector, recibos e checkpoint | Cadastro técnico amplo, diagnóstico e operações administrativas suportadas por modelo, reimportação e formatos adicionais. Provar em simulador/fixtures autorizadas e depois no equipamento sem coleta concorrente. |
| Lançamentos e tratamento | Consultar batidas; considerar/desconsiderar com trilha | Inclusão/alteração manual individual, edição assistida do cartão, operação em lote e casos de duplicidade. Nunca sobrescrever o original. |
| Apuração e banco | Cartão mensal e banco de conferência individual: prévia, automático por dia, ajustes manuais, extrato e auditoria | Jornada, rubricas e regras completas, por período/empresas/departamentos e processamento coletivo, saldos históricos, limites, vencimento, compensação, regras contratuais e sincronização dos lançamentos. Validar coluna a coluna contra a apuração e o extrato reais antes de migrar. |
| Fechamento e relatórios | Conferência mensal imutável, HTML imprimível e CSV do retrato | Fechamento operacional completo com totais de banco, centro de relatórios, relatório de horas e histórico de relatórios gerados; comparar cartões e arquivos de períodos já conhecidos. |
| Intercâmbio regulamentar | Sem exportação oficial | Levantar cada arquivo REP/relatório previsto e sua revisão. Validar com material oficial e amostras homologadas. Não rotular cartões do piloto como documentos legais. |
| Integração e operação | Fila de coleta específica, DTO HTTP do Conector, liveness | Não equivale à fila geral de sincronização. Preservar registros e consumidores existentes de API interna, documentação de API, webhooks e WebSocket; painel do Conector, logs e diagnósticos operacionais completos. |
| Administração, dados e suporte | Conta local, operador/leitor por empresa, CLI de administração | Perfis/permissões granulares, gestão de usuários e sessões, parâmetros, base, cópia/restauração, migração do histórico, guias, informação de versão e ficha técnica. Validar restauração em outra instalação antes de desmontar o desktop. |

**Separação dos produtos:** o navegador não herda transporte TCP do processo local. Conservar compatibilidade com o Conector existente ou implementar/adotar transporte no backend local depois de aferir protocolo e topologia. Instalação em servidor remoto não alcança a LAN do cliente automaticamente. Não varrer redes, publicar portas de dispositivos nem duplicar o serviço para “testar”.

**Decisão de corte:** para cada recurso, apresentar evidência, substituto e impactos ao proprietário. Somente a decisão explícita dele altera o destino do recurso. Nenhuma exclusão funcional foi aprovada nesta etapa.

## Rastreabilidade por entrada de navegação

A revisão de origem encontrou **44 entradas** no catálogo principal de navegação do Manager. Uma entrada não equivale a um caso de uso: por exemplo, cartão e relatórios têm operações internas próprias. Use a lista abaixo na homologação; não conte a tela como portada só porque existe link com título parecido.

| Grupo de revisão | Entradas (quantidade) |
|---|---|
| Contexto e cadastros (15) | Painel inicial; empresas; funcionários; departamentos; funções; centros de custo; horários; escalas; jornadas; regras contextuais; feriados; férias; aviso prévio; equipamentos; tipos de evento. |
| Operação de pessoal (9) | Justificativas; marcações; cartão individual; tratamento individual; entrada AFD; apuração; banco de horas; fechamento do mês; tratamento em lote. |
| Saídas (4) | Central de relatórios; relatório de horas; relatórios gerados; exportação de arquivos REP. |
| Conectividade (3) | Painel do Conector; fila de sincronização; integrações. |
| Administração e suporte (13) | Guia do usuário; sobre; contas; perfis; parâmetros gerais; base de dados; logs; diagnóstico; API interna; documentação interativa; webhooks; WebSocket; ficha técnica. |

O inventário também deve contemplar comandos e efeitos que não aparecem nesta navegação, como auditoria, anexos, geração em lote, reimportação e migração. Sua equivalência será avaliada por comportamento e dados, não pelo número de menus.

### Inventário da base sem migração automática

Para planejar a homologação, obtenha uma cópia SQLite consistente e offline por backup suportado pelo coletor antigo. Não copie apenas o arquivo principal com o sistema gravando WAL. Na árvore de desenvolvimento ou em contêiner isolado com o backup montado somente para leitura, execute `python -m app.migration_inspect caminho/backup.sqlite`. O utilitário não pede nomes de funcionários, senhas nem certificados e não imprime valores dos registros, apenas situação e contagem de tabelas conhecidas por área. Tabelas ausentes ficam explícitas; views e tabelas virtuais são ignoradas; arquivo não reconhecido ou com journal/WAL pendente é recusado. Isto **não** importa dados, garante compatibilidade nem substitui uma reconciliação supervisionada dos históricos.

## Registro das primeiras revisões da mesma PR de homologação

A matriz histórica acima descreve a primeira revisão. Nesta revisão vieram o primeiro acesso e os cadastros operacionais no navegador, o organograma, feriados contextuais, jornadas diurnas avançadas selecionadas, aviso prévio delimitado, inclusão/anulação individual ou em lote, banco de horas de conferência, central de relatórios e instalação offline por imagem. Consulte os guias de cada área para critérios exatos: não há equivalência automática para todos os 44 itens. Exportações oficiais/relatórios REP, transposição validada de histórico, equipamentos reais, portabilidade integral de integrações, sessões granulares e todos os regimes/decisões contratuais continuam sujeitos a implementação e homologação. Nenhuma funcionalidade foi marcada para remoção.


### Conferência operacional da revisão atual

| Recurso | O que está disponível | O que continua pendente |
|---|---|---|
| Virada do turno e escala 12×36 | D/D+1, fuso e margem explícitos, competência pelo começo, marcações originais e duração em UTC. Plantões diurnos/noturnos em datas alternadas, com referência explícita e histórico por vigência. Ver [jornadas](JORNADAS.md). | Troca de equipe automática, adicionais noturnos convencionais, efeitos de feriado na 12×36 e rateio em férias/feriado na virada. Não usar como folha. |
| Banco de horas | Saldo anterior, movimento e saldo final do recorte; compensação parcial/total, reversão vinculada e trilha das linhas substituídas a partir da revisão. Ver [banco](BANCO-HORAS.md). | Vencimentos, limites contratuais, conversão em dinheiro, regras de convenção e reconciliação do histórico real. |
| Arquivo de cadastro de REP | TXT de empresa e colaboradores nos cinco padrões observados no desktop, com referência de data e geração auditada. Ver [exportação](EXPORTACAO-REP.md). | Autorizar e validar importação por modelo/firmware separadamente. **Não** equivale a documento oficial/exportação de folha. |
| Resumo da empresa | Painel agrega marcações e revisão por dia do REP, recebimentos/solicitações em UTC e estado atual da fila sem exibir PII. [Guia](PAINEL-OPERACAO.md). | Diagnóstico externo do equipamento, telemetria em tempo real, fila geral e integração histórica. |
| Cadastro histórico mínimo | Importação local selecionada de colaboradores, perfil de empresa explícito, prévia e aplicação transacional com checksum. [Guia](MIGRACAO-CADASTRO.md). | Batidas originais, decisões, jornadas, saldo, fechamento, contas e outros dados da instalação anterior não são transpostos. |
| Conciliação de histórico | Prévia offline por empresa/pessoa/competência; conta linhas AFD normalizadas, duplicidades e lacunas por minuto civil, sem promover registro a AFD. Recibo adicional e transação permitem importar manuais inequívocas com trilha. [Guia](MIGRACAO-HISTORICO.md). | Originais AFD devem vir de arquivo-fonte autenticado; jornadas e ocorrências históricas, tratamentos, fechamento, extrato e folha ainda não são transpostos em conjunto. |
| Justificativa em um dia | Abono parcial/integral, separado do tempo trabalhado, com comprovante privado opcional, acesso auditado e retenção no histórico. [Guia](ABONOS.md). | Anexos em outros tipos de ocorrências, catálogo de justificativas, períodos parciais combinados e efeitos em folha permanecem fora da validação. |
| Calendário histórico | Conferência offline e importação selecionada/auditada de feriados simples e férias concluídas inequívocas em cópia de homologação. [Guia](MIGRACAO-CALENDARIO.md). | Calendários contextuais, estados de férias em aberto, regras contratuais e históricos em conflito não são convertidos automaticamente. |
| Entrada no navegador | Sessão de oito horas com cookie protegido, revogação ao sair ou trocar senha, e proteção contra requisições de outro site. Basic explícito e Bearer do Conector separados. [Guia](SESSOES-WEB.md). | Catálogo central de sessões/identidades, MFA, SSO e recuperação de conta externa. |
| Fechamento por seleção | Prévia e fechamento simultâneo de até 25 cartões da empresa, restritos à competência encerrada, sem fechar o lote se algum cartão tiver pendência ou mudar. [Guia](RELATORIOS.md#fechamento-por-seleção). | Fechamento conjunto de banco/folha e regras operacionais de aprovação específicas da empresa. |
| Backup e restauração | Cópia SQLite consistente, verificação de integridade e SHA-256, sem sobrescrita. A prova da imagem verifica recuperação em outro volume privado. [Guia](BACKUP-RESTAURACAO.md). | Calendário de retenção, cópia externa protegida e corte de produção dependem da operação. |

**Arquitetura vigente de integração:** o transporte físico permanece local. O [receptor por estabelecimento](ESTABELECIMENTOS.md) aceita a entrega por HTTPS; o Conector busca comandos limitados de coleta em conexões HTTPS que ele mesmo inicia. Token é por local, sem URL de LAN ou segredo global na nuvem. A descrição de polling do servidor no inventário inicial é histórica e foi substituída por decisão expressa do proprietário.


### Portabilidade do núcleo: evidências mais recentes e lacunas

Referência legada leitora: commit `b62a12f2`. A prova usa casos sintéticos, código
próprio no FastAPI e os mesmos contratos onde há evidência. A tabela registra
equivalência funcional apenas no recorte indicado; itens em aberto não foram
retirados. O conjunto de testes e o SHA do instalador ficam na execução do
Actions da PR, e não se confundem com a compilação anterior.

| Fluxo legado comprovado | Recorte testável nesta revisão | O que não pode ser presumido |
|---|---|---|
| Grade de seis horários e teclado (fase de fechamento do desktop) | [Grade mensal](TRATAMENTO-MARCACOES.md) com setas, Enter, remoção e edição no rascunho, confirmação atômica em lote, versões e marca bruta preservadas; ajuste individual para dia com mais de seis marcações. | Ajustar competência encerrada, reconstruir autoridade da marcação ou substituir o AFD. |
| Carga prevista positiva independente dos pares (`jornada_dias.carga_prevista_minutos` na apuração) | Carga nominal diária opcional para semana fixa diurna; horas trabalhadas e pares originais permanecem separados. Zero/ausência mantém a soma dos horários. [Jornadas](JORNADAS.md). | Não aplicar a parâmetro nominal específico de turno na virada, 12×36 ou regra convencional sem evidência. |
| Jornada atual por vínculo, substituída pelo cadastro seguinte | [Prévia e importação de jornada](MIGRACAO-JORNADA.md) em cópia local: uma grade diurna comprovada e uma vigência futura explícita, com recibo, autoria atual e validação de conflitos. | A origem guarda a jornada atual; não reconstrói automaticamente versões ou vigências antigas por timestamps. Escalas variáveis, perfis contextuais e lotes ambíguos não são transpostos. |
| Apuração por datas ou competência (`apurar_periodo_internal`) | [Horas por período](RELATORIOS.md#horas-por-período) até 62 dias, uma ou mais competências, por pessoa/estado do vínculo, lote paginado, CSV, impressão e igualdade com cartão de origem. | Não gera histórico de saídas de todos os relatórios do desktop, folhas ou integrações de processamento em lote. |
| Retrato mensal JSON e trilha disponível (`fechamentos_mensais`, `audit_logs`) | [Arquivo de fechamentos](MIGRACAO-FECHAMENTOS.md): prévia, importação e verificação em cópias; consulta e downloads separados por empresa/competência e papel, preservando bytes e hashes. | Versões sobrescritas não existem na origem; ela não permite reconstruir alguns atores. HTML histórico por caminho não é lido e não é substituído por documento gerado hoje. |
| Implantação e prova de operação | Dois pacotes offline de PR com o mesmo conteúdo de imagem e perfis distintos, primeiro acesso por navegador, SQLite isolado e MinIO opcional exclusivo de backup. [Pacotes](OFFLINE.md). | Pacote do perfil produção não é release, GHCR publicado nem deploy. Teste hardware, TLS público, restauração de equipe e dados reais exigem bancada e autorização próprias. |

**Pendências com requisito externo:** regras de adicionais e convenções, efeitos
legais do banco e da escala, arquivos oficiais, amostras de hardware/firmware e
uma cópia autorizada do histórico com declarações de aceitação. **Pendências de
produto não substituídas pelos testes:** catálogo amplo de ocorrências e
combinações, políticas configuráveis de vencimento/aprovação, gestão central
de sessões/MFA/SSO, fila genérica de integrações, saídas completas de relatórios
gerados e migração integral de cadastros, vigências, tratamentos e saldos.

O processamento coletivo demonstrado no desktop em `banco_horas_processar_periodo`
tem um recorte web em [Banco por seleção](BANCO-HORAS.md#conciliação-por-seleção)
com prévia, aprovação e recibo por empresa/vínculo. Não replica a exclusão
ampla do original nem grava complemento de folha ou gera sincronização genérica.

### Relatórios gerados

O desktop `b62a12f2:src-tauri/src/commands/reports.rs:94–256` distingue
registro, listagem e download de arquivos já gerados. O [arquivo
operacional web](RELATORIOS.md#relatórios-gerados) reproduz essas ações para os
CSVs mensais verificados, preservando bytes e autoria por empresa. Não
confunde a versão armazenada com nova apuração. Os arquivos antigos residem
fora da base em boa parte dos casos: para reconciliar seu conteúdo, é
necessário o conjunto de bytes originais e o escopo autorizado, não apenas
uma cópia do SQLite. Os formatos fora do recorte permanecem na matriz.

### O que precisa de dados de aceite (não de credenciais)

| Aceite externo | Evidência mínima que resolve a dúvida |
|---|---|
| Paridade de folha, adicional noturno, banco e convenções | Uma competência já encerrada com exemplos anonimizados de semana comum, virada, 12×36, feriado, ausência, hora extra e compensação; cartão/banco/folha produzidos a partir das mesmas entradas e lista das regras aprovadas (inclusive prioridade, arredondamento e vigência). Os números esperados devem ser definidos pelo responsável pelo DP. |
| Arquivos oficiais | Nome e revisão do leiaute que o cliente usa, manual oficial ou do fornecedor e um conjunto estruturalmente idêntico de entrada/saída de referência. Não envie chaves privadas. Com arquivos assinados, combine uma prova separada sem a chave de produção. |
| Equipamento/firmware | Modelo, firmware e modo de conexão; exportações anonimizadas de intervalos conhecidos, incluindo intervalo vazio e reenvio; só depois teste em equipamento de bancada sem coletor concorrente. |
| Relatórios gerados antigos | IDs de `relatorios_gerados`, competência e vínculo empresa/funcionário explícitos, arquivos externos originais selecionados e manifesto de SHA-256. A tabela não traz os bytes de relatórios guardados no disco. |
| Migração histórica abrangente | Backup SQLite consistente e autorizado, saneado de dados desnecessários, junto de arquivos externos que devam ser mantidos; correspondência de empresas/vínculos e um período conferido antes e depois. |
| Integrações ainda usadas | Lista de sistemas consumidores, respectivas versões e contratos de payload/retorno/idempotência que precisam ser preservados. Exemplos fictícios bastam para a primeira comparação. |

Ainda são trabalhos reproduzíveis sem essas amostras: refinar permissões de
tratamento, ampliar tipos operacionais de arquivo de relatórios já gerados e
adicionar diagnósticos de fila simulável. Estas tarefas não devem ser
confundidas com validar folha, firmware ou migração real.

A [separação das permissões operacionais](PERMISSOES-OPERACIONAIS.md) reproduz as
três famílias de gestão demonstradas no catálogo Rust sem adicionar
privilégios por empresa ou estabelecimento. Não reinterpreta o cadastro de
todos os perfis do desktop, não inventa dupla aprovação e não cobre MFA/SSO.
