# Matriz, filiais e recepção de AFD

Cada empresa tem uma Matriz. Em **Configuração → Estabelecimentos**, selecione a empresa, abra a Matriz ou cadastre uma Filial. Cada local mantém seus próprios equipamentos, permissões e credencial de recepção. Não há credencial global nem herança entre locais.

1. Em **Configuração → Equipamentos**, selecione a empresa e a Matriz ou Filial e cadastre o REP. Para recepção automática, informe o UUID do mesmo equipamento no Conector local.
2. De volta a **Estabelecimentos**, abra o local e escolha **Gerar token de recepção**. O valor novo é exibido uma vez, mascarado por padrão. Transfira-o por canal seguro e feche a exibição. O Gestor não mostra novamente o token já emitido.
3. Configure um remetente local compatível com o endpoint HTTPS público exibido. A credencial vai em `Authorization: Bearer <token>`, nunca na URL. A versão instalada do Conector precisa suportar essa entrega. O fluxo é HTTPS de saída, sem portas de entrada no local.
4. **Renovar** substitui imediatamente a credencial anterior. Atualize o remetente local com a nova. **Revogar** bloqueia futuros envios dessa credencial, sem apagar AFDs. Sem token, a importação manual do AFD continua disponível para operadores autorizados.

Os vínculos operacionais são concedidos por estabelecimento: **Leitor** consulta; **Operador** também pode importar e tratar AFD. A guia **Acessos da empresa** controla pessoas, cartões e relatórios da empresa inteira, não concede acesso aos equipamentos das filiais. O seletor operacional mostra somente locais autorizados e os equipamentos do local selecionado.
