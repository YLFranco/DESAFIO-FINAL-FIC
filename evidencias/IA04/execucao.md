# IA04 · Evidências de execução

Data: 15/12/2026. Base: `release` em `ad4e0f0`. Python 3.12.3, ChromaDB 1.5.9. Somente fontes fictícias. Nenhuma chamada real a provedor de embedding.

| Verificação | Resultado |
|---|---|
| Suíte completa, com OCR obrigatório | 589 testes, sem falhas e sem skips |
| Suíte da IA04 isolada | 34 testes, incluídos nos 589 |
| Suíte da IA04 na imagem Docker | 34 testes, sem falhas. UID 10001, raiz somente leitura, sem capabilities e sem rede |
| Volume em `/app/index` | Um contêiner indexou e foi descartado; outro leu os mesmos quatro IDs |
| CLI com o ZIP real e o catálogo atual | Zero fontes autorizadas, zero trechos, zero tokens |
| Contratos, QA01, acervo estrutural, estilo e `pip check` | Sem divergências |
| Mutações em autorização, hash, revogação, limpeza, serviço, ciclo e cache | Detectadas. Serviço e ciclo só após o teste acrescentado |

Reproduzir: `.venv/bin/python -m unittest tests.test_ia04_indice -v`.

Não verificado: qualidade de busca com embeddings reais, conteúdo institucional, VPS e backup/restauração da API10.

## Correções após a auditoria de `fefef1c`

Nove testes de reprodução foram executados na base antes da implementação. Todos expuseram as falhas esperadas. As execuções usaram ChromaDB 1.5.9 local, fontes fictícias, provedor simulado e conexão externa bloqueada.

| Caso | Antes | Depois |
|---|---|---|
| Troca de coleção | A falha de promoção deixou somente a candidata e a consulta retornou `IndiceIndisponivel` após reabrir | A falha antes da troca preservou a coleção, os trechos e a versão após reabrir. A candidata incompleta também foi recusada |
| Revogação em andamento | A fonte revogada ainda podia ser enviada na chamada seguinte ou na repetição após HTTP 429. Vetores em execução ainda eram gravados ou publicados | A revogação bloqueou o envio, a repetição, a gravação e a publicação nos testes. Restaurar a fonte exigiu uma nova indexação |
| Recuperação parcial | A cópia só do Chroma liberou a busca e devolveu a assinatura anterior de cache | Busca e assinatura foram bloqueadas com registro ausente, de outro índice ou anterior ao marco confirmado |
| Catálogo | A releitura liberou o título de uma edição cuja justificativa havia sido removida | A primeira decisão usou a edição validada. A validação seguinte recusou a edição incompleta |
| Recorte vazio | Duas consultas sem vetores elegíveis geraram duas chamadas de embedding | As mesmas consultas retornaram vazias com zero chamadas |

A suíte focada da IA04 passou com **47 testes**. A regressão completa com OCR obrigatório em português passou com **602 testes**, zero falhas e zero skips. A exportação dos **13 contratos v1.0.0** e a verificação do repositório passaram.

## Correção da fila de buscas após a revisão de `26886de`

A trava exclusiva de revogações ficava retida durante toda a chamada HTTP. Os testes usam ChromaDB temporário, fontes fictícias, HTTP simulado e nenhuma conexão externa.

| Caso | Antes | Depois |
|---|---|---|
| Quatro buscas simultâneas, respostas bloqueadas | Uma chamada chegou ao provedor | As quatro chegaram antes de qualquer resposta |
| Revogar F91 com três buscas e uma indexação em andamento | A revogação não terminou com as respostas bloqueadas | Terminou com as quatro operações ainda pendentes |
| Busca nova só com F91, após a revogação | Não avaliado: o teste parou no caso anterior | Vazia, com zero chamadas |
| Indexação antiga liberada com HTTP 429 ou 200 | Não avaliado: o teste parou no caso anterior | Sem nova tentativa, gravação ou publicação, em `sincronizar` e `reconstruir` |
| Revogação confirmada durante a conexão | O corpo foi enviado | O corpo não é enviado |

A suíte focada da IA04 passou com **52 testes**. A regressão completa com OCR obrigatório passou com **607 testes**, zero falhas e zero skips.
