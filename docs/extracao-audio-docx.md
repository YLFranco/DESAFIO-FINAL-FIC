# IA03 — Transcrição de áudio e leitura de DOCX

Issue #12. Branch `feat/12-ia03-audio-docx`.

Situação em 15/12/2026:

- A IA02 (PR #47) e a API06 (#8, PR #50) estão integradas à `release`. O empilhamento temporário sobre `feat/11` terminou.
- A branch foi regularizada: a implementação está no commit `80bf3d4` e o merge `4affe27` trouxe a `release` em `ad4e0f0`
  (API06 a API09 e DAT01).
- DOCX e áudio funcionam sobre anexos guardados pela API06, conforme `tests/test_ia03_api06.py` (seção 5).
- A transcrição real foi executada uma vez e **não atendeu ao gabarito**: a chamada funcionou, mas o ciclo 2027 não foi reconhecido (seção 5).
- Nenhuma rota ou serviço da aplicação dispara a extração. Ver as pendências na seção 9.

Módulos:

| Arquivo | Papel |
|---|---|
| `app/services/documentos/modelos_midia.py` | Artefatos internos (DOCX e áudio), separados dos modelos da IA02 |
| `app/services/documentos/midia.py` | Identidade, hash, tamanho, conferência final do original e adaptação ao contrato v1 |
| `app/services/documentos/docx.py` | Leitor DOCX (biblioteca padrão) e `adaptar_anexo_docx` |
| `app/services/documentos/audio.py` | Adaptador OpenAI (`whisper-1`), política de processamento externo e `adaptar_anexo_audio` |
| `tests/test_ia03_docx.py`, `tests/test_ia03_audio.py` | Testes (cliente simulado no CI; execução real opcional e separada) |
| `tests/test_ia03_api06.py` | Integração com a API06: HTTP, armazenamento privado, autorização e persistência reais |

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

### Formatos efetivamente suportados
**Somente WAV PCM**, com 1 ou 2 canais, 8 a 48 kHz e até 600 s. MP3 e M4A são aceitos no envio pela UI02 e pela API06, mas a
IA03 não os transcreve e devolve `formato_audio_nao_suportado`. A seção 6 trata dessa divergência.
A IA03 admite até 25 MB, mas o limite efetivo é o da API06: 10 MiB por arquivo.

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
   não autorizam nada. **Anexos reais permanecem desabilitados** até avaliação institucional. A conclusão da API06 não muda essa regra.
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
- A IA03 não autentica nem autoriza. Quem a chamar precisa, nesta ordem: autorizar com `autorizar_solicitacao`, conferir o
  original com `ArquivosPrivados.ler`, extrair, adaptar e gravar com `RepositorioOperacional.salvar_extracao`.
- Cada anexo tem UUID próprio. Dois cidadãos que enviem bytes idênticos têm anexos, `documento_id` e extrações independentes,
  e a extração de um não pode ser vinculada ao anexo do outro.
- O original permanece em `RAIZ_PRIVADA/anexos/{UUID}.bin` (arquivo 0600, diretório 0700) e só é lido.
- O texto integral do DOCX e a transcrição existem apenas em memória. O banco recebe somente os campos, alertas e erros de `ExtracaoV1`.

## 5. Testes
- **Simulados (CI)**: `python -m unittest tests.test_ia03_docx tests.test_ia03_audio`. O cliente falso substitui o
  provedor; esses testes **não equivalem** a uma transcrição real.
- **Real controlado (QA-ENT-02)**, fora do CI:
  `EDUORIENTA_ASR_EXTERNO=fixtures_ficticias OPENAI_API_KEY=<chave autorizada> python -m unittest -v tests.test_ia03_audio.TestQAENT02Real`.
  O teste verifica os conceitos `matrícula` e `2027`, os estados `a_confirmar` e a ausência de identificação
  inventada do estudante. Sem credencial, o teste é ignorado.
  **Resultado em 15/12/2026: reprovado.** Detalhes em `evidencias/IA03/execucao.md`, seção 6. O critério não foi afrouxado e o gabarito
  não foi enviado como `prompt`.

- **Integração com a API06 (CI)**: `python -m unittest tests.test_ia03_api06`. Usa Uvicorn, login, upload HTTP, SQLite e
  armazenamento privado reais em diretório temporário, com as fixtures QA-ENT-02 e QA-ENT-05. O provedor é simulado e a
  construção do cliente real da OpenAI derruba o teste. A sequência autorizar, conferir, extrair e gravar é composta pelo próprio
  teste, pois a aplicação ainda não tem um orquestrador.

## 6. Divergência de formatos entre API06 e IA03 (parcialmente tratada)

Comportamento conferido por execução em 15/12/2026. O envio é aceito e a extração posterior falha:

| Entrada | UI02/API06 | IA03 |
|---|---|---|
| MP3, M4A | Aceita (confere só a assinatura inicial) | `falha`, `formato_audio_nao_suportado` (`EXTRACAO_INCOMPLETA`) |
| WAV acima de 600 s | Aceita, se couber em 10 MiB | `falha`, `limite_duracao` |
| WAV fora de 8 a 48 kHz | Aceita | `falha`, `formato_audio_nao_suportado` (`EXTRACAO_INCOMPLETA`) |
| DOCX com mais de 300 membros ou membro com compressão acima de 120:1 | Aceita (até 2048 membros, 50 MiB) | `falha`, `limite_membros` ou `razao_compressao` |

**Impacto**
- A pessoa recebe confirmação do envio e só depois o pedido fica sem transcrição. Gravações de celular costumam ser M4A, portanto
  seria o caso comum com usuários reais.
- WAV longo e DOCX acima dos limites ainda recebem `ARQUIVO_INVALIDO`, embora o tipo do diagnóstico identifique o limite.
- Se a falha for gravada, ela ocupa a única versão de extração do anexo (seção 7). Adicionar suporte depois não permitiria regravar.
- Não há perda do original nem envio externo: o revisor autorizado pode baixar e ouvir o áudio. Como anexos reais não são
  transcritos hoje em nenhum formato, o impacto atual é de expectativa e diagnóstico.

**Recomendação.** A Issue #12 exige transcrição de áudio fictício, limites e diagnóstico de falhas. Não exige MP3 ou M4A, e a fixture
oficial é WAV. A solução proporcional tem três partes, e só a primeira foi aplicada:

1. **IA03 (aplicada):** MP3, M4A e WAV com parâmetros fora do suportado recebem `formato_audio_nao_suportado`, com o código existente
   `EXTRACAO_INCOMPLETA` e orientação para leitura humana. O contrato v1 não mudou. O reconhecimento usa só a assinatura e não atesta
   que o arquivo esteja íntegro. Conteúdo irreconhecível ou WAV corrompido continua `ARQUIVO_INVALIDO`.
2. **UI02 (pendente):** avisar no envio que só WAV de até 10 minutos está previsto para transcrição automática e que MP3/M4A ficam guardados
   para leitura humana. A API06 continua aceitando e guardando os três formatos, sem mudança.
3. **Suporte real a MP3/M4A (fora desta entrega):** tarefa separada, junto da liberação de anexos reais. O provedor aceita os formatos, mas a IA03 precisa
   medir a duração localmente para aplicar o limite e validar os segmentos. Isso pede `ffprobe` na imagem, ou leitor equivalente, e fixtures próprias.

Restringir a API06 a WAV não é recomendado: impediria guardar um original que o revisor consegue ouvir.

## 7. Nova tentativa após falha persistida (a alinhar com o Dev 3)

**Comportamento atual.** `extracoes` tem unicidade em (`anexo_id`, `versao`). Os adaptadores usam `versao` como versão fixa do extrator
(IA02: 3; IA03 e DAT01: 1) e cada execução gera um `id` novo. Assim, o primeiro resultado gravado, mesmo `falha`, bloqueia os
seguintes: `salvar_extracao` levanta `ConflitoPersistencia`. Na IA03, uma falha passageira (timeout, limite do provedor, credencial
ausente, política desabilitada) gravada uma vez impede guardar a transcrição bem-sucedida. A chamada ao provedor já teria ocorrido e
sido cobrada. A falha original permanece intacta. Reproduzido em
`test_comportamento_atual_falha_persistida_impede_gravar_nova_tentativa`.

**Proposta**

| Opção | Mudança | Avaliação |
|---|---|---|
| A. Gravar em `extracoes` só resultados definitivos | O orquestrador registra falhas passageiras como evento e repete; grava ao concluir ou ao esgotar as tentativas | **Recomendada agora.** Sem migração nem mudança de contrato. Exige definir o tipo do evento |
| B. Coluna `tentativa` | Unicidade em (`anexo_id`, `versao`, `tentativa`), com migração nova | Recomendada se a equipe precisar do histórico completo de tentativas. Preserva o significado de `versao` |
| C. Usar `versao` como contador | A persistência atribui a próxima versão | Não recomendada: muda o significado do campo para IA02, IA03 e DAT01 |

Em qualquer opção, a falha anterior não é apagada nem sobrescrita, e a tentativa já gravada deve ser consultada **antes** de chamar o provedor.

Decisões pedidas ao Dev 3: (1) adotar A ou B; (2) nome e conteúdo do evento de falha passageira, sem transcrição nem dados pessoais;
(3) qual resultado vale para as telas quando houver mais de um. Até o acordo, a IA03 não altera a persistência.

Para a opção A, são passageiras: `provedor_timeout`, `provedor_falha_conexao`, `provedor_limite_requisicoes`, `provedor_erro_provedor`,
`provedor_credencial_invalida`, `credencial_ausente`, `dependencia_ausente` e `processamento_externo_desabilitado`. As três
últimas e a credencial inválida dependem de correção do servidor, sem repetição automática. Falhas de formato, integridade e limites são definitivas
para o mesmo arquivo e extrator.

## 8. Dependências
- DOCX: nenhuma (biblioteca padrão).
- Áudio: `openai==3.69.1` (PyPI, `openai/openai-python`), que traz como transitivas `httpx2==2.18.1`,
  `httpcore2==2.18.1`, `jiter==0.19.0`, `sniffio==1.3.1` e `truststore==0.10.5`. É compatível com
  `anyio==4.16.0`, `pydantic==2.14.4` e `typing_extensions==4.16.0`, já fixados, sem alterar versões compartilhadas.
  O SDK só é importado na chamada real.

## 9. Pendências de integração
- Transcrição real fiel ao gabarito. A QA-ENT-02 tem pronúncia sintética aproximada, e o `whisper-1` não reconheceu o ciclo. A equipe
  precisa decidir se gera uma fixture fictícia com fala mais clara (QA01, com novo hash no registro do servidor), avalia outro modelo ou aceita o limite.
- Orquestrador ou rota que execute a extração após o upload, com responsável a definir, e a exibição do resultado nas telas.
- Aviso de formatos na UI02 (seção 6) e nova tentativa após falha (seção 7).
- Avaliação institucional antes de enviar anexos reais a provedor externo.
- Build da imagem Docker com `openai`, a conferir no CI do PR.
