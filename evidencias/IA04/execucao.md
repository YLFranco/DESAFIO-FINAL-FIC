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
