# IA03 — Transcrição de áudio e leitura de DOCX

Issue #12. Branch `feat/12-ia03-audio-docx`.

Situação em 15/12/2026:

- A IA02 (PR #47) e a API06 (#8, PR #50) estão integradas à `release`. O empilhamento temporário sobre `feat/11` terminou.
- A branch foi regularizada: a implementação está no commit `80bf3d4` e o merge `4affe27` trouxe a `release` em `ad4e0f0`
  (API06 a API09 e DAT01).
- DOCX e áudio funcionam sobre anexos guardados pela API06, conforme `tests/test_ia03_api06.py` (seção 5).
- A transcrição real **não atende ao gabarito completo**. O `whisper-1` errou o ciclo 2027 nas duas execuções e o `gpt-transcribe`, testado fora do adaptador,
  errou a palavra matrícula (seção 5).
- Nenhuma rota ou serviço da aplicação dispara a extração. Ver as pendências na seção 9.

Em 17/12/2026, `TestQAENT12Real` aprovou a amostra complementar QA-ENT-12 com `whisper-1` no commit `18b32d7`.
O resultado identificou matrícula e 2027 com origem e intervalo, mantendo os campos `a_confirmar`. [Evidência sanitizada](../evidencias/IA03/transcricao-real-qa-ent-12.json)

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
- Linhas excluídas (`w:trPr/w:del`) e células excluídas (`w:tcPr/w:cellDel`) não são lidas, inclusive em tabelas aninhadas. A linha excluída
  continua contando na numeração, portanto as vigentes mantêm o localizador original. Uma célula excluída nunca serve de origem de mescla.
- Continuação de mescla vertical sem origem vigente não fornece texto nem campo. A extração fica `parcial`, com
  `conteudo_nao_suportado:mescla_sem_origem` e o localizador da primeira ocorrência.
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

### Depreciação do `whisper-1` e alternativas
Consulta em 15/12/2026 à documentação oficial ([depreciações](https://developers.openai.com/api/docs/deprecations),
[guia de transcrição](https://developers.openai.com/api/docs/guides/speech-to-text) e
[gpt-transcribe](https://developers.openai.com/api/docs/models/gpt-transcribe)):

| Modelo | Desligamento | Intervalos temporais |
|---|---|---|
| `whisper-1` (atual) | 26/02/2027 | Sim, por segmento ou palavra. É o único que aceita `timestamp_granularities` |
| `gpt-4o-transcribe`, `gpt-4o-mini-transcribe` | 26/02/2027 | Não; `json` é o único formato de resposta |
| `gpt-4o-transcribe-diarize` | 26/02/2027 | Sim, por falante (`diarized_json`). Sai na mesma data, portanto não serve de destino |
| `gpt-transcribe` (substituto recomendado) | Não anunciado | **Não documentados.** Os exemplos oficiais devolvem só texto e idiomas |

**Compatibilidade do `gpt-transcribe`.** Não é troca direta: o parâmetro de idioma passa a ser `languages`, e a resposta documentada não traz
segmentos nem métricas. Com o adaptador atual, o resultado seria `sem_segmentos` e nenhum campo poderia ser localizado.
O caminho possível sem inventar intervalo é segmentar o áudio localmente e usar como origem o intervalo **medido** de cada trecho enviado. Em um áudio
curto como a QA-ENT-02, é o arquivo inteiro, de 0 a 7,525 s, exatamente o localizador previsto no gabarito QA-EXP-02. Sem métricas, a
classificação `incerta`/`sem_fala` precisaria de outro critério.

**Experimento de 15/12/2026** (`evidencias/IA03/execucao.md`, seção 8). Na QA-ENT-02, o `gpt-transcribe` errou 2 de 7 palavras e reconheceu 2027, mas não matrícula. O
`whisper-1` errou 6 de 7 e reconheceu matrícula, mas não 2027. A resposta do `gpt-transcribe` veio sem segmentos e sem métricas, como previsto.

**Estratégia de migração recomendada (não implementada)**
1. Dividir o áudio localmente em trechos contíguos, cortando em silêncios medidos e com duração máxima fixa. Áudio curto segue inteiro.
2. Enviar cada trecho em uma chamada. A origem do campo é o intervalo do trecho, calculado pelas amostras enviadas, e o localizador informa
   "trecho enviado", para não sugerir o instante exato da palavra.
3. Manter todo conteúdo `a_confirmar`, sem rótulo de qualidade, porque o provedor não fornece métricas.
4. Incrementar `VERSAO_EXTRACAO_AUDIO` e registrar `openai:gpt-transcribe` em `metodo`. O contrato v1 já comporta esses valores.

Limites: o intervalo fica menos preciso que o do `whisper-1`, há uma chamada por trecho, e uma palavra cortada na divisão pode se perder. A migração precisa ocorrer
antes de 26/02/2027 e convém validá-la com a fixture adicional proposta à QA01.

### Ordem das barreiras (nenhuma chamada externa antes de todas)
1. Formato declarado `audio` e vínculo do anexo (protocolo, formato, hash e tamanho guardados em `vinculo_anexo`).
2. Leitura limitada (≤ 25 MB), com SHA-256 e tamanho observados comparados aos declarados.
3. Formato real: WAV (RIFF/WAVE) PCM, 1 ou 2 canais, 8 a 48 kHz; duração ≤ 600 s. O tamanho declarado pelo RIFF é conferido antes da
   codificação e limita a leitura: bytes declarados e inexistentes ou bloco incompleto são `audio_corrompido`. Todas as amostras declaradas precisam existir: um
   arquivo truncado é `audio_corrompido`. WAV íntegro em codificação conhecida fora do PCM (IEEE float, A-law, mu-law, ADPCM, MP3) é
   `formato_audio_nao_suportado`. Codificação desconhecida ou estrutura incompleta continua `audio_corrompido`.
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
localizado. Sem nenhum trecho com fala utilizável → `sem_fala_utilizavel`: estado `falha` quando não há texto nem segmentos, `parcial`
quando há segmentos ilegíveis com intervalo real. Resposta sem `text` ou com tipos inesperados → `provedor_resposta_malformada`.
Métricas (`avg_logprob`, `no_speech_prob`, `compression_ratio`) só classificam o trecho como `incerta`/`sem_fala`.

### Evidência textual dos campos
O adaptador recusa, com `ValueError`:
- campo `a_confirmar` apoiado em segmento `ilegivel`; nesse caso só cabe campo `ilegivel`, com valor nulo;
- valor que não conste do texto do segmento de origem, como sequência de palavras inteiras.

A comparação ignora caixa, acentos, pontuação e espaços, e converte números por extenso até 999 999 ("dois mil e vinte e sete" = 2027) e
separador de milhar. Nenhum número atravessa pontuação: "dois. Mil e vinte e sete" não fundamenta 2027. Decimais, como "2027,50", "2027 vírgula um" ou
"2027 e meio", não valem como o inteiro. O mapeador da QA01 usa esta mesma regra. Não corrige erros de reconhecimento nem infere sinônimos: "27" não é aceito a partir de "2027", e um número
dividido entre dois segmentos não fundamenta o valor completo. Constar do texto não confirma o valor: ele segue `a_confirmar`.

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
  **Resultado em 15/12/2026: reprovado nas duas execuções com `whisper-1`.** Detalhes em `evidencias/IA03/execucao.md`, seções 6 e 8. O critério não foi afrouxado e o gabarito
  não foi enviado como `prompt`. O teste agora registra texto, segmentos, métricas e parâmetros antes das asserções.

- **Real controlado (QA-ENT-12)**. A QA01 aceitou os dois registros de escuta e autorizou o SHA-256 exato exclusivamente para `TestQAENT12Real`. O registro desse ensaio está em `tests/test_ia03_audio.py`. [Autorização da QA01](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/12#issuecomment-7807180045)

  Com a política `EDUORIENTA_ASR_EXTERNO=fixtures_ficticias`, a credencial autorizada já configurada no ambiente e o SDK instalado, rode o ensaio no commit candidato ao merge.

  ```sh
  python -m unittest -v tests.test_ia03_audio.TestQAENT12Real
  ```

  O teste falha se o WAV divergir do hash autorizado. A execução externa depende da política habilitada, da credencial configurada no ambiente e do SDK instalado. O ensaio faz uma tentativa com `whisper-1`, confere os conceitos do `QA-EXP-12`, as origens com intervalos e a ausência de identificação do estudante. Registre em `evidencias/IA03/execucao.md` o SHA-256, o commit, a configuração, os diagnósticos e o resultado sanitizado, inclusive em caso de reprovação. A evidência da QA-ENT-02 fica no histórico.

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
oficial é WAV. IA03 e UI02 cobrem o diagnóstico e o aviso para quem envia o anexo.

1. **IA03 (aplicada):** MP3, M4A e WAV com parâmetros fora do suportado recebem `formato_audio_nao_suportado`, com o código existente
   `EXTRACAO_INCOMPLETA` e orientação para leitura humana. O contrato v1 não mudou. O reconhecimento usa só a assinatura e não atesta
   que o arquivo esteja íntegro. Conteúdo irreconhecível ou WAV corrompido continua `ARQUIVO_INVALIDO`.
2. **UI02 (aplicada):** a tela de envio distingue WAV PCM dentro dos limites da transcrição de MP3 e M4A guardados para leitura humana. A API06 aceita e guarda os três formatos. [PR #62](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/62)
3. **Suporte real a MP3/M4A (fora desta entrega):** tarefa separada, junto da liberação de anexos reais. O provedor aceita os formatos, mas a IA03 precisa
   medir a duração localmente para aplicar o limite e validar os segmentos. Isso pede `ffprobe` na imagem, ou leitor equivalente, e fixtures próprias.

Restringir a API06 a WAV não é recomendado: impediria guardar um original que o revisor consegue ouvir.

## 7. Decisões que dependem da equipe (a alinhar com o Dev 3)

### 7.1 Nova tentativa após falha persistida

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
para o mesmo arquivo e extrator. `sem_fala_utilizavel` também é definitiva e pede escuta humana.

### 7.2 Metadados técnicos da transcrição
**Situação.** `ExtracaoV1` guarda método, campos, intervalos, alertas e erro. Parâmetros, versão do SDK, duração, tentativas, métricas por segmento
e a transcrição integral existem só em memória e se perdem ao fim da execução. Não é possível auditar depois por que um trecho ficou incerto.

**Proposta.** (A, recomendada agora) O orquestrador grava no evento `extracao_registrada` um resumo técnico **sem texto**: modelo, parâmetros, SDK,
duração, número de tentativas e contagem de segmentos por qualidade. Não exige migração nem mudança do contrato v1. (B, posterior) Guardar o
artefato completo na raiz privada, como `persistir_anexo` da IA02. Contém a fala da pessoa, portanto exige regra de acesso e retenção.

**Decisão pedida:** o Dev 3 aceita as chaves novas em `detalhes` do evento e a auditoria (API08) pode exibi-las?

### 7.3 Disparo da extração após o upload

A API06 guarda o original e registra o despacho antes de confirmar o upload. O n8n consulta a fila e a IA07 usa a sessão vinculada ao despacho para ler o anexo privado. O DOCX é extraído localmente e sua leitura literal fica na revisão individual, com o localizador de cada parágrafo ou tabela. A decisão e a entrega continuam na revisão humana.

O adaptador de áudio confere integridade, formato e limites no servidor. Para um WAV válido, a minuta registra a necessidade de escuta pelo revisor, que pode baixar o original. Essa pendência fica na minuta para preservar a possibilidade de uma extração futura do mesmo anexo. O fluxo operacional mantém o envio externo desabilitado, mesmo com uma credencial configurada no processo. A autorização do SHA-256 da QA-ENT-12 vale somente para o ensaio controlado.

A API reutiliza o recibo ao repetir o despacho. O cenário `test_upload_docx_e_audio_chega_a_revisao_sem_enviar_original_ao_provedor` cobre upload, revisão, isolamento e ausência de chamada externa pelos mesmos endpoints do n8n.

## 8. Dependências
- DOCX: nenhuma (biblioteca padrão).
- Áudio: `openai==3.69.1` (PyPI, `openai/openai-python`), que traz como transitivas `httpx2==2.18.1`,
  `httpcore2==2.18.1`, `jiter==0.19.0`, `sniffio==1.3.1` e `truststore==0.10.5`. É compatível com
  `anyio==4.16.0`, `pydantic==2.14.4` e `typing_extensions==4.16.0`, já fixados, sem alterar versões compartilhadas.
  O SDK só é importado na chamada real.

## 9. Pendências registradas antes do ensaio complementar
- A QA-ENT-12 aguarda a execução real com credencial autorizada. [Origem e estado do ensaio](../evidencias/IA03/execucao.md#candidata-piper-e-escuta-da-qa01)
- Validar o despacho de DOCX e a pendência de escuta de áudio na homologação da IA07 e da UI02.
- Alinhamento sobre nova tentativa após falha persistida e metadados da transcrição (seção 7).
- Avaliação institucional antes de enviar anexos reais a provedor externo.
