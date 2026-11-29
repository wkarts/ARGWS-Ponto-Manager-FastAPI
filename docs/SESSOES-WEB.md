# Entrada e sessão no navegador

No navegador, abra o endereço normal do Ponto Manager. Se ainda não existe conta, o sistema leva ao instalador **Primeiro acesso**. Depois de criar o administrador, a página de entrada pede o usuário e a senha cadastrados. **Sair** revoga a sessão atual no servidor. A senha não vai para URL e não é armazenada no navegador pela aplicação.

A sessão dura até oito horas desde a entrada. A aplicação não grava o token de sessão em JavaScript, storage local ou banco em claro: o navegador recebe um cookie opaco protegido pelo navegador e o SQLite guarda só a impressão SHA-256. O cookie usa os atributos `Secure`, `HttpOnly`, `SameSite=Strict` e prefixo `__Host-`. Trocar uma senha no gestor ou via CLI revoga todas as sessões da conta. A consulta de permissões de empresa/estabelecimento continua nas mesmas rotas, sem ampliação do perfil por usar sessão.

## Uso em VPS e bancada

- HTTPS na origem pública. O Uvicorn deve estar atrás do proxy confiável; mantenha a instância HTTP interna inacessível da internet e confie somente no IP real do proxy ao processar os cabeçalhos de encaminhamento.
- Em bancada, o formulário é admitido em endereços locais (`localhost`, `127.0.0.1` ou `::1`). O cookie continua `Secure`. Em navegador que não suporta cookies seguros na origem HTTP local, use HTTPS também em bancada.
- Guarde backups do SQLite com acesso restrito. O formulário limita tentativas por cliente e por combinação cliente/conta, durante cinco minutos, sem confirmar se a conta existe. Configure limitação no proxy também para clientes antigos HTTP Basic e volume de requests. Não coloque cabeçalhos de autorização, cookies ou corpos de login em logs.
- APIs compatíveis continuam aceitando `Authorization: Basic ...` explícito para clientes autenticados. Use HTTPS para essas credenciais. Um cabeçalho explícito nunca herda os direitos de um cookie presente. O Conector segue em rotas separadas e precisa do seu Bearer de estabelecimento; sessão do navegador não o autentica.
- A interface usa `GET /api/v1/auth/session` para obter somente um valor de proteção CSRF e adicioná-lo em `X-CSRF-Token` às operações de escrita. O servidor confirma a origem exata se `Origin` estiver presente. Em fetch do navegador sem esse cabeçalho, exige `Sec-Fetch-Site: same-origin`. Em ambos os casos, requer token CSRF; uma origem diferente ou `same-site` não basta. O próprio login exige `Origin` e prova de formulário antes de validar a senha.
- O logout só encerra a sessão do navegador. Uso direto de credenciais Basic é delegado ao cliente, não tem sessão de servidor para invalidar ao sair.

Não inclui SSO, MFA, recuperação por e-mail, gestão externa de identidades ou autorização de migração/produção.
