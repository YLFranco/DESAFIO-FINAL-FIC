# Compatibilização dos PRs #70 e #73

A referência do Dev 2 é o commit `dddfca4c5643ea88472452105a8db763aff046b2` do PR #73. A comparação considerou a `release` em `3f24f1c0bd9de220f82068ee86d65fbe8f94e18f` e o PR #70 em `cad3651d570654728a0d8d758ec98752e083b24c`. A candidata foi preparada na branch isolada `feat/70-compat-ia-dev2`.

[PR #70](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/70) · [PR #73](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/73)

## Diagnóstico e resolução

Os dois PRs atendiam pelo n8n e geravam minutas. O #73 reúne o índice ChromaDB, o RAG, as ferramentas tipadas, o processamento de pedidos, os limites, a auditoria e o avaliador. O #70 acrescenta acionamento automático de trabalho persistido e envio da prévia da UI06. A geração consolidada recebe `POST /api/v1/workflows/minutas-gerenciais` e responde `202 {"execucao_id": "..."}`. A chamada antiga do Dashboard enviava para `/api/v1/workflows/gerencial/solicitacoes` e usava o recibo de evento e relatório.

| Arquivo em conflito | Resolução na candidata |
| --- | --- |
| `app/core/config.py` | Configuração do #73 para índice, conectores e credencial de máquina. |
| `app/indicators/sqlite.py` | Leitura consistente do #73. A API usa a mesma transação para conferir a versão e guardar os indicadores da solicitação. |
| `app/main.py` | Montagem das rotas do #73 com a rota interna do despachante. |
| `app/operational/review.py` | Transições e revisão humana do #73. Um anexo novo do mesmo protocolo pode abrir nova minuta, com o histórico preservado. |
| `app/persistence/repository.py` | Idempotência e transações do #73 com o registro do trabalho automático na transação do recebimento da API06. O envio de anexo usa o mesmo registro em `app/operational/files.py`. |
| `contracts/v1/openapi.json` | Export gerado pela aplicação com o retorno `202`, a consulta de andamento e as referências do despachante. |

| Issue | O que conferir na candidata |
| --- | --- |
| [#18](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/18) | O recebimento e o complemento disparam no mesmo protocolo. O webhook da IA07 continua disponível para diagnóstico autenticado. Orientação e extração usam as ferramentas tipadas do #73. Se houver mais de oito anexos, a minuta orienta a conferir os demais originais. |
| [#24](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/24) | Recebimento, complemento e minuta usam o despachante único. Uma reserva expirada libera trabalho interrompido. Falhas transitórias podem repetir dentro do orçamento e um recibo já gravado evita repetição dos efeitos. A decisão humana gera uma nova execução de consulta. |
| [#27](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/27) | O gestor confirma a prévia da UI06 e acompanha o `execucao_id`. O servidor preserva recorte, corte, filtros, indicadores e versão. A nova minuta aparece na fila gerencial da API07 sem revisão registrada. |
| [#30](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/30) | O avaliador continua usando as suítes do índice, RAG e agente. A rodada estrita inclui as verificações HTTP de retomada, minuta e Dashboard. O JSON registra commit, fontes exercitadas, duração e contagens. |

## Demonstração

1. Abra o Streamlit com a API apontada para o ambiente de teste e entre na conta fictícia de gestor provisionada na API06.
2. Em **Dashboard gerencial**, consulte o período, o serviço e a situação. Clique em **Solicitar minuta gerencial** e confira a versão e a cópia do recorte.
3. Clique em **Enviar para gerar minuta**. A interface deve mostrar a solicitação recebida e seu identificador. Mude um filtro e confira se a prévia anterior conserva os dados.
4. Use **Atualizar andamento** após a execução agendada pelo n8n. Confira o identificador e a versão da minuta em **Aguardando revisão gerencial**. O artefato pode ser consultado pela conta de gestor na rota da API07 `GET /api/v1/revisoes/gerencial/{id}/{versao}`.

Ative somente o export agendado `workflows/n8n/ia08_retomada.json` para os disparos automáticos. Os exports da IA07 e da IA09 são pontos de entrada para diagnóstico. A credencial do despachante fica no n8n e corresponde a `EDUORIENTA_N8N_CHAVE_API` no servidor. `OPENAI_API_KEY` configura o provedor do acervo.

## Validação

```sh
python -m unittest discover -s tests -v
python scripts/check_repository.py
python scripts/export_contracts.py --check
python tests/qa01/validar_offline.py
python scripts/avaliar_ia10.py --exigir-integracao
python -m unittest tests.test_ui06 tests.test_ia07_workflow_http tests.test_ia08_retomada tests.test_ia09_workflow tests.test_compat_workflows -v
```

Instale `requirements.txt` e `requirements-ui.txt` e disponibilize o Tesseract com idioma `por` para a suíte completa. A API, a autenticação, o SQLite, a extração de anexos e o motor de indicadores rodam localmente com cadastros fictícios. Os testes de RAG usam acervo fictício e embeddings simulados. O relatório da IA10 registra consumo e custo como não medidos.

Para executar o agendamento com n8n 2.42.5, defina `EDUORIENTA_N8N_BIN` com o caminho do binário e rode `python -m unittest tests.test_n8n_compat -v` em um ambiente de rede local isolada. O teste usa uma API e um n8n em loopback, bancos temporários e credenciais geradas para a fixture. Ele importa os três exports, acelera o intervalo de agendamento para dois segundos e reinicia o n8n com solicitações aguardando despacho. A validação cobre o agendamento local e a persistência.

## Integração e homologação

1. André revisa o PR #73 e o delta da compatibilização sobre o SHA indicado. A revisão em separado permite identificar as contribuições de cada PR.
2. Ao integrar na `release`, partir da versão consolidada do #73 e aplicar o delta isolado da compatibilização. Se o #73 entrar por squash ou com correções, conferir o delta contra a nova base e repetir as verificações.
3. O Dev 2 confirma a seleção do acervo autorizado, os caminhos IA03 ainda pendentes e as evidências de uso real do provedor. O Dev 3 revisa o código, valida o CI da composição e homologa na VPS a credencial do n8n, o acesso à API e as jornadas.

O Dashboard encaminha minutas à fila persistida. A tela autenticada da UI07 está na #28. A validação com credenciais e fontes institucionais e a medição de consumo e custo dependem do ambiente homologado.
