# Painel de operação

O painel exige acesso explícito a toda a empresa. Uma credencial de estabelecimento não vê totais interfiliais, relatórios, colaboradores, organização ou exportação REP; continua operando marcações, AFD e histórico dos equipamentos autorizados no estabelecimento. Acesso à empresa e permissão operacional de equipamentos são independentes; os vínculos devem ser concedidos conforme a responsabilidade.

O resumo agrega marcações pela data local gravada pelo aparelho, recebimentos de AFD e histórico de solicitações legadas por data UTC. O filtro padrão são os últimos sete dias UTC e o recorte permite até 62 dias. Não inclui nomes de empregados, CPF/PIS, NSRs, tokens, diagnósticos ou nomes de arquivo.

**Recebimento por estabelecimento** contabiliza estabelecimentos com token de recebimento habilitado e mostra a última entrega autenticada pelo agente local, fora do filtro de datas. Um token habilitado não equivale a agente/relógio online. Uma entrega registrada prova somente que aquele envio chegou. Arquivos por upload não contam como entrega do agente; recebimentos antigos marcados como “Conector” permanecem visíveis no histórico de AFD, não como confirmação de uma entrega pelo protocolo novo.

O FastAPI não consulta agente local, relógio ou rede de filial. Coletas antigas são apenas histórico e não significam que haja fila, programação ou telemetria em andamento. Confira a configuração e operação do Conector em cada estabelecimento.
