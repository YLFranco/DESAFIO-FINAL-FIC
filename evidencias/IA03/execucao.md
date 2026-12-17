# Evidências — IA03 (Issue #12)

As seções 1 a 4 registram a execução de 14/12/2026, anterior à integração da IA02 e da API06. A seção 5 registra a execução de
15/12/2026 sobre a `release` integrada, a seção 6 registra a transcrição real e a correção de diagnóstico, a seção 7 registra as correções após a auditoria a seção 8 registra os dois experimentos reais e a seção 9 traz as pendências atuais.

Data: 14/12/2026, cerca de 20h55 (-04). Ambiente: WSL2, Python 3.12.3 (`.venv` do projeto), Tesseract 5.3.4.
Branch `feat/12-ia03-audio-docx`, criada a partir de `origin/feat/11-ia02-extracao-pdf-ocr` em `08844f2`, que contém a
correção P2 do PR #47. Empilhamento temporário aceito. Sem commit, push ou PR nesta etapa.

## 1. DOCX — QA-ENT-05 (gabarito QA-EXP-05)

| Item | Gabarito | Obtido |
|---|---|---|
| Texto | "Solicito conferência dos documentos para a matrícula escolar." (parágrafo 3) | `p3`, `corpo, parágrafo 3`, texto idêntico |
| Serviço de teste | SED10 (tabela 1, linha 2) | `categoria_de_teste = "SED10"`, `corpo, tabela 1, linha 2, coluna 2 [t1:l2:c2]` |
| Ciclo | 2027 (linha 3) | `ciclo = 2027`, `[t1:l3:c2]` |
| Estudante de teste | EST-TESTE-001 (linha 4) | `estudante = "EST-TESTE-001"`, `[t1:l4:c2]` |
| Estado | — | `concluida`, `hash_preservado = true`, sem alertas, `ExtracaoV1` válida, `pagina = null` |

Ordem do corpo: `p1, p2, p3, t1`.

## 2. Áudio — QA-ENT-02 (gabarito QA-EXP-02)

| Execução | Resultado |
|---|---|
| Simulada (cliente falso, CI) | Fluxo completo: fixture autorizada pelo hash do servidor (`QA-ENT-02`), duração local 7,525 s, campos `servico_mencionado` e `ciclo` em `a_confirmar`, nenhum campo `estudante`. **Não equivale a transcrição real.** |
| **Real controlada** | **PENDENTE.** Não havia `OPENAI_API_KEY` no ambiente nem credencial autorizada para esta execução. O teste `tests.test_ia03_audio.TestQAENT02Real` foi ignorado (skip) com esse motivo. |

Comando para a execução real, quando houver credencial autorizada:

```bash
EDUORIENTA_ASR_EXTERNO=fixtures_ficticias OPENAI_API_KEY=<chave autorizada> \
  .venv/bin/python -m unittest -v tests.test_ia03_audio.TestQAENT02Real
```

Critérios: conceitos `matrícula` e `2027` presentes, todos os campos `a_confirmar`, nenhum `EST-TESTE-*` no texto e
nenhum gabarito enviado ao modelo (sem `prompt`).

## 3. Testes

| Conjunto | Resultado |
|---|---|
| `tests.test_ia03_docx` | 24 testes, OK |
| `tests.test_ia03_audio` | 27 testes, OK (1 skip: execução real pendente) |
| Suíte completa, `EDUORIENTA_EXIGIR_OCR=1 OMP_THREAD_LIMIT=1 python -m unittest discover -s tests` | **407 testes, OK (skipped=1)**: os 356 anteriores mais 51 da IA03 |
| `scripts/check_repository.py` | 74 arquivos Python conferidos |
| `scripts/export_contracts.py --check` | 13 contratos v1.0.0 conferidos, sem alteração |
| `tests/qa01/validar_offline.py` | 6 testes, OK |
| `scripts/validar_acervo.py --estrutural` | OK |
| `pip check` (`.venv`) | No broken requirements found |
| `pip check` em venv limpo, só com `requirements.txt` (`--no-deps`) | No broken requirements found, `import openai, app` OK |

Cobertura DOCX: QA-ENT-05, ordem entre parágrafos e tabelas (com `w:sdt`), células mescladas (horizontal e vertical),
localizadores determinísticos sem página, valor ausente no elemento, documento vazio, arquivo vazio, assinatura
inválida, ZIP truncado, XML malformado, membros duplicados (inclusive por caixa), nome `../`, limites (membros,
descompactado, razão de compressão, profundidade, elementos, caracteres), DOCTYPE/entidades em UTF-8, UTF-16 com BOM,
UTF-16BE sem BOM e DTD externo, codificação ISO-8859-1 recusada, objeto incorporado, macro (`vbaProject.bin` e `.docm`),
relacionamento externo com `socket` bloqueado, revisão (`w:del`, `w:moveFrom` excluídos; `w:ins` incluído), campo
não executado, cabeçalho com texto, formato declarado divergente, SHA e tamanho divergentes, arquivo ausente, arquivo
corrompido, troca posterior de metadados e de ID, resultado aproveitável com integridade divergente e original alterado durante a leitura.

Cobertura de áudio: segmentos válidos, segmentos inválidos (invertido, NaN, além da duração, tipo errado, sem texto,
não objeto), trecho incerto e sem fala, resposta sem segmentos, resposta malformada, timeout com tentativas limitadas,
limite de requisições, falha de conexão, autenticação sem repetição, erro inesperado do cliente, mapeamento das exceções
do SDK, ausência de chave, SDK ausente, processamento externo desabilitado por padrão, anexo não autorizado mesmo com
nome de fixture, valores da política diferentes de `fixtures_ficticias`, registro do servidor igual ao hash da fixture,
áudio vazio, corrompido e não WAV, limites de duração e de bytes, formato declarado divergente, SHA e tamanho divergentes
sem chamada ao provedor, arquivo ausente, troca posterior de metadados, ID e formato, resultado aproveitável com
integridade divergente, origem `anexo_particular`, logs sem conteúdo sensível e parâmetros enviados sem metadados nem gabarito.

## 4. Dependências

`openai==3.69.1` **não estava instalado** no `.venv` do projeto (só havia versões 3.5 a 3.57 em outros projetos da máquina).
O wheel `openai-3.69.1-py3-none-any.whl` foi obtido do PyPI (projeto `openai/openai-python`, SHA-256
`ce440cf60d8b0725c9cfa0ca086c65eb76faeb98844a6d7a230bf22dfafb728f`) e instalado **somente no `.venv`**.

Requires-Dist: `anyio<5,>=4.10.0`, `httpx2<3,>=2.12.0`, `jiter<1,>=0.16.0`, `pydantic>=1.10.13,<3`, `sniffio`,
`typing-extensions<5,>=4.14`. Pacotes novos: `openai 3.69.1`, `httpx2 2.18.1`, `httpcore2 2.18.1`, `jiter 0.19.0`,
`sniffio 1.3.1` e `truststore 0.10.5`. Nenhuma versão existente foi alterada (diff de `pip freeze`). A API usada
(`audio.transcriptions.create` com `timestamp_granularities`, exceções `APITimeoutError`/`APIConnectionError`/
`RateLimitError`/`AuthenticationError`/`PermissionDeniedError`/`APIStatusError` e `OpenAI(max_retries=0)`) foi conferida no SDK instalado.
`requirements.txt` recebeu a seção IA03 com as seis versões fixadas, e `pyproject.toml` recebeu `openai==3.69.1`.

## 5. Integração com a API06 — 15/12/2026

Branch `feat/12-ia03-audio-docx` em `4affe27`, com a `release` `ad4e0f0` (IA02 pelo PR #47, API06 pelo PR #50, além de API07 a API09 e
DAT01), mais `tests/test_ia03_api06.py`. Mesmo ambiente local (WSL2, Python 3.12.3). Nenhuma chamada à OpenAI.

| Aspecto | Evidência (11 testes, OK) |
|---|---|
| Upload e armazenamento privado | HTTP 200, arquivo em `anexos/{UUID}.bin`, modos 0600/0700, resposta sem caminho |
| DOCX (QA-ENT-05) | `SED10`, `2027` e `EST-TESTE-001` com localizadores, gravados e relidos com o banco reaberto |
| Áudio (QA-ENT-02), **provedor simulado** | `matrícula` e `2027` em `a_confirmar`, no intervalo 2,0–7,5 s, sem `estudante`. **Não equivale a transcrição real** |
| Barreiras de envio externo | Política padrão e bytes não registrados geram falha gravada, sem chamada ao provedor |
| Rastreabilidade e integridade | Eventos `anexo_registrado` e `extracao_registrada` no protocolo; SHA-256 e bytes do original iguais ao final; original adulterado recusado |
| Isolamento | O mesmo arquivo enviado por A e B gera anexos e extrações independentes; vínculo cruzado recusado |
| Acesso não autorizado | Outro cidadão e gestor: 404 e processamento recusado; sem login: 401; vínculo revogado: recusado |
| Contratos v1 | `AnexoV1` e `ExtracaoV1` com os campos do esquema publicado, versão 1.0.0 |
| Acervo institucional | Arquivos de `acervo/` idênticos antes e depois; origem institucional recusada pelos modelos |
| Divergência de formatos | MP3, M4A e WAV de 601 s aceitos pela API06 e recusados pela IA03 (ver seção 6) |
| Nova tentativa | Falha gravada impede gravar o resultado seguinte (comportamento atual, a alinhar com o Dev 3) |

A autorização no processamento é exercida pela sequência composta no teste. A aplicação ainda não tem rota ou serviço de extração.

| Conjunto | Resultado |
|---|---|
| Suíte completa, `EDUORIENTA_EXIGIR_OCR=1 OMP_THREAD_LIMIT=1 python -m unittest discover -s tests` | **617 executados, 616 aprovados, 1 ignorado, 0 falhas** (referência anterior: 606/605/1/0, mais 11 novos) |
| Teste ignorado | `TestQAENT02Real.test_transcricao_real_controlada`, por falta de credencial autorizada |
| `scripts/check_repository.py`, `export_contracts.py --check`, `validar_offline.py`, `validar_acervo.py --estrutural`, `pip check` | OK; 13 contratos v1.0.0 sem alteração |

## 6. Transcrição real e diagnóstico de formato — 15/12/2026

**Transcrição real da QA-ENT-02: executada uma vez, às 12h48 (-04), e REPROVADA no gabarito.** Só o teste
`TestQAENT02Real` foi executado, com a chave do ambiente e apenas a fixture fictícia.

| Item | Resultado |
|---|---|
| Barreiras, credencial, SDK 3.69.1 e resposta do `whisper-1` | Funcionaram; transcrição recebida e interpretada |
| Fala de referência | "Caso de teste. Solicito matrícula para dois mil e vinte e sete." |
| Texto obtido | "Causa de testes, solícito matricula paradoismi vivinci e saci." |
| Conceito `matrícula` | Presente no texto |
| Conceito `2027` | **Não reconhecido.** O campo `ciclo` não foi criado: o valor ausente não foi inventado |

O teste parou na conferência dos conceitos. Segmentos, métricas e as verificações seguintes não foram registrados. O critério de aceite não foi alterado, o
gabarito não foi enviado ao modelo e o teste não foi repetido em busca de outro resultado.

**Diagnóstico de formato.** MP3, M4A e WAV com parâmetros fora do suportado passaram de `ARQUIVO_INVALIDO` para
`EXTRACAO_INCOMPLETA`, com tipo `formato_audio_nao_suportado`. Regressão em
`test_formato_valido_nao_suportado_difere_de_arquivo_invalido` e no teste de divergência com a API06. Contratos v1 sem alteração.

Suíte completa após a correção, com OCR obrigatório e sem chave no ambiente: **618 executados, 617 aprovados, 1 ignorado, 0 falhas**.
O ignorado é o teste real, que fica fora da suíte e foi executado à parte com o resultado acima.

## 7. Correções após a auditoria independente — 15/12/2026

Auditoria do Codex sobre `e01317f`, com parecer NÃO APTO. Cada caso foi reproduzido nesse commit antes da correção.

| Apontamento | Antes | Depois |
|---|---|---|
| Linha DOCX excluída por `w:trPr/w:del` | `2026` como `apresentado_legivel` | `2027`, em `[t1:l2:c2]` |
| Célula excluída por `w:cellDel` (variante encontrada na correção) | Conteúdo lido | Conteúdo ignorado, colunas preservadas |
| Campo `a_confirmar` em segmento `ilegivel` | Aceito | Recusado |
| Valor sem evidência no texto do segmento | Aceito | Recusado |
| Resposta vazia do provedor | `concluida` | `falha`, `sem_fala_utilizavel` |
| WAV PCM truncado no final | `concluida` | `falha`, `audio_corrompido`, sem chamada externa |
| WAV IEEE float íntegro | `audio_corrompido` | `formato_audio_nao_suportado` |

Os testes novos falham em `e01317f` e passam com as correções. A fixture QA-ENT-05 e o gabarito não mudaram.

Suíte completa com OCR obrigatório e sem chave no ambiente: **629 executados, 628 aprovados, 1 ignorado (teste real), 0 falhas**. Inclui os 45
testes da IA02 e os 11 de integração com a API06. Os 13 contratos v1.0.0 foram conferidos sem alteração.

### Investigação da transcrição real
Nenhuma chamada externa nova foi feita nesta etapa.

- **Fixture:** WAV PCM íntegro, mono, 16 kHz, 16 bits, 7,525 s, sem saturação (pico 0,998; RMS −15,7 dBFS). 95% da energia está abaixo de 850 Hz e 99% abaixo
  de 2,5 kHz. A fala é quase contínua, sem pausas nítidas. O próprio gabarito registra "pronúncia aproximada".
- **Parâmetros:** modelo, idioma `pt`, temperatura 0 e segmentos conferem com a documentação. Nenhum `prompt` foi enviado.
- **Implementação:** nenhum defeito encontrado que explique o resultado. Os bytes enviados são os do arquivo, conferidos por hash, e o texto recebido não é
  alterado além de espaços e Unicode.
- **Causa provável, ainda não provada:** baixa inteligibilidade da voz sintética para o modelo. A execução anterior não guardou segmentos nem métricas; o teste foi corrigido para
  registrá-los antes das asserções.

### Proposta de execução controlada (autorizada e executada, ver seção 8)
Duas chamadas únicas, sem repetição, com os bytes originais da QA-ENT-02, sem `prompt` nem `keywords` e com o gabarito atual:

1. `whisper-1`, configuração atual: obtém os segmentos e as métricas que faltaram. Mostra se o modelo sinalizou incerteza.
2. `gpt-transcribe`, com `languages=["pt"]`, em um script de sondagem fora do adaptador: indica se o limite é do modelo ou da fixture.

| Resultado | Encaminhamento |
|---|---|
| `gpt-transcribe` reconhece `matrícula` e `2027` | Propor a migração com intervalos medidos localmente |
| Os dois falham | A fixture é a causa mais provável: propor à QA01 uma fixture **adicional**, com fala mais clara, mantendo a original |
| `whisper-1` passa na segunda vez | Registrar como instável, não como aprovado |

Os dois resultados serão registrados, qualquer que seja o desfecho. Custo: `gpt-transcribe` custa US$ 0,0045 por minuto, menos de US$ 0,001 neste áudio. O preço do
`whisper-1` não consta das páginas consultadas.

### Segunda auditoria, sobre `ddbcfc6`
Três apontamentos residuais, reproduzidos nesse commit antes da correção e sem nova chamada externa:

| Apontamento | Antes | Depois |
|---|---|---|
| Continuação de mescla com origem excluída, por linha ou por célula | Texto residual virava valor legível | Sem texto nem campo; `parcial`, `mescla_sem_origem` |
| "dois. Mil e vinte e sete" e "2027,50" | Fundamentavam ou propunham 2027 | Recusados; mapeador e adaptador usam a mesma regra |
| RIFF que declara bytes inexistentes, com IEEE float | `formato_audio_nao_suportado` | `audio_corrompido` |

Suíte completa com OCR obrigatório: **632 executados, 631 aprovados, 1 ignorado (teste real), 0 falhas**. Os 13 contratos v1.0.0 seguem sem alteração.

Terceira auditoria, sobre `61313ed`: "dois mil e vinte e sete vírgula um" ainda fundamentava 2027, porque "um" era mantido como artigo. Reproduzido e corrigido:
"um" e "uma" ao lado de "vírgula" ou "ponto" contam como algarismo, e o inteiro é recusado. Coberto em
`test_mapeador_e_adaptador_usam_a_mesma_fundamentacao_numerica`. Suíte completa com OCR obrigatório: 632 executados, 631 aprovados, 1 ignorado (teste real), 0 falhas.

## 8. Experimentos reais com a QA-ENT-02 — 15/12/2026, 14h09 (-04)

Duas chamadas no total, uma por modelo, autorizadas pelo responsável da IA03. Sem repetição automática, com os bytes originais (SHA-256
`b912377c…`), sem `prompt` nem `keywords`. O `gpt-transcribe` foi chamado por script fora do adaptador e do repositório. A reprovação anterior
(seção 6) continua registrada. Respostas sanitizadas em `transcricao-real-qa-ent-02.json`.

Referência: "Caso de teste. Solicito matrícula para dois mil e vinte e sete."

| | `whisper-1` | `gpt-transcribe` |
|---|---|---|
| Texto | "Causa de testes, solícito matricula paradoismi vivinci e saci." | "Caso de teste, solicito uma trícula para 2027." |
| `matrícula` | Reconhecida | **Não reconhecida** ("uma trícula") |
| `2027` | **Não reconhecido** | Reconhecido |
| Gabarito completo | **Reprovado** | **Reprovado** |
| Palavras erradas em relação à referência | 6 em 7 | 2 em 7 |
| Segmentos e intervalos | 1 segmento, 0,0–7,0 s | Nenhum |
| Métricas do provedor | `avg_logprob` −0,897; `no_speech_prob` 0,065; `compression_ratio` 0,926 | Nenhuma (`logprobs` nulo) |
| Tempo da chamada | 3,43 s | 2,65 s |
| Consumo informado | 8 s | 8 s |
| Custo | Preço não consta das páginas consultadas | Cerca de US$ 0,0006 (8 s a US$ 0,0045 por minuto) |

Os conceitos foram avaliados com a mesma regra do adaptador (palavra inteira, sem acento nem caixa, números por extenso). A contagem de palavras usa essa
normalização, com 2027 como uma palavra. O critério não mudou: "uma trícula" não foi aceita como "matrícula".

**Leitura dos resultados**
- O `whisper-1` devolveu exatamente o texto da primeira execução. O erro se repetiu, não foi oscilação.
- O `gpt-transcribe` ficou bem mais próximo da fala. Isso enfraquece a hipótese de a fixture ser a única causa: o modelo também pesa.
- Cada modelo errou um conceito diferente, o que é compatível com a pronúncia aproximada da fixture. Uma única amostra não permite concluir sobre a qualidade geral dos modelos.
- O `whisper-1` classificou um texto errado como `reconhecivel`, porque −0,897 está acima do limiar de −1,0. A métrica não serve de garantia; a proteção é o estado `a_confirmar`.
- Em nenhum dos casos um valor ausente foi preenchido.

### Proposta original de fixture adicional (depende da responsável pela QA01)
Manter a QA-ENT-02 e seu gabarito como caso difícil e acrescentar uma fixture, com ID definido pela QA01:

| Aspecto | Proposta |
|---|---|
| Conteúdo | A mesma frase de referência, para que a diferença medida seja só a da fala |
| Voz | Leitura humana por integrante que autorize o uso, ou síntese de melhor qualidade, sem dados pessoais no conteúdo |
| Formato | WAV PCM, mono, 16 kHz, 16 bits, 8 a 12 s, com pausas de pelo menos 0,3 s entre as frases e sem saturação |
| Validação prévia | Duas pessoas que não conheçam a frase escrevem o que ouviram; ambas precisam registrar matrícula e 2027 |
| Critério | Os mesmos conceitos do QA-EXP-02, fixados antes de qualquer chamada |
| Execução | Uma chamada por modelo, com registro dos dois resultados. A fixture não é trocada por causa do resultado |

Responsabilidades: a QA01 aprova e registra o arquivo, o catálogo e o gabarito; a IA03 inclui o hash no registro do servidor e ajusta o teste.

### Decisão da QA01 e candidata inicial QA-ENT-12 — 16/12/2026
A QA01 aceitou a amostra complementar ([decisão na Issue #12](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/12#issuecomment-7761391990)), condicionada à
escuta independente, à aprovação do material **antes de qualquer chamada ao modelo** e ao ensaio real com o modelo e o adaptador da versão candidata ao merge.
A QA-ENT-02, o QA-EXP-02 e os resultados reprovados acima não mudaram.

| Aspecto | Candidata |
|---|---|
| Arquivo | `tests/qa01/originais/QA-ENT-12_audio_sintetico.wav`, 312.968 bytes |
| SHA-256 | `3b079c341eede085d2a8fdd699dc7ee66f9286067345890bf9becb8080b53335` |
| Conteúdo | A frase de referência da QA-ENT-02, sem alteração |
| Voz | Sintética, Microsoft Maria Desktop (pt-BR), gerada localmente, com velocidade 20% menor |
| Formato | WAV PCM, mono, 16 kHz, 16 bits, 9,779 s, pico 0,526, nenhuma amostra saturada |
| Pausas | 1,46 s entre as frases e 0,50 s depois de "matrícula" |
| Gabarito | QA-EXP-12, com os conceitos do QA-EXP-02, fixado antes de qualquer chamada. Execução complementar `QA-C02-COMP` na matriz |

| Etapa | Situação |
|---|---|
| Escuta pelo responsável da IA03 (16/12/2026) | Relatou ter entendido a fala e considerou o áudio bom. Já conhecia a frase, portanto não conta como escuta independente |
| Escuta independente por duas pessoas que não conheçam a frase | **Não realizada.** O responsável da IA03 optou por seguir sem esperar por ela. Cabe à QA01 aceitar ou não a amostra nessa condição |
| Conferência da licença da voz para publicar o áudio | **Pendente** |
| Aprovação do material pela QA01 | **Pendente** |
| Inclusão do hash no registro `FIXTURES_FICTICIAS` | Só depois da aprovação. Até lá, o adaptador recusa o envio da amostra |
| Ensaio real | **Não executado.** Nenhum modelo de transcrição recebeu esta amostra |

As medidas descrevem o sinal e não comprovam a clareza da fala; isso cabe à escuta.

### Candidata Piper e escuta da QA01

A QA01 autorizou a publicação da candidata Piper Faber para escuta. A autorização de envio externo depende de nova decisão sobre os bytes abaixo. A QA-ENT-02, o QA-EXP-02 e as duas reprovações continuam como referência histórica. [Decisão da QA01](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/12#issuecomment-7778652986)

| Aspecto | Candidata Piper |
|---|---|
| Arquivo | `tests/qa01/originais/QA-ENT-12_audio_sintetico.wav` · 280.892 bytes |
| SHA-256 do WAV | `8e405c746d50a8bf0fe4be0bd4c6ad8e1066a1b788cc46170c00a174c7002171` |
| Voz e revisão | `pt_BR-faber-medium` (`pt-BR`), revisão `58a8b9408e89ae616f72cdef2df05ebce43aa58d` |
| SHA-256 dos pesos ONNX | `75e913eb463db0b6ac7ddf68d3e4c9ac19ace36dc3b710a81039b448352b8ffc` |
| SHA-256 da configuração ONNX | `6b6801319e5a70aa4d75c63343515f55d1cd671ecd1ac511586bc16216812261` |
| Geração local | `piper-tts==1.9.2`, CPU, texto UTF-8 de `QA-EXP-02`, `--length-scale 2.0 --noise-scale 0.5 --noise-w-scale 0.333 --sentence-silence 0.55 --volume 0.80` |
| Conversão local | FFmpeg 7.1.6, de 22.050 Hz para WAV PCM mono de 16 bits a 16.000 Hz, filtro `adelay=280,apad=pad_dur=0.4` |
| Medidas do WAV | 140.424 amostras, 8,7765 s, pico de 0,800049 da escala, zero amostras saturadas. Pausa interna de cerca de 1,56 s por medição da energia do sinal |
| Gabarito | `QA-EXP-12`, localizador em 0,0–8,7765 s e os mesmos conceitos |

Crédito pelas gravações de Faber a Nabu Casa e OHF-Voice (CC0). Crédito pelo conjunto Hi-Fi TTS, usado no modelo base, a E. Bakhturina, V. Lavrukhin, B. Ginsburg e Y. Zhang (CC BY 4.0). O Piper sintetizou a frase fictícia e o FFmpeg converteu o sinal para o formato da fixture. [Ficha da voz na revisão usada](https://huggingface.co/rhasspy/piper-voices/blob/58a8b9408e89ae616f72cdef2df05ebce43aa58d/pt/pt_BR/faber/medium/MODEL_CARD) · [Gravações Faber](https://github.com/OHF-Voice/voice-datasets) · [Hi-Fi TTS](https://www.openslr.org/109/) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

#### Ajuste de escuta solicitado para esta rodada

A QA01 aceitou um único relato nesta rodada e indicou André no pedido original. O Dev 2 informou que já tem os relatos do Dev 1 e do Dev 2 e solicitou que a QA01 use esses registros. O relato do Dev 2 e a conferência preliminar da QA01 constam da Issue #12. O relato do Dev 1 foi informado pelo Dev 2 e aguarda vínculo ao SHA-256 na issue. A QA01 decide sobre os relatos e autoriza formalmente o envio do hash antes do ensaio real. [Relato do Dev 2](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/12#issuecomment-7791840191) · [Conferência preliminar](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/12#issuecomment-7793347720)  [Decisão sobre a escuta](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/12#issuecomment-7805204495)

Com o hash autorizado no registro exclusivo de teste e a credencial configurada, o ensaio do commit candidato usa o adaptador `whisper-1`, com uma tentativa e credencial autorizada no ambiente. O teste registra o hash da fixture e a saída sanitizada, mesmo quando o gabarito reprova.

```sh
EDUORIENTA_ASR_EXTERNO=fixtures_ficticias python -m unittest tests.test_ia03_audio.TestQAENT12Real -v
```

#### Preparação do ensaio em 17/12/2026

| Item | Registro |
|---|---|
| Commit verificado | `aae5dddc293c806d133b90f66e28f32e165ec3be` |
| SHA-256 observado | `8e405c746d50a8bf0fe4be0bd4c6ad8e1066a1b788cc46170c00a174c7002171` |
| Formato verificado | WAV PCM mono, 16 bits, 16 kHz, 8,7765 s |
| Modelo previsto | `whisper-1` |
| Escuta e autorização | Aguardando o relato de André e a autorização formal da QA01. O SHA-256 está fora de `FIXTURES_FICTICIAS`. |
| Testes locais | 78 aprovações em 80 casos. O teste com provedor simulado confirmou o bloqueio do hash e conferiu os conceitos e os intervalos. Os dois testes reais ficaram ignorados. As seis verificações offline da QA01 passaram. |
| Resultado de `TestQAENT12Real` | **Ignorado.** Zero chamadas ao provedor. |
| Transcrição e intervalos reais | Sem resultado de transcrição ou intervalos para registrar. |
| Gabarito `QA-EXP-12` | Verificado na simulação. Resultado real pendente para matrícula e 2027 na mesma transcrição, com intervalos vinculados à amostra. |

#### Autorização e preparação do ensaio real em 17/12/2026

A QA01 aceitou os registros de escuta do Dev 2 e do Dev 1/QA01. O SHA-256 `8e405c746d50a8bf0fe4be0bd4c6ad8e1066a1b788cc46170c00a174c7002171` foi autorizado exclusivamente para `TestQAENT12Real`. O registro de teste contém apenas esse hash. A fixture anterior permanece no registro habitual. [Autorização da QA01](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/12#issuecomment-7807180045)

Na preparação, a credencial estava ausente e o teste ficou ignorado, com zero chamadas ao provedor. O resultado da rodada autorizada está abaixo.

#### Ensaio real aprovado em 17/12/2026

Yasmine Lino (QA01) executou `TestQAENT12Real` no Windows, com Python 3.12, no commit `18b32d7d7daee81062bef61eef5339fa09eff260`. O teste utilizou a política `fixtures_ficticias` e o registro exclusivo do hash autorizado. [Saída sanitizada](transcricao-real-qa-ent-12.json) · [Autorização da QA01](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/12#issuecomment-7807180045)

| Item | Resultado |
|---|---|
| SHA-256 do WAV | `8e405c746d50a8bf0fe4be0bd4c6ad8e1066a1b788cc46170c00a174c7002171` |
| Modelo e SDK | `whisper-1` com `openai==3.69.1`, uma tentativa, português e intervalos por segmento |
| Resultado do teste | 1 aprovado em 14,851 s, incluindo a execução do teste |
| Extração | `concluida`, sem diagnósticos, com um segmento de 0,00 a 7,92 s e origem no mesmo WAV |
| `QA-EXP-12` | Reconheceu matrícula e 2027 na mesma transcrição. Os campos permaneceram `a_confirmar` e o estudante ficou ausente. |

A execução da amostra complementar atende ao `QA-EXP-12`. Os resultados históricos da QA-ENT-02 continuam registrados separadamente. [Matriz de aceite](../../tests/qa01/matriz_aceite.csv)

## 9. Pendências

- Orquestração da extração após o upload e exibição do resultado, em revisão no [PR #81](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/81). O áudio particular segue para escuta do revisor com envio externo desabilitado.
- Nova tentativa após falha persistida, metadados técnicos e disparo da extração dependem do alinhamento com o Dev 3 (`docs/extracao-audio-docx.md`, seção 7). O aviso de formatos da UI02 foi integrado no [PR #62](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/62).
- Substituição futura do `whisper-1` (ver `docs/extracao-audio-docx.md`, seção "Depreciação").
