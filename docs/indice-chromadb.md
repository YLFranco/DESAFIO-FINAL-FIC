# IA04 · Índice ChromaDB do acervo autorizado

Índice vetorial persistente para a busca da IA05 (RF04–RF05). Só recebe fontes liberadas pela curadoria da IA01, com texto extraído pela IA02. A F03 está autorizada para o calendário do SED10 no ciclo de 2027. A validação integral do pacote informa as fontes elegíveis.

## Partes

| Arquivo | Função |
|---|---|
| `app/services/indice/chunking.py` | Converte a extração da IA02 e divide em trechos por artigo, capítulo ou anexo |
| `app/services/indice/embeddings.py` | Provedor OpenAI e provedor simulado para fixtures |
| `app/services/indice/indice.py` | Gravação, busca, expurgo e reconstrução no ChromaDB |
| `app/services/indice/revogacoes.py` | Registro persistente de retiradas |
| `scripts/indexar_acervo.py` | Política da IA01 (`PoliticaIA01`) e linha de comando |

Reaproveitado do desafio de IA Generativa: estrutura do índice, agrupamento de parágrafos com sobreposição, provedor de embedding e registro de exclusões. Correções em relação àquela versão: a quebra de parágrafo longo repetia a sobreposição e podia começar no meio de uma palavra; a autorização agora é conferida também na busca; a reconstrução não apaga o índice em uso antes de terminar.

## Autorização

- A decisão de `PoliticaIA01` usa a mesma leitura do inventário que o validador da IA01 conferiu. Só passam fontes `APROVADO`, com decisão completa e sem impedimento. Erro no catálogo bloqueia busca e indexação.
- A indexação extrai do ZIP com âncora SHA-256 e exige o comprovante da IA02. Anexos, inspeções e extrações com falha são recusados.
- Cada trecho fica preso a ID, versão e SHA-256 da edição autorizada. Cada busca relê a política e o registro de revogações. Retirada, troca de edição ou redução de serviço e ciclo valem na consulta seguinte, mesmo com os vetores ainda gravados.
- `revogar` registra o bloqueio antes de tentar remover os vetores. A indexação confere a autorização antes de cada lote ou tentativa de embedding e antes de cada gravação ou publicação. Uma requisição já enviada pode receber a resposta depois da revogação, mas o resultado é descartado. As tentativas seguintes e a publicação de trabalho iniciado antes da retirada ficam bloqueadas para a fonte, mesmo se ela for restaurada nesse intervalo.
- A trava de `revogacoes.lock` é exclusiva e curta. Em cada tentativa, a autorização é conferida antes de abrir a conexão e de novo no início do envio, com a trava retida só até o corpo ser escrito (cada escrita parada é interrompida em 5 s). A espera pela resposta ocorre sem trava: buscas simultâneas não formam fila e a revogação não aguarda o provedor. Confirmada a revogação, nenhum envio novo da fonte começa. A conferência se repete antes de gravar, publicar ou devolver resultados.
- `restaurar` desfaz o bloqueio local. A fonte continua dependendo da IA01. Uma nova sincronização repõe os vetores que foram expurgados.
- Respostas anteriores guardam o próprio `FonteV1` no banco operacional. O índice não altera esse histórico.
- Ainda não existe cache de respostas. A IA05 deve incluir `assinatura_cache(servico, ano_letivo)` na chave de qualquer cache. A assinatura muda com a revogação, a autorização, a alteração do índice ou a correção de metadados de uma fonte no recorte, mesmo antes da reindexação.

## Trechos

800 caracteres com 150 de sobreposição. No desafio anterior, a execução real mais recente com `text-embedding-3-small` (02/11/2026, top-k 4, cinco perguntas) deu:

| Configuração | Acerto | Cobertura de referências | Trechos |
|---|---|---|---|
| 800/150 | 5/5 | 8/10 | 40 |
| 400/80 | 4/5 | 6/10 | 66 |

Uma execução anterior, com outra versão do acervo, empatou em 5/5 e 10/10. A amostra é pequena e de outro acervo. A IA10 deve repetir a comparação com as fontes autorizadas.

Um trecho não atravessa seções, para manter correto o localizador (`Art. 5º, p. 3–4`). Um artigo curto vira um trecho curto. Cada trecho registra fonte, título, órgão, versão, SHA-256, serviços, ciclo, página inicial e final, seção, localizador, parâmetros de divisão, modelo e dimensão. `requer_confirmacao` marca páginas com OCR, alerta ou extração parcial.

O ID combina fonte, página, ordem e um digest da edição, do texto e da configuração. Repetir a sincronização não grava nem chama o provedor. Textos iguais em fontes diferentes geram IDs diferentes.

## Uso

~~~bash
ZIP="../materiais/Acervo_SED10_2027_com_F03.zip"
.venv/bin/python scripts/indexar_acervo.py estado
.venv/bin/python scripts/indexar_acervo.py sincronizar "$ZIP"
.venv/bin/python scripts/indexar_acervo.py reconstruir "$ZIP"
.venv/bin/python scripts/indexar_acervo.py revogar F02 --responsavel "Curadoria" --justificativa "Motivo"
.venv/bin/python scripts/indexar_acervo.py restaurar F02 --responsavel "Curadoria" --justificativa "Motivo"
.venv/bin/python scripts/indexar_acervo.py expurgar
~~~

O destino vem de `EDUORIENTA_INDEX_PATH` (padrão `data/indice`) ou de `--indice`. Com fontes autorizadas, `sincronizar` e `reconstruir` exigem `OPENAI_API_KEY` e enviam o texto dessas fontes à OpenAI. A busca envia o texto da pergunta quando há vetores elegíveis para o serviço e ciclo solicitados.

### Reconstrução e recuperação

A reconstrução grava e confere uma coleção candidata. A IA04 publica `chroma/indice_ativo.json` por substituição atômica e limpa as coleções anteriores depois da publicação. Uma falha antes da troca preserva a coleção e a versão ativas.

`sincronizar` e `expurgar` usam o mesmo caminho. Uma coleção publicada não é alterada: a candidata copia os trechos mantidos, recebe os novos, é conferida e só então substitui a ativa, com ID e versão novos. Após uma queda:

| Momento da queda | Ao reabrir | Recuperação |
|---|---|---|
| Antes da troca da referência | Geração e assinatura anteriores, com o conteúdo anterior completo | Repetir `sincronizar` ou `expurgar`. Os vetores dessa execução são pedidos de novo ao provedor |
| Depois da troca | Geração e assinatura novas, com o conteúdo novo completo | Nenhuma. A próxima escrita remove a coleção antiga |

A próxima escrita também remove candidatas interrompidas e retoma a limpeza dos vetores deixados pelo ChromaDB 1.5.9. Antes de excluir uma coleção do próprio índice, a IA04 consulta os segmentos vetoriais dela e registra a identidade das pastas em `chroma/descarte_pendente.json`. Após a exclusão, só remove uma pasta registrada que continue sendo a mesma e não tenha segmento em uso. Pastas sem origem comprovada, inclusive sobras de versões anteriores sem registro de descarte, ficam para conferência manual. Se o expurgo informar falha, repita a operação. Os testes encerram o processo com `SIGKILL` e simulam falha de remoção sem interromper o host.

A cópia custa tempo e espaço: prever no volume ao menos o dobro do tamanho do índice. Em um ensaio local com 2.250 trechos de 1.536 dimensões, alterar uma fonte levou de 18 a 26 s (antes, 3 s); a carga inicial ficou em 16 s, como antes. As buscas continuam na geração anterior durante a cópia.

A referência vincula a coleção ao ID do registro de revogações e ao histórico confirmado. A IA04 bloqueia busca e assinatura de cache quando o índice existente está sem referência ou sem `revogacoes.json`, quando a referência aponta para dados incompatíveis ou quando o registro restaurado é de outro índice ou anterior ao marco confirmado.

A API10 deve preservar `chroma/` e `revogacoes.json` como conjunto e garantir a restauração do registro mais recente. Um backup antigo dos dois itens, com histórico e referência compatíveis entre si, pode passar pelas verificações locais. A garantia de que nenhuma revogação confirmada ficou para trás depende da API10.

Antes da janela de backup, alinhe com a curadoria uma pausa nas alterações do catálogo e nas decisões de revogação. Emita o marco no índice em uso e guarde-o em controle de mudanças privado separado do pacote. Preserve também a cópia correspondente de `revogacoes.json`. Atualize o marco e preserve o registro a cada decisão posterior. Na recuperação, confirme com a curadoria qual é o marco vigente, inclusive quando a última decisão é posterior ao backup.

~~~bash
umask 077
python scripts/indexar_acervo.py --indice "$INDICE_ATIVO" marco-revogacoes > "$MARCO_NOVO"
~~~

Após perda total do Chroma, coloque o registro de revogações correspondente ao marco vigente em um diretório novo e isolado, com o nome `revogacoes.json`. Use o catálogo vigente da release revisada e obtenha com a curadoria o ZIP exato dessa edição. Execute:

~~~bash
python scripts/indexar_acervo.py --indice "$INDICE_ISOLADO" recuperar "$ZIP_CONTROLADO" \
  --marco-revogacoes "$MARCO_ATUAL_SEPARADO"
python scripts/indexar_acervo.py --indice "$INDICE_ISOLADO" estado
~~~

O comando compara ID, número de eventos e digest de todo o registro antes de abrir o Chroma. O marco precisa vir do controle externo. Usar um marco produzido pelo próprio backup antigo não comprova a vigência. Se faltar o registro ou se houver divergência, retome a conferência com a curadoria. O comando verifica o ZIP mesmo se a autorização vigente deixar o índice vazio. Antes de liberar busca, reabra a cópia com outro processo, confira uma citação e o localizador de uma fonte vigente e confirme que as retiradas permanecem excluídas. Preserve o registro de evidência sanitizado. Trocar modelo ou divisão em um índice em uso continua usando `reconstruir`.

~~~python
indice = IndiceAcervo(read_settings().index_path, EmbeddingOpenAI(), PoliticaIA01())
trechos = indice.buscar(pergunta, servico="SED10", ano_letivo=2027, top_k=4)
~~~

Cada resultado traz `fonte` como `FonteV1` 1.0.0. Nenhum contrato público mudou. `ano_letivo=None` devolve só fontes sem ciclo. A distância apenas ordena: abstenção, conflito e limiar pertencem à IA05.

## Índice de testes

O nome da coleção e os metadados registram a natureza, `operacional` ou `ficticio`. Um diretório não aceita as duas. O índice operacional recusa embedding simulado e qualquer catálogo que não seja `acervo/`. Os testes usam ChromaDB real em diretórios temporários e fontes fictícias. O provedor simulado só conta palavras e não mede qualidade de busca.

## Pendências de integração

| Com | Necessidade |
|---|---|
| API03 #6 | Definir `EDUORIENTA_INDEX_PATH=/app/index` no Compose da VPS. O PR #56 já reserva `shared/chroma:/app/index`, com UID/GID 10001. Dentro dele ficam `chroma/`, `revogacoes.json` e os arquivos de trava |
| API03 #6 | A IA07 (#18) incluiu na imagem os CSVs de `acervo/` e os scripts `validar_acervo.py`, `extrair_acervo_pdf.py` e `indexar_acervo.py`, usados na busca. O PR #60 altera as mesmas linhas de `Dockerfile` e `.dockerignore`: manter os dois blocos |
| API03 #6 | A imagem com ChromaDB ficou com 1,09 GB. Conferir disco da VPS e tempo do CI |
| API03 #6 | Usar volume local. As travas valem entre processos do mesmo host e não foram avaliadas em armazenamento de rede |
| API10 #29 | Preservar o conjunto `chroma/` e `revogacoes.json` e garantir a restauração do histórico de revogações mais recente |
| IA05 #16 | Usar `assinatura_cache`, tratar `IndiceIndisponivel` e `ErroAutorizacao` como indisponibilidade, e não como ausência de evidência |
| IA03 #12 | `requirements.txt` e `pyproject.toml` recebem linhas no mesmo ponto do PR #57. O conflito é textual: manter os dois blocos. As versões em comum são iguais |
| IA01 #4 | Autorizar fontes. Até lá, não há teste com conteúdo institucional nem com embeddings reais |
