# IA01 · Controle documental do EduOrienta MT

Catálogo interno de curadoria em CSV UTF-8 com cabeçalho e delimitador vírgula. Referência de escopo CTX01, §§ 1, 3, 5, 6 e 11, integrada à release pelo PR #35 em 7ef91b9 com o mesmo conteúdo de 8e6678a. A API01 já está disponível na release pelo PR #38. O catálogo mantém metadados próprios e requer conversão explícita para os contratos JSON da API. A demonstração SED10 trata de matrícula 2027 e o conjunto liberado começa vazio.

A QA01 usa ponto e vírgula e BOM nos CSVs de apoio e um verificador próprio em `tests/qa01/`. Os leitores são independentes: cada conjunto conserva sua convenção documentada. A suíte compartilhada usa `python -m unittest discover -s tests`; a QA01 exige ainda `python tests/qa01/validar_offline.py`. Os CSVs não são payloads da API.

## Correspondência com a API01

Antes da futura indexação, converter cada fonte elegível para `FonteV1` (contratos 1.0.0): ID, título, órgão, URL e versão preservam a proveniência; `status_autorizacao` corresponde a `estado`; `data_coleta` deve ser convertida para `data_acesso` ISO válida. O ano letivo precisa ser inteiro ou `null` quando inaplicável. `PENDENTE` não vira um valor presumido: bloqueia a conversão quando faltar informação obrigatória. `NA` só corresponde a `null` quando o contrato e o contexto permitem. O localizador é específico do trecho recuperado e não pode ser inventado a partir do título.

Hash, caminho local, responsáveis, justificativas e conflitos continuam no catálogo interno, sem injetar campos extras em `FonteV1`. O contrato público não substitui a autorização nem as verificações do validador. A F03 foi aprovada para o calendário de SED10 no ciclo de 2027. A F02 aguarda validação da recuperação conjunta com a F03.

## Reprodução a partir da raiz

Usar Python 3.12. Os testes e a validação estrutural rodam com os CSVs versionados. Para a conferência integral, solicitar ao responsável pelo acervo a cópia controlada de `Acervo_SED10_2027_com_F03.zip`. A equipe ainda precisa definir o local de guarda e o canal de acesso. Manter o pacote fora do Git.

O SHA-256 esperado é `3e09ba8fa053834d411c9b5b7e731e5458fe097e3c5c3262a38dc350b803693a`. Conferir com `sha256sum` e usar o caminho recebido no argumento posicional, entre aspas quando houver espaços.

Em 17/12/2026, os membros do pacote inicial de SHA-256 `c8c7438b3bf13cca5ead202cc2e4b6b1180110deb068b4b392c72f0d91420ae6` foram preservados byte a byte. A versão atual acrescenta a captura textual da F03, limitada aos parágrafos sobre solicitação e confirmação. A página oficial está vinculada em R092.

~~~bash
python3 -B -m unittest -v
python3 -B scripts/validar_acervo.py --estrutural
sha256sum "../materiais/Acervo_SED10_2027_com_F03.zip"
python3 -B scripts/validar_acervo.py "../materiais/Acervo_SED10_2027_com_F03.zip" --servico SED10 --ciclo 2027
~~~

A suíte inclui fixtures sintéticas e a execução da CLI sobre o acervo real em modo estrutural. Esse modo valida cabeçalhos, metadados, estados, relações, URLs, sintaxe dos localizadores e suas origens no manifesto. O relatório estrutural deixa a contagem de arquivos do ZIP e de duplicatas como `null` e a lista de elegíveis vazia.

A validação integral confere o SHA-256 do pacote, os membros, os hashes e tamanhos e a cobertura das URLs nas duas direções. Cada localizador da tabela de referências deve conter a URL e cada URL extraída das pesquisas deve estar coberta por uma fonte principal ou pelo localizador correspondente em uma referência. A normalização considera caixa do esquema e domínio, portas padrão e o parâmetro `utm_source`. HTTP e HTTPS ficam distintos. A saída 1 indica falha e bloqueia todo o lote. A saída 0 indica que as verificações do modo escolhido passaram. Para renovar a evidência real, redirecionar o comando com o ZIP para `evidencias/IA01/resultado_validacao.json` e revisar o diff.

Uma nova impressão de página pode mudar conteúdo, metadados, fontes ou renderização e gerar outro hash, mesmo com a mesma URL. Registrar a nova captura como uma cópia distinta e preservar a do pacote original.

## Linhagem e limites

- manifesto_arquivos.csv substitui o MANIFESTO.csv indisponível do pacote organizado. Cada caminho é um membro do ZIP externo, sem renomeação. Nome, bytes, extensão e SHA-256 referem-se ao conteúdo descompactado. Os 15 arquivos originais e o recorte F03 constam do manifesto. Nenhuma duplicata exata. Hash diferente não demonstra edição diferente. Registrar relações por ID e comparar texto, ato e data antes de distinguir versões.
- X01 preserva o Excel. Na inspeção via XML, as linhas 4–18 de Consulta rápida (A–D) coincidiram com Inventário completo (A, B, J, K). Usar a segunda aba A–L para ID, título, órgão, tipo, formato de origem, publicação, coleta declarada, versão, vigência, serviços, observações e URL. A coleta de 09/12/2026 vem do Excel. Datas documentais em DD/MM/AAAA ou ressalva original. Campo vazio significa sem informação, NA indica inaplicável e PENDENTE exige confirmação. Listas usam |. Uma linha por ID, com uma versão por revisão do acervo. Preservar revisões anteriores no histórico do projeto.
- inventario_fontes.csv mantém F01–F15. LOCAL aponta ao membro exato em arquivo_local. F02, F04 e F10 são capturas PDF de HTML. Assinaturas de F02 e F06 vêm dos fechos dos arts. 55 e 39. F11 p. 1 nota simples confirma publicação em 09/04/2025 no DOU seção 1 p. 16. As notas seguintes ampliam a ressalva do Excel. Conferir a p. 2 de F02 também com pdftotext -raw, pois o layout sobrepõe trechos.
- `tipo_copia` descreve a cópia controlada. `PDF_ORIGINAL` indica identidade de bytes com o PDF obtido do canal institucional, confirmada em F07 e F11. `CAPTURA_HTML_PDF` identifica uma página de origem HTML impressa em PDF. `REIMPRESSAO` identifica uma segunda renderização de um PDF, como F06 (IA01:C09). `COPIA_DERIVADA` cobre outras transformações documentadas. `SOMENTE_LINK` indica ausência de arquivo e `NAO_CONFIRMADO` exige revisão antes da aprovação. O hash da fonte sempre identifica os bytes da cópia local. Para F06, IA01:C09 registra separadamente o hash recalculado do PDF obtido do portal pela auditoria.
- F01, F03, F05, F08, F09 e F12–F15 estão só em LINK. Não têm hash documental. F15 está fora do escopo. F06 é histórica de 2026. F07 merece tratamento histórico até revisão. F10 apresenta o catálogo, sem dados estruturados de escolas. Uma futura BASE requer edição, dicionário e cobertura confirmados. Nenhum anexo particular foi identificado. Não incluir dados pessoais ou anexos no diretório ou no pacote.
- P01–P07 são pesquisas e sínteses acadêmicas da equipe. M01 guarda um apontamento de ouvidoria. Servem à descoberta e ficam fora das fontes oficiais. Os IDs internos das pesquisas têm significado local. `referencias.csv` reúne URLs adicionais dos Markdown por origem@linha, com contagem desde 1. A leitura remove delimitadores externos do Markdown e o parâmetro `utm_source`, e a lista exclui coincidências de URL com o inventário.
- A triagem usa `tipo` para distinguir atos, editais, procedimentos, serviços, comunicados, bases referenciadas, páginas de apresentação de bases, portais e material de contexto. `orgao` expressa a atribuição preliminar pelo material ou portal citado. Usar `PENDENTE` quando não houver atribuição suficiente. Priorizar os atos, os editais e os procedimentos aplicáveis antes de triar portais gerais e notícias de contexto.
- `fonte_relacionada` aponta, quando preenchida, a uma fonte existente do inventário. R037, R043, R077, R083, R091 e R092 registram endereços que aparentam remeter a documentos ou páginas já catalogados. Esses vínculos aguardam confirmação de equivalência, edição e vigência. R036 e R047 podem apontar ao mesmo edital e R049 descreve o ciclo de 2026. Para um novo documento coletado, cadastrar uma fonte F com metadados completos e vinculá-la à referência R.
- Preservar os IDs ao revisar o CSV. A ocorrência `P07@20` passou de R032, retirada por erro de extração, para R031. Deixar R032 sem reutilização. Manter as relações, os localizadores e o histórico de conflitos coerentes ao alterar os dados. O validador verifica os registros e suas relações sem exigir uma lista fixa de referências ou conflitos. Conferir a cobertura do Excel e a preservação do histórico na revisão do diff.
- Os IDs de conflitos e lacunas em `conflitos_fontes.csv` pertencem à IA01. Em citações cruzadas, qualificar IDs como `IA01:L01` e `CTX01:L01`. IA01:L01 trata do dataset escolar ausente. CTX01:L01 trata do público descrito no enunciado.
- `conflitos_fontes.csv` registra evidência local e lacunas. Consultar IA01:C02, IA01:C03, IA01:C06 e IA01:C08 antes de orientar a partir de F02. F04 informa contexto para SED10, mas o mapeamento do Excel limita a fonte a SED01–02. Confirmar a ampliação com CTX01. F05 depende da interface vigente. F08–09 e F13 não comprovam procedimentos locais. F12 carece de redação consolidada. Não inferir vagas, prazos, requisitos ou atos escolares. A conferência dos binários do portal abrange as cópias preservadas pela auditoria. A vigência normativa externa continua sujeita a conferência.

## Revisão humana

1. O curador designado confere proveniência, circulação permitida, integridade, edição identificável, datas, alcance por serviço e ciclo. Inspeciona conteúdo e privacidade manualmente. O validador verifica a plausibilidade estrutural do responsável. Identificadores funcionais e nomes são aceitos, enquanto nomes de scripts, URLs e marcadores evidentemente automatizados são rejeitados. A confirmação da identidade e a inspeção de dados pessoais cabem à revisão humana.
2. Registrar divergências com página ou seção. ABERTO com impeditivo SIM bloqueia a fonte inteira. Para resolver, registrar evidência e decisão em tratamento e mudar para RESOLVIDO sem apagar a ocorrência. Manter pendente enquanto faltar comprovação.
3. Somente após revisão, o curador registra APROVADO, identificador funcional em responsavel_autorizacao, data_autorizacao ISO AAAA-MM-DD e justificativa_autorizacao com fundamento e limites. Solicitar revisão de outro integrante. Essa permissão interna não representa homologação da SEDUC nem homologação do software na release.
4. Manter PENDENTE_VALIDACAO para candidatas, HISTORICO para consulta passada, RESTRITO para acesso limitado e EXCLUIDO para retirada. Apenas APROVADO pode passar. Links, pesquisas, apontamentos, anexos, classes históricas, apresentação e material fora do escopo ficam excluídos. Exigir correspondência com manifesto e hash, ciclo igual ou NA aplicável, serviço listado ou Todos, versão e ausência de impedimento.
5. Ao mudar bytes, edição, alcance ou vigência, suspender aprovação, preservar o registro anterior e reiniciar a revisão. Para novo pacote, revisar externamente todos os membros, recalcular manifesto e atualizar a âncora ZIP_SHA em alteração revisada. Atualizar testes e evidências. Nunca substituir o pacote inicial silenciosamente.

### Datas, decisões anteriores e vigência

A data de autorização usa `AAAA-MM-DD`. Na aprovação, a data de coleta precisa ser válida em `DD/MM/AAAA` ou `AAAA-MM-DD`. A autorização pode ocorrer no dia da coleta e até a data local de execução, inclusive. Candidatas pendentes podem ter data de coleta por confirmar.

Os três campos de decisão do inventário representam uma autorização ativa e ficam vazios nos demais estados. Antes de restringir ou retirar uma fonte, preservar a decisão anterior no histórico de revisão. O esquema atual carece de um campo próprio para registrar uma decisão histórica.

Uma indicação de revogação da própria fonte, inclusive parcial ou de alcance incerto, bloqueia a aprovação até esclarecer a vigência e o ciclo aplicáveis. Uma afirmação clara de que o ato revoga outro, como “Revoga a Portaria nº 755/2025”, pode coexistir com a vigência do próprio ato. Quando a redação for ambígua, o curador deve documentar o alcance no registro de conflitos e esclarecer o campo de vigência com base na evidência.
