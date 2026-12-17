# Homologação da API11 e UI08 em 17/12/2026

Ambiente `homologacao`, commit `462137c52778e1212d8c52f80cc5a02b31e9b897`, contratos `1.0.0` e n8n `3.6.4`. Os perfis, o aluno e o anexo da rodada são fictícios. A evidência contém somente identificadores de teste e hashes.

| Cenário | Resultado na versão publicada | Evidência |
| --- | --- | --- |
| Acesso externo | Aprovado após o reinício. A raiz, o health da API e o health do Streamlit responderam HTTP 200 em HTTPS. O WebSocket respondeu 101. | [Interface](https://homolog.eduorientamt.tech/) · [Health da API](https://homolog.eduorientamt.tech/health) · [CI da versão](https://github.com/YLFranco/DESAFIO-FINAL-FIC/actions/runs/50055403524) |
| Cidadão | AppTest confirmou entrada, área, revalidação e saída. O chat retornou sem evidência na pergunta de controle. A API registrou o pedido, recebeu o original JSON, mostrou o andamento e respondeu 404 à consulta de resposta ainda sem liberação. | [Recibo do cenário](#persistência-do-protocolo-fictício) |
| Revisor | AppTest confirmou entrada, fila individual, revalidação e saída. A API recebeu a decisão de solicitar complementação na primeira versão da minuta. | [Recibo do cenário](#persistência-do-protocolo-fictício) |
| Gestor | AppTest confirmou entrada, fila gerencial, indicadores, revalidação e saída. A consulta autenticada da fila gerencial retornou HTTP 200. | [Recibo do cenário](#persistência-do-protocolo-fictício) |
| Teclado na demonstração | Tab e Enter registrados em Chromium para os atalhos dos três perfis na demonstração da UI08. | [Registro UI08](../../ui08.md#navegação-e-mensagens) · [Print de foco da demonstração](../issue-31-ui08/qa-c12-foco-teclado.png) |
| Teclado na versão publicada | No Chrome, Tab avançou de Usuário para Senha e a borda de foco ficou visível. A verificação do foco e do Enter dentro das três áreas autenticadas segue pendente. AppTest verifica o fluxo autenticado de interface. | [Formulário publicado](https://homolog.eduorientamt.tech/) |
| Reinício controlado | API, Streamlit e n8n reiniciados na VPS. Os três voltaram saudáveis e os quatro workflows ativos foram preservados. | [Recibo do reinício](#reinício-controlado) |
| Assistente por pergunta, F03 e ambiguidade | Não executado nesta revisão. O #78 estava aberto e fora do SHA servido. Após sua publicação, testar “Até quando posso pedir uma vaga para 2027?” sem selecionar o serviço. Verificar a citação da F03 se a fonte estiver indexada e sustentar a resposta. Perguntar “Até quando posso pedir uma vaga para 2027 e como tiro meu histórico escolar?” e registrar o pedido de esclarecimento. | [PR #78](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/78) · [Health da versão](https://homolog.eduorientamt.tech/health) |

## Persistência do protocolo fictício

A comparação das respostas sanitizadas da API antes e depois do reinício foi idêntica, incluindo o download do original e a trilha visível ao revisor.

| Identificador ou verificação | Antes | Depois |
| --- | --- | --- |
| Protocolo | `LAB-EDU-0001` | `LAB-EDU-0001` |
| Anexo JSON | `9b904dd9-a403-4431-9c79-189d5715c97e` | Mesmo identificador |
| SHA-256 dos bytes baixados | `bb006e80732bfcc177076d4d533291e9a0233e016f93646fc740f2d4a63cc6d3` | Mesmo hash |
| Minuta individual | `80ac639f-184b-46c7-aa83-f0f7e37411b5`, versão 1 | Mesma minuta e versão |
| Decisão | `solicitar_complementacao`, às 13:07:41.887709 UTC | Mesma decisão e instante |
| Situação | `aguardando_complementacao` | Mesma situação |
| Trilha do revisor | 2 eventos. SHA-256 do JSON ordenado `9797145fc3a231c57d1ff28754aa5d6ec3fd0ff3a51371ff578be86813b8d661` | Mesma contagem e hash |
| Consulta de resposta pelo cidadão | HTTP 404, resposta ainda sem liberação | HTTP 404 |

## Reinício controlado

| Serviço | Início anterior em UTC | Início após reinício em UTC | Saúde após reinício |
| --- | --- | --- | --- |
| API | 12:54:30 | 13:08:41 | Saudável |
| Streamlit | 12:54:36 | 13:08:43 | Saudável |
| n8n | 12:54:31 | 13:08:43 | Saudável, quatro workflows ativos |

## Pendências de aceite

A rodada cobre o JSON fictício, o andamento, a decisão de complemento, a persistência e os acessos dos três perfis. Permanecem na [#31](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/31) o foco e a navegação dentro das áreas autenticadas, o caso de arquivo ilegível com complemento no mesmo protocolo, o isolamento com dois cidadãos no ambiente publicado e a entrega da exata versão aprovada. Na [#32](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/32), ficam pendentes os oito formatos na versão publicada, a nova jornada do assistente, o CD automático, o rollback real e a restauração integral. Na [#33](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/33), faltam o aceite final da #32 e a reprodução desta revisão por outro integrante. Custos de provedor e duração das etapas da IA ficaram sem medição nesta rodada.

## Verificação após publicar o PR #78

Ambiente `homologacao`, SHA `c107c2fd95756f098ffd3256ddc49450eebfc0dd`. Na interface publicada, o AppTest com cidadão fictício confirmou o campo de conversa sem seletor, a classificação SED10 para “Até quando posso pedir uma vaga para 2027?” e o pedido de esclarecimento ao acrescentar histórico escolar à mesma pergunta. A consulta autenticada de `LAB-EDU-0001` continuou disponível. A pergunta sobre vagas retornou `sem_evidencia` e zero fontes. A validação da citação da F03 continua pendente. Após a troca, os três endpoints HTTPS retornaram 200 e o WebSocket respondeu 101. [Registro da #32](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/32#issuecomment-7807586071) · [CI do SHA publicado](https://github.com/YLFranco/DESAFIO-FINAL-FIC/actions/runs/50062364734).
