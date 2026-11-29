# Recepção HTTPS do Conector Local

Este servidor recebe dados, não acessa o endereço do Conector Local ou do REP. Nada do cadastro de recepção configura um endereço de saída da VPS. O token é emitido por estabelecimento no Ponto Manager. Envie exclusivamente em `Authorization: Bearer <token>`, nunca na URL, corpo, exemplos versionados ou logs. O REP deve estar previamente cadastrado naquele estabelecimento com o mesmo UUID usado no Conector. A autenticação HTTP Basic do navegador não serve nestas rotas.

Use TLS na origem pública. Se houver Nginx, Caddy ou outro terminador TLS, preserve o acesso ao backend apenas na rede interna/porta local e use o suporte confiável a proxy de Uvicorn, restrito ao IP do proxy real. Não confie globalmente em cabeçalhos fornecidos pelo cliente. O receptor exige que o ambiente ASGI indique HTTPS; adicionar `X-Forwarded-Proto` diretamente a uma requisição HTTP ao servidor não a autoriza. Configure o limite de corpo do proxy para comportar a codificação Base64 (por exemplo 12 MiB) e não registre cabeçalhos de autorização ou corpos.

## `POST /api/v1/ponto-manager/conector/afd`

Use `application/json` com `Content-Length`, sem codificação de transferência em chunks. Envie somente:

- `delivery_id`: UUID estável desta entrega. Preserve ao repetir após erro de rede ou perda do ACK.
- `rep_id`: UUID público do cadastro do REP no Conector, pareado no estabelecimento do token.
- `filename`: nome simples do arquivo, sem caminho, até 140 caracteres.
- `content_b64`: Base64 padrão RFC 4648 dos bytes enviados. Limite de 8 MiB decodificados.
- `sha256`: hash SHA-256 em 64 caracteres hexadecimais minúsculos, calculado **sobre os bytes antes de codificar**, não sobre a string Base64.

O Ponto Manager responde 201 com `{delivery_id,sha256,status:"accepted"}` apenas depois da transação: bytes do Conector, registros, checkpoint e trilha de recepção estão persistidos. Exata reentrega do mesmo UUID, REP, nome e conteúdo no mesmo estabelecimento retorna 200 com `status:"duplicate"`, sem novo recibo. Outra carga com o mesmo UUID retorna 409. Códigos 401/403 indicam token inválido, HTTPS obrigatório ou ausência de vínculo; 422 indica payload/arquivo incompatível, incluindo lacuna de NSR. Não pule uma lacuna. Se o primeiro AFD disponível não começa no NSR esperado (por retenção do REP, por exemplo), obtenha histórico ou organize um baseline supervisionado; não há aceitação automática de perda histórica. 503 temporário indica retentar a **mesma** entrega.

O hash identifica a cópia entregue pelo Conector. A trilha marca `normalized_connector`; não comprova bytes originais/assinados pelo equipamento. Um envio manual arquiva seus bytes recebidos separadamente por comprovante de origem, não avança o checkpoint da coleta e não substitui essa trilha.

## Estado e presença reportada

- `GET /api/v1/ponto-manager/conector/state?rep_id=<uuid>` retorna `{rep_id,state:{last_nsr,next_nsr}}` apenas do REP pareado. Use para retomar a entrega no ponto persistido. Não enumera dispositivos.
- `POST /api/v1/ponto-manager/conector/status`, JSON `{rep_id,state}` com estado `online` ou `offline`, registra a última declaração recebida. Não modifica o cursor, não envia/valida AFD e não comprova que o equipamento está conectado neste instante. Sem marcas e falha funcional de uma coleta pertencem à conclusão do comando correspondente, não a estes estados.

As rotas foram testadas com dados sintéticos locais. Isso não instala, modifica ou homologa o binário do Conector Local, nem comprova comunicação com relógio físico.
