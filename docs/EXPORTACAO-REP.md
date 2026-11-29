# Exportação TXT para REP

Em **Exportação para REP**, escolha a empresa na barra superior. Operadores e administradores autorizados podem cadastrar os dados e gerar os arquivos; perfis de consulta não acessam esses dados pessoais.

1. Salve documento, município e UF da empresa. O arquivo usa o código interno e o nome já cadastrados.
2. Cadastre CPF, PIS e matrícula de cada colaborador a exportar e marque **Incluir nos arquivos REP**. O vínculo precisa estar vigente na data de referência (admissão e último dia são inclusivos). Nada é preenchido a partir do identificador AFD. Henry exige matrícula numérica explícita e não leva PIS; os demais leiautes exigem PIS informado. O sistema valida formato, não titularidade.
3. Escolha Henry, Evo, Blue, Dimep ou Genérico e baixe separadamente o TXT da empresa e o TXT de colaboradores. Confira a contagem antes do download. O histórico registra autor, data, leiaute, tipo, contagem e data de referência, sem guardar o conteúdo do arquivo.

## O que foi validado

Comparado com o gerador do desktop, em uma revisão fixa: UTF-8 sem BOM, extensão TXT, nomes de arquivo, ordem por nome, separadores, campos e quebras. Empresa usa uma linha sem quebra final. Henry tem dois LF iniciais e CRLF entre colaboradores; os demais layouts usam o cabeçalho da empresa e CRLF entre registros. Nenhum arquivo de colaboradores termina com CRLF. O nome legado `rep_colaboraador.txt` foi preservado para Henry.

A geração rejeita controle/quebra de linha em campos; substitui por espaço somente o delimitador que o legado trata em nomes. Bloqueia exportação vazia, CPF ou matrícula duplicada e cadastro incompleto, em vez de emitir dados implícitos. Cadastros não confirmados e vínculos fora da referência não são exportados.

**Não é homologação de fabricante.** Os perfis são os leiautes que o desktop emitia, inclusive os rótulos Evo, Blue e Genérico, não documentação de importação de nenhum fabricante. Não há comunicação com equipamento, envio via Conector, confirmação de importação nem validação em hardware/firmware. Confirme o manual do modelo e homologue em bancada antes de usar. CPF e PIS são gravados no banco local do Ponto Manager, não nos logs de geração. Restrinja acesso ao volume e aos backups, e sirva o Gestor somente em HTTPS. Os arquivos baixados contêm dados pessoais; mantenha-os em local autorizado.
