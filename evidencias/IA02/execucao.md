# IA02 · Correções da auditoria de 13/12/2026

As correções foram executadas com a branch `feat/11-ia02-extracao-pdf-ocr` em `6eeb2df`. A execução usou o WSL, `.venv` com Python 3.12.3, Tesseract 5.3.4 com `por`, `eng` e `osd`, e Pillow 12.3.0. O ambiente virtual passou em `pip check`. A integração com `origin/release` em `48d73fc` está registrada na seção “Integração com a release”.

## Reprodução e correções

| NC | Comportamento anterior | Correção e verificação |
|---|---|---|
| NC-01 | O fluxo da F07 p. 7 retomava a região Missão depois de já iniciar Visão por causa da ordenação global de linhas. | Agrupamento por caixa de região e sequência interna do motor. O teste sintético usa painéis de alturas diferentes, com texto antes e depois. O teste real confirmou Missão, Visão, Negócio e Valores, cada um em sequência contígua. |
| NC-02 | O telefone institucional da F07 p. 26 estava no bruto e fora da grade, mas sumia no tratado. O filtro suprimia toda palavra dentro da caixa da tabela. | Bloco `p26-t1-fora1`, vinculado à tabela, recupera no tratado a leitura com caixa aproximada `[479, 181, 540, 191]` e estado `a_confirmar`. O diagnóstico aponta para o bloco. Os testes cobrem grade aberta, bordas duplas e ausência de duplicação dos valores associados. |
| NC-03 | A limpeza de cookies dependia de uma faixa horizontal e o cronograma dependia do literal de uma data. | O perfil da F10 verifica assinaturas das sequências efetivas do aviso e alerta quando a página perde todo o texto. O cronograma usa geometria das bordas, sem data como gatilho. Os testes mantêm conteúdo adjacente ao aviso e verificam a grade sem texto-âncora. Os perfis de F02, F06 e F10 continuam restritos aos hashes conferidos. |
| NC-05 | O cenário temporário da auditoria registrou que um resultado com `inspecao=false` e `autorizado_ia01=false` foi gravado em `autorizado/`. | A persistência exige combinação coerente, versão, hash e identidade conformes, comprovante operacional efêmero e elegibilidade vigente da IA01. Passa a fonte sintética legitimamente autorizada. São recusados chamada direta, troca de modo, hash ou versão, revogação posterior, redirecionamento e promoção de inspeção. A CLI relata recusa por documento e continua o lote. |
| NC-06 | Na F06 p. 4, a nova linha interna de uma célula se tornava uma nova linha do fluxo de tabela. | Cada linha de texto corresponde a uma linha da grade. A representação usa espaço para quebras internas e conserva os valores no JSON. O teste multicelular e as inspeções de F06 p. 4 e F07 p. 26 cobrem o caso. |
| NC-07 | F07 p. 7 e p. 8 exibiam 9 e 13 marcadores genéricos de ilegibilidade. A evidência dizia que os rótulos ausentes estavam marcados. | Tentativas brutas preservadas. Linhas com sinal insuficiente saem do fluxo principal e cada região incompleta produz um aviso e diagnóstico espacial. F07 p. 7 tem quatro avisos por região e p. 8 tem um. A saída distingue ausência de leitura, falha técnica e texto reconhecido a confirmar. |
| NC-09 | A execução sintética removeu a leitura de permissão diante da leitura nativa que continha negação. | Deduplicação exige igualdade de tokens relevantes e proximidade. Preserva diferenças de negação, números, valores, datas e termos adicionais. Registra o texto nativo correspondente, a caixa, o escore e as diferenças. A capa da F07 continua com dois descartes legítimos. |
| NC-10 | O roteiro da auditoria aceitou um campo em caixa inexistente e associou um PDF falho a outro hash com o mesmo ID. | O adaptador confere versão, vínculo declarado, hash observado quando disponível, integridade final, página, elemento, método e caixa. Os testes cobrem referência válida e rejeições. Sem hash calculável, o erro vincula-se aos metadados declarados e explicita a limitação. |
| NC-17 | Regressão da NC-07 apontada na auditoria de regressão. O limiar único de sinal retirava do tratado linhas lidas, 11 na F07 p. 7 e 3 na p. 8. O aviso ficava no fim da região e unia trechos, como na Visão: “Ser Instituição de / proficiente oté 2026.”. | Classificação de linha em `reconhecivel`, `incerta`, `ilegivel` e `ruido`, sem dicionário e sem correção. Lacuna posicional por sequência de linhas ilegíveis, com caixa, linhas de origem e diagnóstico próprio. Detalhes na seção seguinte. |
| NC-13 | A primeira execução de `tests.ia02_acervo` escolheu artefatos antigos por mtime. Seis testes passaram e dois falharam nessa execução. | A suíte cria um diretório inédito, processa os seis documentos e confere somente os caminhos retornados na própria execução. Um teste oferece artefato antigo com mtime futuro e confirma que ele é ignorado. |

Os roteiros temporários de governança e API foram lidos antes da reprodução. A versão 2 distinguiu os artefatos das correções acima. A versão 3 distingue os artefatos da correção da NC-17.

## Correção da NC-17

**Reprodução.** Os blocos OCR dos artefatos anteriores foram reclassificados fora do repositório. Na F07 p. 7, 20 linhas das tentativas escolhidas estavam como ilegíveis; na p. 8, 16. Entre elas havia leituras com conteúdo, como “referência neciondal”, “em aprendizagem”, “na sociedade.” e “Respeito à Diversidade - gr ontir o”.

**Causa.** Em `ocr.py`, uma linha só entrava no tratado se metade das palavras tivesse confiança mínima de 45. Palavras bem formadas com confiança baixa, frequentes em painéis com fundo, eram tratadas como ruído. Em `pdf.py`, o aviso de cada região era um bloco com a caixa da região inteira, ordenado no fim dela.

**Correção.**
- `qualidade_linha_ocr` mantém a regra anterior como `reconhecivel`. Acrescenta `incerta` para linhas sustentadas pela forma das palavras, com no mínimo quatro letras, vogal e consoante, sem repetição tripla e confiança mínima de 20, ou de números com dois dígitos e confiança mínima de 30. Também é `incerta` a linha com duas palavras de confiança alta ou uma expressão curta isolada de confiança alta.
- Fragmentos de até dois caracteres sem dígitos são `ruido`. Uma linha com dígito nunca é ruído.
- Linhas reconhecíveis e incertas entram no tratado como `a_confirmar`, apenas com a normalização existente. Linhas incertas recebem a transformação `leitura_ocr_incerta`, e a região emite alerta de linhas incertas.
- Cada sequência de linhas ilegíveis gera `[OCR rX: trecho ilegível]` na posição dela. A caixa envolve as linhas de origem, que ficam em `transformacoes` (`linha_ocr:<id>`), e o diagnóstico aponta o bloco da lacuna. O ruído não interrompe a sequência e não gera lacuna.
- Região sem linha a posicionar mantém o aviso por região. Só uma linha `reconhecivel` dispensa a tentativa alternativa, o que preserva as 16 tentativas.
- O campo interno `Bloco.qualidade_ocr` registra a classe. Contratos v1 inalterados.

**Linhas recuperadas como `a_confirmar`.**
- F07 p. 7 (11): Visão “referência neciondal” e “em aprendizagem”; Missão “ecuidade, visando a”, “inserção crtico e” e “na sociedade.”; Negócio “Aprendizagem &”; Valores “politicas educacionais;”, “Respeito à Diversidade - gr ontir o”, “escecificidodas;”, “iqueldade de oportunidades;” e “Ética - ser isal é missões institudiondi”.
- F07 p. 8 (4): “Instrtucsonal”, “de”, “Admanistrativa” e “da Imtormação”.

A Visão passou a “Ser Instituição de / referência neciondal / em aprendizagem / proficiente oté 2026.”. Os erros de grafia do motor foram mantidos.

**Lacunas mantidas na posição.**
- F07 p. 7 (5): duas no Missão, antes do título (“a ne”, “VERA À”) e entre “na sociedade.” e o selo (“DIE”, “seS A”); uma no selo do Negócio (“EEE |MATO GROSSO”); duas nos Valores, depois de “tuendo com honestidade, moralidade” (“e probiciase:”) e depois de “Inovação - acir com criatividode &” (“competência.”, lida com confiança 0).
- F07 p. 8 (3): depois de “Instrtucsonal” (“| “organic””), depois de “Aprendizagem” (“DO si”) e no fim do diagrama (“—+4”, mantido como lacuna por conter dígito).

As leituras entre parênteses permanecem só no bruto. Planejamento, Desenvolvimento Organizacional, Gestão de Convênios, Orçamentária e de Qualidade continuam ausentes do bruto da p. 8 e não foram inventados.

**Testes novos.** `TestQualidadeLinhaOCR` cobre:
- linha legível com confiança baixa, expressão curta, erro de OCR com conteúdo reconhecível, rótulo de confiança alta seguido de leitura ruim, número curto, sigla, linha ilegível, dígito ilegível e ruído;
- lacuna entre duas linhas e no fim da região, sem união de frases, com caixa, linhas de origem e diagnóstico por lacuna;
- números e datas `a_confirmar` sem ajuste;
- região só com ruído;
- deduplicação estrita de linha incerta diante de negação.

O teste da NC-07 passou a esperar a lacuna posicional. `tests.ia02_acervo` verifica as linhas recuperadas, a sequência da Visão, o vínculo entre lacuna, linhas e diagnóstico e o estado `a_confirmar` de todo OCR exibido.

## Regressão

| Execução | Resultado |
|---|---|
| Descoberta inicial com OCR obrigatório | 173 aprovados. Zero falhas e zero skips. |
| Suíte específica IA02 | 36 aprovados. |
| Descoberta final com OCR obrigatório | 191 aprovados, incluindo 18 regressões novas. Zero falhas e zero skips. |
| Descoberta após a NC-17, com OCR obrigatório | 196 aprovados: os 191 anteriores, com um teste da NC-07 ajustado à lacuna posicional, e 5 novos. Zero falhas e zero skips. |
| Suíte específica IA02 após a NC-17 | 41 aprovados, incluídos nos 196. |
| Institucional com artefatos gerados na execução | 8 aprovados, com artefatos v3 de diretório inédito. Zero falhas e zero skips. |
| OCR obrigatório sem executável e sem `por` | Em cada simulação, 5 falhas esperadas e saída 1. |
| IA01 isolada / QA01 offline | 53 / 6 aprovados. |
| Pip check, verificação do repositório e exportação v1 | Aprovados. 43 arquivos Python e 13 contratos v1 conferidos. |
| IA01 estrutural | 15 fontes, zero erros, zero autorizações e zero elegíveis. |

~~~bash
export OMP_THREAD_LIMIT=1 EDUORIENTA_EXIGIR_OCR=1 EDUORIENTA_APP_ENV=homologacao
.venv/bin/python -B -m unittest discover -v
.venv/bin/python -B -m unittest tests.test_extracao_pdf tests.test_ia02_regressoes -q
IA02_RESULTADOS="data/ia02/ensaio-$(date +%Y%m%d-%H%M%S)" \
  .venv/bin/python -B -m unittest tests.ia02_acervo -v
.venv/bin/python -B -m unittest tests.test_acervo -q
.venv/bin/python -m pip check
.venv/bin/python -B scripts/check_repository.py
.venv/bin/python -B scripts/export_contracts.py --check
.venv/bin/python -B tests/qa01/validar_offline.py
.venv/bin/python -B scripts/validar_acervo.py --estrutural
~~~

Os três testes de OCR real usam QA-ENT-04, QA-ENT-09 e um PDF sintético misto. As falhas de timeout, renderização e página são simuladas separadamente.

## Inspeção dos originais

O ZIP controlado manteve o SHA-256 `c8c7438b3bf13cca5ead202cc2e4b6b1180110deb068b4b392c72f0d91420ae6` antes e depois da execução. Os seis PDFs conferiram com a IA01 e mantiveram os hashes depois da leitura. Foram processadas **82 páginas**, com 77 textuais e 5 mistas. O estado mudou de 81 concluídas e 1 parcial para 77 concluídas e 5 parciais nas correções da auditoria, e para **78 concluídas e 4 parciais** após a NC-17. O OCR manteve **16 tentativas em 12 regiões**. Os diagnósticos de leitura OCR incompleta passaram de 8, um por região, para **10**, um por lacuna posicionada ou região sem linha a posicionar. Há um de tabela inconsistente. Uma execução independente fora do repositório produziu artefatos idênticos aos da suíte institucional, salvo identificador e horários da execução. Texto bruto, tabelas e blocos nativos de todas as páginas ficaram iguais à versão 2. Só a ordem de exibição mudou nas páginas com OCR. Nenhuma fonte foi autorizada ou encaminhada para indexação.

| Fonte | Resultado e limitação |
|---|---|
| F02 pp. 9–10 | O fluxo normativo e o registro da barra foram preservados. A geometria mantém as duas linhas da continuação do cronograma e associa 18/12/2026 a 08/01/2027 à matrícula presencial, e 01/02/2027 ao início do ano. O perfil atua somente no PDF conferido. |
| F04 pp. 1–2 | A p. 1 passou a concluída. A única linha sem leitura do logotipo era “Le”, com confiança 12, agora classificada como ruído e preservada no bruto. As demais linhas do logotipo seguem a confirmar. A p. 2 continua parcial, com um aviso para cada uma das duas regiões sem linha a posicionar. O texto nativo permaneceu disponível. |
| F06 pp. 1–4 | A ordem das quatro páginas em duas colunas foi preservada. A renderização das tabelas mantém as quebras internas dentro da linha da grade. |
| F07 p. 1 | Dois descartes de duplicatas legítimas e nenhum marcador de ilegibilidade no fluxo tratado da capa. O bruto permanece disponível. |
| F07 p. 7 | Missão, Visão, Negócio e Valores formam unidades contínuas, na ordem r2, r1, r3 e r4. Visão completa e a confirmar. Missão, Negócio e Valores mantêm cinco lacunas posicionadas, e a página continua parcial. O OCR permanece a confirmar, inclusive para o ano. |
| F07 p. 8 | Cadeia de Valor e Macroprocessos constam do OCR. Planejamento, Desenvolvimento Organizacional, Gestão de Convênios, Orçamentária e de Qualidade não foram encontrados como expressões no bruto das tentativas. Quatro rótulos voltaram ao tratado como a confirmar e três lacunas ficaram posicionadas. Elas não identificam as palavras ausentes. |
| F07 pp. 11 e 26 | A p. 11 mantém a conferência espacial. Na p. 26 o telefone que faltava ficou no tratado, como elemento fora da grade e a confirmar. Nenhuma célula foi atribuída por inferência. A página continua parcial. |
| F10 pp. 3–4 | 86 e 12 linhas do aviso preservadas como descartes. Ambas têm alerta de página esvaziada. O conteúdo identificável do catálogo nas páginas anteriores foi mantido. |
| F11 | Sete páginas textuais concluídas. |

A verificação desta rodada comparou coordenadas, texto bruto e tratado e integridade dos arquivos. O relatório independente anterior registrou inspeção visual por IA. Nenhuma dessas etapas registra revisão humana ou autorização documental. O campo `revisao_humana` de `resultado_inspecao.json` descreve apenas a execução automatizada.

## Conferência humana

Realizada pessoalmente pelo Dev 2, responsável pela implementação, em 13/12/2026, sobre os artefatos da versão 3.

| Trecho | Resultado informado pelo Dev 2 |
|---|---|
| F07 pp. 7 e 8 | Resultados conforme o esperado. Permanecem as limitações de recuperação do OCR, as leituras `a_confirmar` e as lacunas posicionais. |
| F02 pp. 9 e 10 | Na primeira conferência, o Dev 2 suspeitou que as datas tivessem vindo da F04. A investigação técnica posterior confirmou que elas pertencem à camada textual da própria F02. A F02 foi processada isoladamente, com hash conferido e sem os bytes da F04. A confirmação das datas é técnica, feita pela camada textual. Na renderização, os elementos do portal IOMAT sobrepostos ao cronograma limitam a leitura visual, e as datas encobertas não foram conferidas visualmente. |
| F07 p. 26 | Na primeira conferência, o telefone não foi localizado. A investigação mostrou que o artefato aberto no IDE era da versão 1. Na versão 3, o telefone está no bloco `p26-t1-fora1`, fora da grade, vinculado à tabela e `a_confirmar`. Na conferência complementar, o Dev 2 informou que estava tudo correto. A associação automática a uma célula permanece incerta e não foi confirmada. |
| F06 p. 4 | Conferência manual concluída da ordem de leitura das colunas, da estrutura das tabelas e da correspondência dos valores, sem perda relevante observada. Tudo correto. |
| F04 p. 1 | Nenhum problema observado. |

Essa conferência não substitui a revisão do PR por outro integrante, não autoriza fontes institucionais, não representa homologação e não elimina as limitações documentadas do OCR.

## Critérios e integração

1. **Preservação e rastreabilidade — atendido.** Hashes, caixas e texto fora da grade preservados. O adaptador rejeita origens inexistentes.
2. **OCR em página mista — atendido com ressalvas.** Painéis contíguos e a confirmar. Linhas legíveis de baixa confiança permanecem no tratado. Trechos não lidos recebem lacuna posicionada. A conferência humana do Dev 2 considerou as pp. 7 e 8 da F07 conforme o esperado, mantidas as limitações do OCR.
3. **Ordem e conferência de tabelas — atendido com ressalvas.** Linhas, colunas e sobras rastreadas. O Dev 2 conferiu a F07 p. 26, a F06 p. 4 e a F02 pp. 9–10. As datas encobertas da F02 têm confirmação técnica pela camada textual. A associação do telefone da F07 p. 26 a uma célula continua incerta.
4. **Diagnósticos e continuidade — atendido em execução local.** Falhas de página, documento, OCR e persistência têm regressões. A exigência de OCR no CI e no Docker permanece com Dev 3.

## Integração com a release

A `origin/release` avançou para `48d73fc` com API05 e UI01 a UI04. A branch recebeu a release por merge, sem rebase.
- **`pyproject.toml`:** a única colisão textual foi resolvida mantendo SQLAlchemy e as dependências da IA02.
- **Pillow:** o CI instala `requirements-ui.txt`, que inclui `requirements.txt` e fixa `pillow==13.0.0`. Com a IA02 em 12.3.0, a resolução falhava com `ResolutionImpossible`. A IA02 passou a fixar Pillow 13.0.0, sem alterar arquivos da UI.

Validação na árvore integrada, com `requirements-ui.txt` instalado:
- `pip check` e verificação do repositório (68 arquivos) aprovados.
- Descoberta da suíte: 352 aprovados, tanto como no CI quanto com OCR obrigatório, sem skips. A suíte específica da IA02 aprovou 41 e a IA01, 53.
- `tests.ia02_acervo`: 8 aprovados, com artefatos v3 da própria execução.
- QA01: 6 aprovados. Contratos v1: 13 conferidos. Validador estrutural: 15 fontes, zero autorizadas e zero elegíveis.
- O resumo gerado com Pillow 13.0.0 é idêntico a `resultado_inspecao.json`.
- O ZIP manteve o SHA-256.

Os contratos públicos, IA01, Dockerfile e workflows permaneceram intactos. Seguem pendentes o armazenamento privado definitivo, a integração com IA04, a curadoria e a revisão do PR por outro integrante.

## Revisão do PR #47: falha de integridade no adaptador (P2)

**Apontamento.** Na revisão do PR #47 (commit `a59f438`), o revisor registrou: `extrair_anexo(caminho, anexo)` com SHA-256 declarado diferente dos bytes, ou tamanho declarado diferente em 1 byte, devolve `estado="falha"` com `ARQUIVO_INVALIDO/integridade_divergente`, mas `adaptar_anexo(doc, anexo)` lançava `ValueError` antes de produzir `ErroV1`. O revisor não atribuiu efeito HTTP 500 nem falha de worker.

**Reprodução.** Com a fixture QA-ENT-03 e os modelos reais, sem mocks:
- SHA-256 divergente: o extrator devolve falha com `integridade_divergente` e `hash_preservado=True`. O adaptador lançava `ValueError: Integridade do anexo não corresponde à extração.`
- Tamanho divergente em +1 byte: mesmo comportamento.
- Arquivo ausente: `ExtracaoV1` de falha com `arquivo_indisponivel`, sem alteração.
- Arquivo válido: `concluida`, sem alteração.

**Causa.** `_extrair_stream` registra em `Documento` o SHA-256 e o tamanho observados nos bytes, e o vínculo guarda os valores declarados. O guard de integridade do adaptador comparava os valores declarados com os observados sem distinguir a recusa legítima do extrator de um resultado aproveitável.

**Correção.** Em `app/services/documentos/adaptadores.py`, a função `_falha_integridade` reconhece apenas o formato exato que o extrator produz nesse caso:
- `estado="falha"`, sem páginas;
- `hash_preservado=True`;
- divergência real entre o declarado e o observado;
- um único diagnóstico `ARQUIVO_INVALIDO/integridade_divergente` no nível do anexo.

Nessa situação, o adaptador devolve `ExtracaoV1` de falha com `campos=[]`, `ErroV1` `ARQUIVO_INVALIDO`, o detalhe `integridade_divergente`, `correlacao_id` igual ao ID da execução e um alerta de divergência. As verificações anteriores de contexto, versão, formato, ID, protocolo, vínculo e identidade calculada com o hash observado continuam antes da exceção. O guard geral de integridade foi mantido.

**Regressões.** A classe `TestFalhaIntegridadeAnexoIA02`, em `tests/test_ia02_regressoes.py`, cobre:
- extrair→adaptar com SHA-256 divergente, tamanho divergente e ambos divergentes;
- campos vazios, diagnóstico, correlação e preservação dos valores observados;
- recusa da adaptação com o anexo original, outro SHA-256, outro tamanho, outro protocolo, formato ou ID, inclusive após uma extração bem-sucedida;
- recusa de documentos forjados: concluídos, parciais, falha com páginas, `hash_preservado` falso ou ausente, `original_alterado` adicional, diagnóstico em página, outro código ou ausência de diagnóstico;
- permanência do arquivo ausente, do PDF corrompido (QA-ENT-10) e do arquivo válido.

Contra o adaptador anterior, os três cenários de divergência falharam com o `ValueError` apontado. Os testes de barreira já passavam.

**Validação local.**
- `EDUORIENTA_EXIGIR_OCR=1 .venv/bin/python -B -m unittest discover -v`: 356 aprovados (352 anteriores e 4 novos), sem skips, incluindo os 5 de `TestOCRReal`.
- QA01 offline: 6 aprovados.
- Contratos v1: 13 conferidos.
- `pip check`, verificação do repositório (68 arquivos), validador estrutural do acervo e `git diff --check`: aprovados.

Contratos públicos, algoritmo de OCR, Dockerfile, workflows, dependências e curadoria não foram alterados. A correção aguarda nova revisão do PR e não representa homologação.
