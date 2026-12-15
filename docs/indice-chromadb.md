# IA04 · Índice ChromaDB do acervo autorizado

Índice vetorial persistente para a busca da IA05 (RF04–RF05). Só recebe fontes liberadas pela curadoria da IA01, com texto extraído pela IA02. Hoje nenhuma fonte institucional está autorizada, então o índice operacional fica vazio.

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

- `PoliticaIA01` chama o validador da IA01. Só passam fontes `APROVADO`, com decisão completa e sem impedimento. Erro no catálogo bloqueia busca e indexação, sem apagar nada.
- A indexação extrai do ZIP com âncora SHA-256 e exige o comprovante da IA02. Anexos, inspeções e extrações com falha são recusados.
- Cada trecho fica preso a ID, versão e SHA-256 da edição autorizada. Cada busca relê a política e o registro de revogações. Retirada, troca de edição ou redução de serviço e ciclo valem na consulta seguinte, mesmo com os vetores ainda gravados.
- `revogar` bloqueia a fonte e remove os vetores. O registro fica em `revogacoes.json`, fora do Chroma, e sobrevive à reconstrução. `restaurar` desfaz só esse bloqueio: a fonte continua dependendo da IA01 e de nova sincronização.
- Respostas anteriores guardam o próprio `FonteV1` no banco operacional. O índice não altera esse histórico.
- Ainda não existe cache de respostas. A IA05 deve incluir `assinatura_cache(servico, ano_letivo)` na chave de qualquer cache: ela muda com revogação, autorização ou alteração do índice.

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
ZIP="../materiais/Pesquisa sobre o Orgão-20261212T190153Z-1-001.zip"
.venv/bin/python scripts/indexar_acervo.py estado
.venv/bin/python scripts/indexar_acervo.py sincronizar "$ZIP"
.venv/bin/python scripts/indexar_acervo.py reconstruir "$ZIP"
.venv/bin/python scripts/indexar_acervo.py revogar F02 --responsavel "Curadoria" --justificativa "Motivo"
.venv/bin/python scripts/indexar_acervo.py restaurar F02 --responsavel "Curadoria" --justificativa "Motivo"
.venv/bin/python scripts/indexar_acervo.py expurgar
~~~

O destino vem de `EDUORIENTA_INDEX_PATH` (padrão `data/indice`) ou de `--indice`. Com fontes autorizadas, `sincronizar` e `reconstruir` exigem `OPENAI_API_KEY` e enviam o texto dessas fontes à OpenAI. A busca envia o texto da pergunta.

Para reconstruir após perda total: recuperar `revogacoes.json` do backup, obter o ZIP controlado com a curadoria e executar `reconstruir`. Sem esse arquivo, refazer as revogações antes de liberar a busca. Trocar modelo ou divisão também exige `reconstruir`.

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
| API03 #6 | A imagem só copia `app/`. A busca no contêiner precisa também de `acervo/` e dos scripts `validar_acervo.py`, `extrair_acervo_pdf.py` e `indexar_acervo.py`. `Dockerfile` e `.dockerignore` não foram alterados, para não conflitar com o PR #56 |
| API03 #6 | A imagem com ChromaDB ficou com 1,09 GB. Conferir disco da VPS e tempo do CI |
| API03 #6 | Usar volume local. As travas valem entre processos do mesmo host e não foram avaliadas em armazenamento de rede |
| API10 #29 | Incluir `revogacoes.json` no backup. Ao restaurar, não substituir um registro mais novo por um antigo |
| IA05 #16 | Usar `assinatura_cache`, tratar `IndiceIndisponivel` e `ErroAutorizacao` como indisponibilidade, e não como ausência de evidência |
| IA03 #12 | `requirements.txt` e `pyproject.toml` recebem linhas no mesmo ponto do PR #57. O conflito é textual: manter os dois blocos. As versões em comum são iguais |
| IA01 #4 | Autorizar fontes. Até lá, não há teste com conteúdo institucional nem com embeddings reais |
