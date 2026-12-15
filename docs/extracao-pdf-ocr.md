# IA02 · PDF e OCR local

A IA02 produz artefatos internos com texto bruto e tratado, palavras, caixas, tabelas e diagnósticos. O conteúdo de um documento não altera sua autorização.

## Preparação

~~~bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
tesseract --version
tesseract --list-langs
~~~

Instalar no ambiente os pacotes nativos `tesseract-ocr` e `tesseract-ocr-por`. O WSL foi verificado com Tesseract 5.3.4 e `por`. As licenças verificadas nos metadados instalados são MIT para pdfplumber 0.11.10 e pdfminer.six 20260107, BSD-3-Clause e Apache-2.0 para pypdfium2 5.13.0 com licenças de componentes distribuídos, MIT-CMU para Pillow 13.0.0 e Apache-2.0 para pytesseract 0.3.13. O Poppler foi usado na inspeção. A renderização da implementação usa PDFium.

O Dockerfile e o CI instalam os dois pacotes nativos. O CI roda a suíte com `EDUORIENTA_EXIGIR_OCR=1` e repete os cinco testes de OCR real dentro da imagem de runtime. Recomenda-se `OMP_THREAD_LIMIT=1` em máquinas com CPU limitada. Sem o idioma ou executável, os testes específicos registram skip local. Com OCR obrigatório, essa condição gera falha. O container atual usa sistema de arquivos somente leitura, usuário sem privilégios, volume de dados e `/tmp` em tmpfs.

## Inspeção institucional e anexos

~~~bash
ZIP="../materiais/Pesquisa sobre o Orgão-20261212T190153Z-1-001.zip"
OMP_THREAD_LIMIT=1 .venv/bin/python -B scripts/extrair_acervo_pdf.py "$ZIP" --inspecao
IA02_ZIP="$ZIP" IA02_RESULTADOS="data/ia02/ensaio-$(date +%Y%m%d-%H%M%S)" \
  OMP_THREAD_LIMIT=1 .venv/bin/python -B -m unittest tests.ia02_acervo -v
~~~

Obter a cópia controlada com o curador, conforme a IA01. O script valida o hash do ZIP e chama o validador integral da IA01. Para uso operacional, exige elegibilidade por fonte, serviço e ciclo. A inspeção explícita grava em árvore separada com inspecao=true e autorizado_ia01=false. Os artefatos de inspeção ficam fora da indexação. A persistência relê o ZIP e confere elegibilidade atual, identidade, versão e hash. O fluxo operacional exige ainda um comprovante efêmero emitido no mesmo processo, vinculado à decisão da IA01, ao serviço, ao ciclo e ao resultado. O comprovante fica fora do JSON. O controle de acesso dos operadores e processos cabe à infraestrutura. Dentro do projeto, o destino configurável fica em `data/ia02`, ignorado pelo Git. A árvore contém modo, ID da fonte, SHA-256 completo e diretório versionado por execução. O parâmetro `--fonte` limita a seleção. IA02_RESULTADOS indica a raiz inédita que a suíte deve criar. Sem a variável, a suíte usa um diretório temporário. Em ambos os casos, reprocessa os seis PDFs e abre apenas os caminhos devolvidos pela execução, conferindo UUID, versão, hash, origem e quantidade de páginas. A versão 3 identifica os artefatos desta revisão. O adaptador e a persistência recusam artefatos de versões anteriores. A saída da CLI é resumida e o código de saída é 1 para falha ou extração parcial.

Para anexos, o chamador autorizado passa um caminho de arquivo regular e um `AnexoV1` com formato PDF, hash e tamanho. `extrair_anexo` devolve o modelo interno. `adaptar_anexo` valida valores com `ExtracaoV1`, `CampoExtraidoV1`, `OrigemExtracaoV1` e `ErroV1`. O formato declarado é preservado, e páginas mistas aparecem em alertas. A localização precisa referenciar um bloco exibível, tabela ou célula existente da página, com método e caixa iguais aos registrados e dentro dos limites da página. O adaptador valida a versão de extração e o vínculo do anexo pelo ID, protocolo, formato, tamanho e SHA-256. Em falhas sem acesso aos bytes, o diagnóstico se vincula aos metadados declarados e explicita a ausência de verificação do hash. Quando o próprio extrator recusa o anexo por `integridade_divergente`, o adaptador devolve `ExtracaoV1` de falha, sem campos, com `ARQUIVO_INVALIDO`, o diagnóstico e a correlação da execução. O hash e o tamanho observados não são reescritos. A exceção vale só para esse formato exato de falha. Resultados concluídos ou parciais com integridade divergente e a troca posterior dos metadados continuam recusados. O mapeamento acadêmico da QA01 usa regras explícitas de tabela e rótulos. Um endereço com ruído fora do padrão da fixture recebe `null` com estado `ilegivel`. A fonte institucional usa seu ID F, versão e hash no modelo interno.

`persistir_anexo` recebe um destino privado configurado, externo ao repositório ou em `data/privado/`. O chamador define acesso, retenção e raiz separada da área institucional. O armazenamento definitivo depende da API06. A autorização de acesso ocorre no chamador. O OCR é local.

## Fluxo, coordenadas e falhas

- `pdf.py` valida assinatura, fim e índice de objetos, senha, hash e tamanho antes de interpretar as páginas. Abre o original para leitura e reconfere o hash ao final. Divergência final invalida a extração. Um documento inválido gera `ARQUIVO_INVALIDO`. Falha de página ou região tem diagnóstico localizado. As demais páginas e documentos continuam. A API usa `EXTRACAO_INCOMPLETA` quando o resultado é parcial.
- `texto.py` preserva glifos e palavras e compõe a ordem por faixas. A detecção de colunas exige espaço horizontal persistente e presença dos dois lados ao longo da altura. Blocos de largura integral separam faixas. Há NFC, limpeza de controles e espaços e junção de hífen discricionário. O hífen visível é preservado. Os perfis de limpeza são limitados aos hashes conferidos. A remoção afeta o fluxo tratado e deixa cada elemento bruto, com caixa e motivo. A página originalmente textual que perde todo o texto por limpeza recebe o alerta `pagina_esvaziada_apos_limpeza`.
- As grades do pdfplumber preservam células e coordenadas. A conferência compara cada valor com palavras posicionadas em sua caixa e sinaliza cruzamentos e texto sem célula. A continuação do cronograma da F02 usa as bordas laterais e as divisões horizontais da grade no início da página. O reconhecimento da região independe das datas dentro dela. A exportação textual gera uma linha por linha da tabela e reduz as quebras internas de célula a espaços. O JSON preserva as células originais. Palavras dentro da região da tabela e fora de células reconhecidas entram em blocos `Fora da grade`, vinculados à tabela e à caixa de origem. A associação permanece `a_confirmar`. Informações encobertas e ausentes nos bytes da F10 não podem ser reconstruídas.
- `ocr.py` seleciona por tamanho físico, pixels, posição, texto próximo, repetição e sobreposição. Usa JPEG embutido quando há geometria compatível ou renderização pelo PDFium. Aplica cinza, contraste e ampliação, com inversão ou binarização quando indicada. PSM 3, 6 e 11 cobrem painéis, texto compacto e diagramas. A tentativa adicional pode recuperar falta de sinal ou fornecer outra leitura de um ano. A leitura primária e as alternativas ficam brutas. A confiança é medida por palavra e o OCR permanece `a_confirmar`. O fluxo integra cada região completa, conservando a sequência das linhas do OCR. Cada linha recebe `qualidade_ocr`: `reconhecivel` quando palavras de confiança alta sustentam a maior parte da linha; `incerta` quando a confiança é baixa mas a forma das palavras ou dos números sustenta a leitura, ou quando há duas palavras de confiança alta ou uma expressão curta isolada lida com confiança alta; `ilegivel` quando há caracteres sem sustentação; `ruido` para sinais isolados e fragmentos de até dois caracteres sem dígitos. As duas primeiras entram no tratado sem correção ortográfica, como `a_confirmar`. Nenhuma classe comprova exatidão. As duas últimas ficam no bruto. Linhas ilegíveis consecutivas geram um bloco `lacuna` na posição delas, com a caixa envolvente, as linhas de origem e um diagnóstico `leitura_ocr_incompleta` próprio. Assim, os trechos vizinhos não se unem. Ruído não gera lacuna. A região sem nenhuma linha a posicionar, por falha técnica, ausência de palavras ou só ruído, mantém um aviso por região. Só uma linha reconhecível dispensa a tentativa alternativa. O extrator aponta a posição do trecho não lido, mas a identidade do conteúdo ausente depende de comparação com o original. A deduplicação exige proximidade e igualdade dos tokens relevantes. Aspas externas, caixa e espaço são normalizados. Diferenças de termos, números, datas ou sinais preservam as duas leituras. A comparação registra texto e caixa nativos, escore e diferenças.
- `artefatos.py` grava JSON de resultado e metadados e TXT bruto e tratado. O bruto contém o nativo e as tentativas OCR. O JSON guarda diagnósticos e versões. O diretório temporário é publicado no mesmo destino por renomeação e cada execução tem identificador próprio.

As caixas são `[x0, topo, x1, fundo]` em pontos PDF (1/72 pol.), a partir do canto superior esquerdo no espaço da página apresentada pelo pdfplumber. O eixo vertical cresce para baixo. As caixas do OCR são convertidas da região rasterizada para esse espaço. As páginas começam em 1. O JSON associa cada região ao documento, à versão, ao hash, à página, ao extrator e aos parâmetros.

### Perfis documentais

| Fonte | Condição adicional ao SHA-256 | Efeito observado |
|---|---|---|
| F02 | Termos e posição da barra no topo da captura, e geometria da grade de continuação | Separa a barra do texto normativo. Recupera linhas físicas do cronograma. As células de uma coluna da captura ainda exigem leitura contextual. |
| F06 | Glifos privados U+E001 e U+E002 na reimpressão conferida | Exibe as ligaduras como fi e fl no tratado e conserva os glifos originais. |
| F10 | Assinatura da sequência exata de linhas dos dois painéis conferidos | Retira o painel do fluxo tratado. Uma linha vizinha com outro conteúdo permanece. Uma captura nova requer nova conferência. |

### Integração do OCR no Docker e no CI

O Dockerfile instala `tesseract-ocr` e `tesseract-ocr-por` antes de mudar para UID/GID 10001. O runner Linux instala os mesmos pacotes, registra versão e idiomas disponíveis e executa a suíte completa com `EDUORIENTA_EXIGIR_OCR=1 OMP_THREAD_LIMIT=1`. A etapa de container executa `tests.test_extracao_pdf.TestOCRReal` na imagem de runtime, usando as restrições do Compose e as fixtures fictícias montadas somente para leitura. Assim, a falta do executável ou do idioma português reprova o CI. Os testes não exigem VPS. Dockerfile e workflows seguem sob responsabilidade do Dev 3; a homologação na VPS e a revisão documental continuam separadas.

A IA02 fixa Pillow 13.0.0, a mesma versão de `requirements-ui.txt`, que inclui `-r requirements.txt` e é o manifesto instalado pelo CI. A fixação comum foi validada em Python 3.12 com os manifestos combinados, `pip check`, a suíte completa e OCR obrigatório. O `pyproject.toml` mantém as dependências da API05 e da IA02. A conexão da política institucional com a imagem permanece para a IA04.

### Limites provisórios e revisão

`Limites` permite configurar 25 MiB por PDF, 120 páginas, 50 mil caracteres e 1.500 objetos gráficos por página, 400 mil caracteres por documento e 30 MP por imagem embutida. A renderização parte de 280 DPI e é reduzida para caber em 12 MP. A preparação OCR usa até 4 MP, lado de 2.000 px e teto de 8 MiB no PNG temporário. Há até 12 regiões por página, duas tentativas por região, 20 segundos por tentativa e orçamento de 240 segundos por documento. São limites iniciais para cobrir o acervo de 82 páginas e as fixtures. O worker operacional também deve impor limites de memória e CPU às bibliotecas nativas. Os arquivos intermediários são removidos no fluxo normal e nas falhas tratadas.

Conferência geométrica e OCR não substituem revisão humana. Números, pareamentos incertos, ruído e casos com revisão marcada permanecem sujeitos à confirmação. As aulas 13, 14 e IA Generativa 6 orientaram os recortes, a limpeza, a leitura de confiança e a preservação dos dados. O enunciado original e os exemplos complementares estavam ausentes.
