# API01 — Conferência dos contratos com a QA01

Esta entrega estabelece a forma dos dados da API v1. Os exemplos em `app/examples/v1/` são fictícios e podem ser carregados pela interface, pelas ferramentas Python e pelos workflows durante o desenvolvimento. Eles não são respostas institucionais nem autorização de fonte para o RAG.

## Referência da QA01

Fonte desta conferência: [branch QA01, commit 7c89048](https://github.com/YLFranco/DESAFIO-FINAL-FIC/tree/7c890488ac96957b0b41e38ebfeb2bd377f2f180/tests/qa01). Os originais, gabaritos semânticos e a matriz dessa entrega foram preservados. O [roteiro de integração](https://github.com/YLFranco/DESAFIO-FINAL-FIC/blob/7c890488ac96957b0b41e38ebfeb2bd377f2f180/tests/qa01/integracao_api01.md) distingue validação de esquema de execução das jornadas.

| Referência QA01 | Correspondência nos exemplos da API v1 |
| --- | --- |
| `QA-ATOR-A` / `QA-ATOR-B` | Cidadãos fictícios. A aparece como solicitante; o estudante titular é `EST-TESTE-001`. B permanece na referência do recorte agregado. |
| `QA-ATOR-R` / `QA-ATOR-G` | Revisor individual e gestor fictícios, mantidos em suas decisões independentes. |
| `QA-PROT-A` | `LAB-EDU-0001` — solicitação SED10 da cidadã A. |
| `QA-PROT-B` | `LAB-EDU-0002` — solicitação SED10 do cidadão B no recorte de indicadores. |
| `QA-PROT-C` | `LAB-EDU-0003` — solicitação SED04 da cidadã A no recorte. |
| `QA-PROT-D` | `LAB-EDU-0004` — solicitação SED07 do cidadão B no recorte. |
| `QA-ENT-09` / `QA-EXP-09` | Cenário de comprovante ilegível: endereço `null`, com referência à página/campo. |
| `QA-FONTE-01` | Fonte sintética cujo marcador `QA-COR` é `ALFA`; metadados adaptados ao contrato com URL `null`. |
| `QA-IND-01` | Quatro protocolos, taxa de pendência SED10 de 1/2, aprovação individual de 2/3, mediana total de 3 h e mediana ativa de 0,375 h. |

O prefixo `LAB-EDU-` identifica protocolos simulados e não numeração oficial da SEDUC. Os identificadores apresentados nos exemplos não são gerados nem persistidos pela API01.

Há um exemplo canônico para cada um dos 13 contratos de `app.contracts.v1.CONTRACTS`. As fixtures de solicitação, extração, minuta e resposta pública representam momentos diferentes do mesmo roteiro; não formam uma execução persistida. Os outros três protocolos estão representados pelos totais do gabarito, não por registros operacionais criados pela API01.

O anexo exemplifica somente o formato dos metadados: nome, tamanho de 1024 bytes e SHA-256 de 64 zeros são sintéticos, sem correspondência afirmada aos bytes do PDF original. A integridade do arquivo real será conferida pelas tarefas de ingestão. O método de extração é explicitamente `fixture_qa01_sem_extracao_real`.

A fonte mantém os marcadores da QA01; título, versão e data são metadados fictícios de teste. O estado `APROVADO` exemplifica o vocabulário no cenário isolado. Não habilita essa fonte em nenhum acervo real e não substitui a curadoria da #4.

## Conferências executáveis

Execute junto da suíte da API:

```text
python -m unittest discover -s tests -v
```

| Conferência | Evidência em `tests/test_examples.py` |
| --- | --- |
| Cada contrato possui exemplo válido e empacotado | `test_cada_contrato_tem_um_exemplo_empacotado`, `test_todos_exemplos_passam_pelos_modelos_versionados`, `test_exemplos_sobrevivem_a_serializacao_json` |
| Titular estudante, responsável e chave de reenvio | `test_solicitacao_mapeia_estudante_e_responsavel_qa` |
| Ilegibilidade preserva endereço nulo e origem | `test_extracao_qa_exp_09_preserva_endereco_ilegivel_e_origem` |
| Fonte de teste identificada sem URL oficial inventada | `test_fonte_qa_ficticia_nao_inventa_url_oficial` |
| Projeção pública da mesma minuta/versão; minuta pendente não projetada | `test_resposta_publica_corresponde_a_minuta_aprovada_da_mesma_versao`, `test_minuta_pendente_do_exemplo_nao_pode_ser_projetada` |
| Contagens, reenvio, categorias, decisões e denominadores QA-IND-01 | Testes `test_qa_ind_01_*` |
| Recorte vazio e taxas não calculáveis | `test_recorte_vazio_qa_representa_taxa_incalculavel_com_null` |
| Snapshot gerencial e decisão independente | `test_relatorio_preserva_snapshot_dos_indicadores_e_revisao_independente` |
| Erro de arquivo com código, correlação e local | `test_erro_qa_ent_10_tem_codigo_correlacao_e_local` |

A API expressa as durações do gabarito em **minutos**: 180 minutos equivalem a 3 h; 22,5 minutos equivalem a 0,375 h. A unidade acompanha os números. SED04 não tem entrega no gabarito e suas medianas permanecem `null`, com zero observações válidas e uma exclusão.

Os indicadores são dados previamente calculados do gabarito para validar sua representação. As validações de coerência do contrato não implementam o motor de cálculo do dashboard, que pertence à #25. Os testes de invariantes inválidos dos modelos estão em `tests/test_contracts.py`; os testes HTTP e de erro padronizado estão na suíte da API.

## Execução ainda dependente de outras tarefas

Continuam pendentes os testes de autenticação e isolamento (#8), persistência e idempotência (#7), processamento dos oito formatos (#10–#12), RAG e autorização efetiva de fontes (#4, #15, #16), revisão/liberação transacional (#13), workflows n8n (#18), indicadores calculados (#25) e jornadas de interface (#19–#22, #31). A validação de um payload não comprova essas funcionalidades.

A matriz dos 20 casos da QA01 deve manter as jornadas correspondentes como não executadas até que suas dependências estejam implementadas. A API01 fornece exemplos de contrato; não altera os resultados da matriz QA01 nem representa aceite da #3 pelos três desenvolvedores. Dev 1, Dev 2 e Dev 3 ainda devem conferir os contratos e as adaptações antes de concluir o aceite de equipe.
