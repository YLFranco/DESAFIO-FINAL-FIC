# API09 — Indicadores reproduzíveis e cinco pares tabela/gráfico

Entrega de código da [Issue #25](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/25), baseada na `release` 48d73fc e integrada aos códigos da autenticação #8 e da revisão #13. O motor usa Python e aritmética determinística, com `statistics.median`, `Counter` e `zoneinfo`; não utiliza um modelo de linguagem para calcular números. `tzdata==2026.6` está fixada para disponibilizar America/Cuiaba também no Windows, com a mesma versão do manifesto UI.

Esta branch fornece funções puras, leitura consistente de SQLite e rotas montadas em `app/main.py`, após as rotas de revisão, com as dependências reais de identidade e banco da #8. O OpenAPI exportado inclui as duas consultas de indicadores. Não representa publicação na VPS nem execução dos workflows externos de IA/n8n.

Para conferir a composição das entregas Dev 3, a branch também concilia a DAT01
do PR #51 e a auditoria do PR #54, além das dependências #50/#52. A ordem de
integração é #50, #51, #52, #54 e este PR. As alterações próprias dos indicadores
ficam em `app/indicators`, nos testes `test_api09*` e neste documento; os merges
de dependência preservam os commits das outras tarefas.

## Uso e integração

```python
from datetime import datetime, timezone
from app.contracts.v1.models import RecorteV1
from app.indicators.engine import calcular_painel
from app.indicators.sqlite import ler_painel
from app.indicators.views import montar_visoes

recorte = RecorteV1(
    inicio="2026-12-11T00:00:00-04:00", fim="2026-12-13T00:00:00-04:00",
    corte="2026-12-13T00:00:00-04:00", categoria=None, situacao=None,
)
# base é BaseIndicadores imutável com fatos normalizados, sem mensagens/anexos.
painel = calcular_painel(base, recorte, gerados_em=datetime.now(timezone.utc))
indicadores = painel.indicadores()  # nova cópia validada de IndicadoresV1
visoes = montar_visoes(painel)      # todas derivadas do mesmo snapshot

# Fronteira operacional: ator é a identidade resolvida pelo servidor.
painel_sqlite = ler_painel(database, ator, recorte, gerados_em=datetime.now(timezone.utc))
```

Integração já montada em `app/main.py`:

```python
from app.indicators.router import build_indicators_router
from app.operational.dependencies import actor, database
app.include_router(build_indicators_router(actor, database))
```

A factory cria somente `GET /api/v1/indicadores` e `GET /api/v1/indicadores/visoes`. `inicio`, `fim` e `corte` são parâmetros obrigatórios com fuso explícito; `categoria` e `situacao` são filtros opcionais do vocabulário v1. A primeira rota retorna exatamente `IndicadoresV1`. A segunda retorna o mesmo contrato junto de cinco tabelas, cinco especificações Vega-Lite e exclusões agregadas. Respostas usam `Cache-Control: no-store` e `X-Indicadores-Versao`. Não há rota de escrita ou de identidade fornecida pelo cliente.

A dependência autenticada deve recusar ausência de sessão. O adapter revalida usuário ativo e papel `GESTOR` na mesma sessão SQLite que lê os dados; não basta apresentar `perfis={gestor}` em um objeto. Cidadão, revisor individual e usuário com papel revogado recebem 403. O resultado não inclui mensagem, identificador de titular/solicitante, anexo ou protocolo individual. IDs técnicos entram apenas no hash não reversível de versão.

## Coorte, corte e denominadores

- Coorte: protocolos com abertura `inicio <= criada_em < fim` e `criada_em < corte`, filtrados por categoria. Cada protocolo entra uma vez.
- Fotografia: somente eventos com `instante < corte`, em ordem de instante UTC, sequência de origem e ID. Evento exatamente no corte pertence à fotografia posterior. Situação e última decisão são reconstruídas dos eventos; o filtro de situação é aplicado depois dessa reconstrução.
- Fuso: datas do gráfico diário são convertidas por IANA `America/Cuiaba`; períodos históricos de horário de verão não usam um offset fixo. Durações são diferenças entre instantes UTC, em minutos.
- Dias sem abertura no intervalo solicitado aparecem com zero. Quando o corte antecede o fim do período, apenas fatos anteriores ao corte entram nos totais; os dias restantes do período solicitado permanecem sem contagem.
- Recebimentos: todos os eventos de recebimento reconhecidos antes do corte dos protocolos incluídos na coorte, inclusive replays. Não são contados anexos, complementos, entregas ou tentativas que falharam antes de confirmar a criação. `reenvios = recebimentos - protocolos distintos`.
- Taxa documental SED10: número de protocolos SED10 com pelo menos uma pendência documental ainda aberta dividido pelo total de protocolos SED10 do recorte. Duas pendências no mesmo protocolo contam uma vez no numerador da taxa e duas na tabela de motivos.
- Taxa de aprovação: últimas decisões individuais aprovadas divididas por últimas decisões aprovadas + reprovadas. Solicitações sem decisão e decisões de correção/complementação ficam fora desse denominador, mas aparecem na tabela. Revisões gerenciais não entram.
- Denominador zero resulta em `valor=null`; numerador zero com denominador positivo resulta em `valor=0`. Zero não substitui um tempo sem amostra.

O gabarito QA01 tem quatro protocolos em cinco recebimentos, uma repetição, taxa documental SED10 `1/2`, aprovação `2/3`, duas entregas, mediana total `180` minutos e ativa `22,5` minutos. Os testes usam os CSVs originais como entrada e leem o gabarito independente somente para comparar resultados; produção não importa `tests/qa01/validar_offline.py` nem saídas esperadas.

## Tempos e exclusões

Tempo total vai da abertura à entrega vigente antes do corte. Um protocolo atualmente reaberto não é contado como respondido por ter uma entrega antiga. Se for entregue novamente, a entrega mais recente no corte define o tempo total; o processamento ativo acumula os intervalos anteriores até essa entrega.

Tempo ativo soma pares explícitos de início/fim de processamento. Nas transições API07, entrar em `em_processamento` inicia um intervalo e sair desse estado o encerra. Não se utiliza `atualizada_em - criada_em`, horário atual ou tempo de espera em revisão/complementação como aproximação. Os aliases tabulares permitem início/fim de processamento explícitos.

Protocolos sem entrega ficam fora das duas medianas. Entrega sem intervalos comprovados, início sobreposto ou fim sem início excluem somente a amostra ativa; o tempo total comprovado pode continuar válido. O contrato registra contagens válidas/excluídas globalmente e por serviço. `/visoes` detalha quantidades por categoria e motivo, sem protocolo individual: `total_sem_entrega`, `ativo_sem_entrega` e `ativo_intervalos_ausentes_ou_invalidos`.

Eventos anteriores à abertura, transições com estado anterior incompatível, entrega sem marco `respondida`, situação respondida sem entrega, pendência sem identificação/motivo, resolução sem abertura ou estado de complementação sem pendência instrumentada invalidam o recorte com diagnóstico explícito. Não se devolve um agregado que esconda essas inconsistências.

## Contrato de eventos para #8 e #13

Fatos da solicitação: `protocolo`, `categoria` e `criada_em` são os fatos imutáveis da abertura. O adapter não usa a situação atual como situação histórica. Se o snapshot atual já era vigente antes do corte e diverge do último evento conhecido, ele apenas comprova uma lacuna e causa `estado_sem_evento_historico`; não fornece um estado substituto ao cálculo.

| Evento persistido | Campos em `detalhes` consumidos |
| --- | --- |
| `solicitacao_recebida` | `chave_idempotencia`, `reenvio` booleano |
| `situacao_alterada`, `processamento_alterado`, `minuta_registrada` | `situacao_anterior`, `situacao_nova`; metadados de pendência quando aplicáveis |
| `decisao_humana_individual`, `revisao_individual` | `decisao` explícita do vocabulário v1 |
| `resposta_entregue` | Marco temporal da entrega; o estado respondida precisa estar no histórico |

Toda criação confirmada deve registrar um `solicitacao_recebida` com `reenvio=false`; cada replay confirmado registra outro com a mesma chave e `reenvio=true`. O registro deve ocorrer na mesma transação idempotente, inclusive no caminho de replay. O evento único `solicitacao_criada` não prova quantos reenvios houve. Se o histórico não foi instrumentado, o adapter responde `recebimentos_nao_instrumentados`, sem presumir um recebimento.

Metadados de pendência: `pendencia_id` estável, `motivo`, `pendencia_acao` igual a `abertura` ou `resolucao`. O motivo técnico `complementacao_documental` é normalizado para `documental`; outros motivos são mantidos. Entrar em `aguardando_complementacao` exige evento de abertura identificado. Saída de complementação deve resolver a mesma identidade de pendência. Justificativa humana não deve sobrescrever o motivo técnico.

Eventos de anexos, auditoria de IA, fontes, edição e revisão gerencial são ignorados nas contagens dessas métricas. Eventos reconhecidos como estado/decisão/pendência exigem seus dados e não são ignorados silenciosamente quando incompletos. O adapter tabular `base_de_registros(envios, eventos)` aceita aliases `protocolo_referencia`, `servico`, `aberto_em`, `chave_reenvio` e os marcadores semânticos da QA01; não abre arquivos nem conhece caminhos/gabaritos de teste.

## Consistência, versão e cinco pares

`ler_painel` lê identidade, coorte e eventos dentro de uma única `Database.session()`, que usa transação de leitura SQLite. Um receipt concorrente não altera metade do mesmo resultado: aparece somente no próximo snapshot. A sessão não grava dados. Limites técnicos por consulta: até 100 mil protocolos, um milhão de eventos e período de até dez anos. Limite excedido ou histórico incompleto produz HTTP 409 `EXTRACAO_INCOMPLETA` com código de diagnóstico sanitizado; banco indisponível produz 503.

O motor recebe `gerados_em` explicitamente e não consulta relógio. `versao_dados` é `api09-v1/<sha256>` do recorte e dos fatos ordenados utilizados. A versão independe da ordem recebida, de repetições idênticas dos mesmos IDs e do instante de geração. Conflitos sob um mesmo ID de evento/protocolo geram diagnóstico. O painel conserva o contrato como JSON imutável, e cada consumidor recebe uma cópia validada; uma minuta gerencial pode guardar exatamente esse snapshot para reprodução.

| Tabela | Especificação Vega-Lite |
| --- | --- |
| Volume diário | Linha com dias sem abertura em zero |
| Serviço × situação | Barras empilhadas por situação |
| Pendências por motivo | Barras horizontais |
| Últimas decisões individuais | Barras por decisão, incluindo ausência e zeros |
| Medianas por serviço | Barras agrupadas de total/ativo em minutos |

Todos os gráficos incorporam literalmente os registros da tabela correspondente em `data.values`, com versão e recorte em `usermeta`. Não existe URL externa de dados nem recomputação separada no gráfico. A tabela de tempos mantém `null` e as contagens de amostra; o gráfico filtra valores `null`. As specs podem ser renderizadas pelo suporte Vega-Lite já disponível no Streamlit/Altair, sem novo framework ou pacote de gráficos no backend.

## Conferência executável

```text
python -m unittest discover -s tests -p "test_api09*.py" -v
python scripts/check_repository.py
python -m unittest discover -s tests -q
```

Testes específicos cobrem QA01 e seus três recortes, limites exclusivos de período/corte, última decisão, repetição/conflito, amostra ativa inválida, cinco pares com os mesmos dados/filtros, fuso histórico, SQLite real e receipt concorrente, fluxo persistido com o contrato API07, papel revogado e HTTP real com uvicorn em porta temporária. Os testes da factory usam `FastAPI` isolado com identidade simulada. Um teste integrado separado usa `create_app(Settings(database_path=temporário, private_path=temporário))`, provisionamento e login reais da #8, quatro solicitações e um replay criados pelo repositório com receipts, processamento e decisões/entregas gravados pelos serviços #13. Sem adicionar outro router à aplicação integrada, comprova cidadão/revisor 403, gestor 200, cinco pares iguais às tabelas e totais `4/5`, taxas `1/2` e `2/3`, medianas `180/22,5` minutos. O cenário integrado mantém `reprovada` como situação canônica da decisão API07; o adapter tabular preserva o alias `em_correcao` do gabarito QA01, sem alterar seus originais.

Execução local com Python 3.12.14: 22 testes API09 aprovados, incluindo autenticação integrada. A árvore com API06/API07 executou 379 testes sem falhas. A composição final com DAT01 e API08 executou **425 testes sem falhas, com 44 skips** de interface por Streamlit ausente. Estilo e OpenAPI exportado foram conferidos. Os skips não são apresentados como validação visual da UI ou execução na VPS; o CI Linux deverá executar também as dependências da interface. O servidor HTTP de teste é encerrado antes de fechar a conexão SQLite e remover o diretório temporário, inclusive no Windows.
