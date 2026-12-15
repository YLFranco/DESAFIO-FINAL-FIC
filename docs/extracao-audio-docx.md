# IA03 — Transcrição de áudio e leitura de DOCX

Issue #12. Branch `feat/12-ia03-audio-docx`, empilhada temporariamente sobre a IA02 (`feat/11`, PR #47).

Módulos:

| Arquivo | Papel |
|---|---|
| `app/services/documentos/modelos_midia.py` | Artefatos internos (DOCX e áudio), separados dos modelos da IA02 |
| `app/services/documentos/midia.py` | Identidade, hash, tamanho, conferência final do original e adaptação ao contrato v1 |
| `app/services/documentos/docx.py` | Leitor DOCX (biblioteca padrão) e `adaptar_anexo_docx` |
| `app/services/documentos/audio.py` | Adaptador OpenAI (`whisper-1`), política de processamento externo e `adaptar_anexo_audio` |
| `tests/test_ia03_docx.py`, `tests/test_ia03_audio.py` | Testes (cliente simulado no CI; execução real opcional e separada) |

Os contratos públicos v1 não foram alterados. As saídas são `ExtracaoV1` com `OrigemExtracaoV1`
(DOCX: `localizador` estrutural; áudio: `inicio_segundos`/`fim_segundos`).

## 1. Relação com as aulas

| Tema | O que a aula demonstra | O que a equipe escolheu |
|---|---|---|
| Áudio (IA Generativa, aula 5) | SDK `openai`, `client.audio.transcriptions.create`, `whisper-1`, `language="pt"`, `response_format` `text` e `verbose_json`; comparação com `gpt-4o-mini-transcribe`/`gpt-transcribe`, que recusam `verbose_json` | `whisper-1` com `verbose_json`, `language="pt"`, **`temperature=0`** e **`timestamp_granularities=["segment"]`** (estes dois últimos não aparecem na aula), cliente encapsulado e injetável, sem retries automáticos do SDK (`max_retries=0`) e com tentativas limitadas pelo próprio adaptador |
| DOCX | Nenhuma aula disponível demonstra leitura de DOCX nem `python-docx` | `zipfile` + `xml.etree.ElementTree` (com o parser `xml.parsers.expat`) da biblioteca padrão |
| PDF/OCR (aulas 13/14, IA02) | pdfplumber, Tesseract | Reaproveitada a lógica de identidade e integridade da IA02 (`identidade_documento`, falha de integridade convertida em `ExtracaoV1`) |

## 2. DOCX

### Justificativa do leitor
`python-docx` não expõe revisões controladas (`w:del`/`w:ins`), campos complexos, mesclas
verticais com origem e não oferece barreiras de ZIP/XML configuráveis. A leitura direta do
pacote com a biblioteca padrão dá controle sobre todas as barreiras abaixo, sem nova dependência.

### Estrutura e localizadores
- Ordem do corpo preservada entre parágrafos e tabelas (atravessa `w:sdt` e `w:customXml`).
- IDs determinísticos: `pN` (N = N-ésimo parágrafo do corpo, contando vazios), `tN` (N-ésima tabela),
  célula `tN:lL:cC` (linha e coluna da grade). Localizador: `corpo, parágrafo 3` ou
  `corpo, tabela 1, linha 2, coluna 2 [t1:l2:c2]`. **Nenhuma página é inferida.**
- Células mescladas: `gridSpan` gera continuações horizontais sem texto e `vMerge` gera continuações
  verticais com `origem=(linha, coluna)`. Um campo que aponte para continuação é recusado. `gridBefore` é respeitado.
- Texto bruto (concatenação literal) e texto tratado (NFC, espaços normalizados) mantidos separadamente.
- Revisões: `w:del`, `w:delText` e `w:moveFrom` **excluídos**; `w:ins` e `w:moveTo` incluídos com alerta.
- Campos: código (`w:instrText`) nunca entra no texto e nunca é executado; usa-se o último resultado armazenado, com alerta.

### Barreiras
| Barreira | Comportamento |
|---|---|
| Hash/tamanho | SHA-256 e tamanho dos bytes lidos (uma única leitura em memória) comparados aos metadados; o original é conferido de novo ao final (`original_alterado`) |
| Formato real | Assinatura `PK\x03\x04`; `_rels/.rels` → documento principal; content type `wordprocessingml.document.main+xml`; `.docm` recusado (`docx_com_macro`) |
| ZIP | Sem extração em disco; membros ≤ 300; descompactado ≤ 60 MiB; membro XML ≤ 20 MiB; razão de compressão ≤ 120 (membros > 1 MiB); apenas *stored/deflated*; sem criptografia; nomes sem `..`, `/` inicial, `\` ou unidade |
| Duplicatas | Membro repetido (incluindo variação de caixa/Unicode) → `membro_duplicado` |
| XML | `expat` com DTD, entidades, notações e entidades externas **proibidas** (`xml_dtd_proibido`), independentemente da codificação (UTF-8, UTF-16 com ou sem BOM); codificação declarada só UTF-8/UTF-16; profundidade ≤ 80 e elementos ≤ 400 000 |
| Macros/objetos | `vbaProject.bin` e `word/embeddings/*` nunca são abertos (alerta); `w:object`, `w:drawing`, `w:pict`, `w:altChunk`, `mc:AlternateContent`, equações → `conteudo_nao_suportado:*`, estado `parcial` |
| Relacionamentos externos | Contados e ignorados, sem acesso à rede (alerta sem URL) |
| Partes secundárias | Cabeçalho, rodapé, notas e comentários com texto → `conteudo_nao_suportado:parte_secundaria` (`parcial`) |
| Limites de conteúdo | ≤ 400 000 caracteres, ≤ 20 000 elementos de corpo, ≤ 20 000 células |

## 3. Áudio

### Modelo e parâmetros
`whisper-1`, `response_format="verbose_json"`, `language="pt"`, `temperature=0`,
`timestamp_granularities=["segment"]`. **Sem `prompt`**: o gabarito nunca é enviado ao modelo.
Nome enviado: `audio.wav`; MIME `audio/wav`. O nome original, o protocolo e o ID do anexo não são enviados.
Temperatura zero reduz a variação, mas **não garante exatidão**: todo segmento fica `a_confirmar`
(ou `ilegivel` quando as métricas indicam ausência de fala) e os campos só aceitam `a_confirmar`/`ilegivel`.

### Depreciação do `whisper-1`
A equipe registrou que o `whisper-1` está em processo de depreciação pelo provedor. A própria aula 5
mostra que os sucessores (`gpt-4o-mini-transcribe`, `gpt-transcribe`) recusam `verbose_json` e,
portanto, **não devolvem segmentos temporizados**, que são exigidos pelo contrato (`inicio_segundos`/`fim_segundos`).
A substituição futura exige: (a) consultar a data oficial de desativação na página de
depreciações do provedor antes de qualquer uso em produção; (b) escolher um modelo sucessor que entregue
marcações temporais, ou segmentar o áudio localmente para obter os intervalos; (c) trocar apenas
`PARAMETROS_PROVEDOR`/`ClienteOpenAITranscricao`, mantendo as barreiras e o contrato.

### Ordem das barreiras (nenhuma chamada externa antes de todas)
1. Formato declarado `audio` e vínculo do anexo (protocolo, formato, hash e tamanho guardados em `vinculo_anexo`).
2. Leitura limitada (≤ 25 MB), com SHA-256 e tamanho observados comparados aos declarados.
3. Formato real: WAV (RIFF/WAVE) PCM, 1 ou 2 canais, 8 a 48 kHz, com amostras; duração ≤ 600 s. Outros formatos são recusados nesta entrega.
4. **Autorização do servidor** (`PoliticaProcessamentoExterno`): desabilitada por padrão. Com
   `EDUORIENTA_ASR_EXTERNO=fixtures_ficticias`, só sai do servidor o áudio cujo **SHA-256 observado**
   consta do registro `FIXTURES_FICTICIAS` (hoje só a QA-ENT-02). Nome, MIME ou qualquer campo enviado pelo usuário
   não autorizam nada. **Anexos reais permanecem desabilitados** até avaliação institucional e integração com a API06.
5. Credencial `OPENAI_API_KEY` no ambiente do servidor; sem ela → `credencial_ausente`. SDK ausente → `dependencia_ausente`.
6. Chamada, com `timeout` (60 s), `max_retries=0` no SDK e até 2 tentativas (máximo 3) para timeout, conexão,
   limite de requisições e HTTP 5xx, com espera exponencial. Credencial inválida e HTTP 4xx não são repetidos.

### Interpretação da resposta
Texto bruto e tratado preservados. Segmentos com início/fim não numéricos, invertidos, fora da duração
local (+0,5 s de tolerância), fora de ordem ou sem texto são **descartados** (`segmento_invalido`) e
nunca reconstruídos. Sem segmentos válidos → `sem_segmentos` (`parcial`), e nenhum campo pode ser
localizado. Resposta sem `text` ou com tipos inesperados → `provedor_resposta_malformada`.
Métricas (`avg_logprob`, `no_speech_prob`, `compression_ratio`) só classificam o trecho como `incerta`/`sem_fala`.

### Privacidade e logs
Os logs (`eduorienta.ia03.audio`) registram apenas o ID da execução, o tipo de falha, o número da tentativa, o
rótulo da fixture, o tamanho em bytes, o estado e a contagem de segmentos. Nunca registram áudio, transcrição,
credencial, nome original, protocolo ou hash (verificado em teste).

## 4. Contrato e isolamento
- `adaptar_anexo_docx`/`adaptar_anexo_audio` replicam as regras da IA02 corrigidas no PR #47: a falha de
  integridade do extrator (hash/tamanho divergente ou arquivo vazio) vira `ExtracaoV1` de falha válida; um
  resultado aproveitável com integridade divergente, a troca posterior de metadados e a troca posterior do ID são recusados.
- Origem sempre `anexo_particular`; nada é indexado no acervo institucional; não há autenticação paralela à API06.
- A integração operacional com API05/API06 **não** foi feita nem é declarada.

## 5. Testes
- **Simulados (CI)**: `python -m unittest tests.test_ia03_docx tests.test_ia03_audio`. O cliente falso substitui o
  provedor; esses testes **não equivalem** a uma transcrição real.
- **Real controlado (QA-ENT-02)**, fora do CI:
  `EDUORIENTA_ASR_EXTERNO=fixtures_ficticias OPENAI_API_KEY=<chave autorizada> python -m unittest -v tests.test_ia03_audio.TestQAENT02Real`.
  O teste verifica os conceitos `matrícula` e `2027`, os estados `a_confirmar` e a ausência de identificação
  inventada do estudante. Sem credencial, o teste é ignorado e fica **pendente**.

## 6. Dependências
- DOCX: nenhuma (biblioteca padrão).
- Áudio: `openai==3.69.1` (PyPI, `openai/openai-python`), que traz como transitivas `httpx2==2.18.1`,
  `httpcore2==2.18.1`, `jiter==0.19.0`, `sniffio==1.3.1` e `truststore==0.10.5`. É compatível com
  `anyio==4.16.0`, `pydantic==2.14.4` e `typing_extensions==4.16.0`, já fixados, sem alterar versões compartilhadas.
  O SDK só é importado na chamada real.
