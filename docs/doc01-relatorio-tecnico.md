# DOC01 · Relatório técnico do EduOrienta MT

A versão de referência é `9130de3d5d130e7554d526b0ea1a5859a35c27ea`, conferida em 15/12/2026. O recorte demonstra a conferência acadêmica de documentação de matrícula de 2027 (SED10). As regras, os limites do atendimento e o mapeamento completo de RF01 a RF12 estão na [CTX01](contexto-mvp.md). A reprodução e a ficha de aceite estão no [roteiro da DOC01](doc01-roteiro-demonstracao.md).

## Arquitetura verificada na versão de referência

~~~mermaid
flowchart TD
    UI["Streamlit"] -->|Saúde e autenticação| API["FastAPI e contratos v1"]
    API -->|Sessões, protocolos e versões| SQL["SQLite operacional"]
    API -->|Originais autorizados| ARQ["Armazenamento privado"]
    API -->|Consulta agregada| IND["Cálculo determinístico"]
    IND -->|Fatos do recorte| SQL
~~~

O Streamlit oferece login pela API06 e, em ambiente local, entrada com perfis QA01. O servidor resolve a identidade e autoriza as operações por papel e vínculo. Os estados das jornadas demonstrativas ficam na sessão do Streamlit, que usa fixtures para protocolos, revisões e indicadores. A integração das operações das áreas avança nas respectivas issues. Os testes de HTTP, persistência, OCR e indicadores usam processos locais e dados fictícios próprios. [Arquitetura da API e contratos](api01.md) · [Manual dos perfis](manual-uso.md)

### Ferramentas, contratos e permissões

| Operação | Implementação conferida | Fronteira |
| --- | --- | --- |
| Registrar, consultar e anexar | `/api/v1/solicitacoes`, `SolicitacaoCriarV1`, `SolicitacaoV1`, `AnexoV1` | Cidadão com vínculo verificado, revisor ativo nas consultas previstas. O servidor valida identidade, original e idempotência. [API06](api06.md) |
| Extrair e validar | Leitura Python para texto, JSON, CSV e XLSX. Texto, tabelas e OCR para PDF. `ExtracaoV1` registra campo, estado e origem. | O chamador autoriza o anexo. PDF ilegível preserva origem e ausência de valor. [DAT01](dat01.md) · [IA02](extracao-pdf-ocr.md) · [Áudio e DOCX #12](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/12) |
| Recuperar orientação | `FonteV1` e `RespostaRAGV1` com exemplos fictícios incluindo abstenção | A simulação usa fontes QA. Busca no índice, validação por ciclo e retorno com fontes dependem da [IA04 #15](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/15) e da [IA05 #16](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/16). [UI04](ui04.md) |
| Decidir e liberar | `/api/v1/revisoes`, hash e versão em exame. `RespostaPublicaV1` deriva da versão individual aprovada. | Revisor na fila individual, gestor na gerencial. A consulta da resposta exige vínculo ativo com o protocolo. [API07](api07.md) |
| Consultar indicadores | `GET /api/v1/indicadores` e `GET /api/v1/indicadores/visoes`, `IndicadoresV1` | Gestor ativo. Cinco pares de tabela/gráfico usam o mesmo recorte de dados agregados, com tempos em minutos. [API09](api09.md) |
| Auditar e retomar | Eventos vinculam execução, etapa, resultado e versão. A retomada transacional da API08 cobre o banco operacional. | Consultas de auditoria separadas por perfil. A coordenação de efeitos externos é parte da [IA08 #24](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/24). [API08](api08.md) |

As entradas, saídas e os erros v1 estão nos [schemas e OpenAPI exportados](../contracts/v1). Para a função do agente, extração, validação e consulta retornam dados tipados. Encaminhar uma minuta à fila é a etapa prevista no workflow de atendimento [#18](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/18) e no workflow de minuta gerencial [#27](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/27).

### PEAS previsto para o coordenador no n8n

A especificação abaixo consolida a fronteira de responsabilidade para a [IA06 #17](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/17). A validação das ferramentas expostas ao coordenador, de suas credenciais de serviço e da execução do workflow compõe o aceite da integração.

| Elemento | Especificação e conferência |
| --- | --- |
| **Desempenho** | Comparar extração e origem por campo com o gabarito (QA-C01–C08), fundamentação e abstenção (QA-C13–C15), ausência de entrega anterior à aprovação (QA-C17) e contagem de duplicatas na retomada (QA-C20). Registrar latência por etapa, tentativas e consumo por execução. |
| **Ambiente** | Atendimento por evento de solicitação persistida ou pedido com recorte gerencial. Dados operacionais privados, acervo autorizado por ciclo e papéis de cidadão, revisor e gestor. |
| **Atuadores** | Chamar ferramentas tipadas de extração, validação, recuperação restrita, consulta e indicadores. Produzir proposta fundamentada e encaminhar a versão para a fila correspondente. Aprovação, liberação e administração de permissões são operações humanas controladas pela API. |
| **Sensores** | Evento autenticado, metadados do protocolo/anexo, resultado e origem da extração, fontes com versão e localizador, snapshot de indicadores, estado e erros padronizados. Texto de anexos entra como dado. |

O percurso integrado a homologar parte do protocolo persistido, passa por extração e consulta autorizada, gera uma versão para conferência humana e libera o resultado pela API após a aprovação. No percurso gerencial, a entrada da redação é uma cópia do recorte calculado. A decisão gerencial incide sobre o relatório agregado. [Casos de aceite](../tests/qa01/casos_de_aceite.md) · [Avaliação integrada #30](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/30)

### Acervo e indexação

A curadoria controla fonte, versão, vigência, serviço, ciclo, hash da cópia e conflitos. A validação estrutural desta rodada encontrou 15 fontes cadastradas, todas pendentes, e zero elegíveis para SED10/2027. A execução integral do catálogo usa o ZIP controlado e o procedimento da curadoria. Anexos, pedidos e gabaritos QA01 permanecem fora do acervo institucional. [Curadoria e validação](../acervo/CURADORIA.md) · [Inventário](../acervo/inventario_fontes.csv)

A indexação prevista pela IA04 exige elegibilidade confirmada e usa trechos vinculados a documento, versão, ciclo, serviço e página ou seção. A evidência de aceite deve registrar reindexação sem duplicação, retirada de autorização e reconstrução ou persistência do índice. Para falta ou conflito de fonte, usar a abstenção prevista e encaminhar à revisão. [Índice #15](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/15) · [RAG #16](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/16) · [Fonte de exemplo](../app/examples/v1/fonte.json)

## Evidências e exemplos

| Requisitos | Evidência da versão ou de rodada identificada |
| --- | --- |
| RF01–RF04 · Solicitações e documentos | [Originais e gabaritos QA01](../tests/qa01/LEIA_ME.md), [extração v1](../app/examples/v1/extracao.json), [complemento local](evidencias/issue-31-ui08/qa-c09-complemento.png), [persistência no CI](https://github.com/YLFranco/DESAFIO-FINAL-FIC/actions/runs/49695731950) |
| RF05–RF06 · Fontes e atendimento | [Exemplo da resposta RAG](../app/examples/v1/resposta_rag.json), [fonte fictícia na UI](evidencias/issue-21-ui04/qa-c13-resposta-com-fonte.png), [consulta de outro titular recusada na UI08](evidencias/issue-31-ui08/qa-c12-consulta-negada.png) |
| RF07–RF08 · Painel e recorte | [Indicadores QA-IND-01](../app/examples/v1/indicadores.json), [gabarito](../tests/qa01/gabaritos/indicadores.json), [painel](evidencias/issue-26-ui06/qa-c18-dashboard-recorte-geral.png), [minuta gerencial](../app/examples/v1/relatorio_gerencial.json) |
| RF09–RF10 · Revisões por versão | [Minuta individual](../app/examples/v1/minuta_individual.json), [decisão individual](../app/examples/v1/revisao_individual.json), [resposta pública](../app/examples/v1/resposta_publica.json), [decisão gerencial](../app/examples/v1/revisao_gerencial.json), [trilha gerencial simulada](evidencias/issue-31-ui08/qa-c19-trilha-gerencial.png) |
| RF11–RF12 · Coordenação e retomada | [Auditoria e recuperação SQL](api08.md), [testes](../tests/test_audit.py) e [QA-C20](../tests/qa01/casos_de_aceite.md#qa-c20--ferramentas-auditoria-e-retomada). A evidência do workflow e da VPS segue nas [#24](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/24), [#30](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/30) e [#32](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/32). |

A [matriz QA01](../tests/qa01/matriz_aceite.csv) acompanha o esperado por caso. A rodada histórica de 390 testes usa a composição reproduzível do PR #49, identificada no [relatório UI08](ui08.md). As capturas daquela rodada mantêm os resultados associados à sua própria versão.

## Execução local, uso de IA e medições

Medição em cópia isolada com Debian 13 x86_64, Python 3.12.16, Streamlit 1.68.0 e Tesseract 5.5.0 com `por` obrigatório. O idioma foi disponibilizado pelo [tessdata_fast 4.1.0](https://github.com/tesseract-ocr/tessdata_fast/tree/4.1.0). Os comandos de teste estão no [README](../README.md).

| Verificação | Observado em 15/12/2026 |
| --- | --- |
| Suíte completa `unittest discover -s tests -v` | 566 aprovados, zero ignorados. 59,611 s no contador do unittest e 67,683 s de tempo decorrido do processo, incluindo inicialização. |
| Validador QA01 | 6 aprovados em 0,024 s. |
| Dependências, contratos e repositório | Dependências compatíveis, 13 contratos v1.0.0 conferidos, 106 arquivos Python conferidos e zero exports n8n. |
| Inicialização e saúde | Migração aplicada em SQLite temporário. FastAPI e Streamlit iniciados em loopback. `/health` confirmou `local`, o SHA e os contratos 1.0.0. O catálogo respondeu e o health check do Streamlit retornou `ok`. Uma conta fictícia provisionada entrou pela API06 com o perfil esperado. Após logout, a API recusou a sessão revogada. |
| CI do mesmo SHA | Testes e contêiner com persistência e OCR aprovados. Publicação ignorada. [Execução do Actions](https://github.com/YLFranco/DESAFIO-FINAL-FIC/actions/runs/49695731950) |

O processamento real exercitado nesta rodada inclui OCR local em português, leitura de arquivos, validação, persistência e cálculo de indicadores por código. A redação e a orientação das jornadas Streamlit usam exemplos fictícios. Foram feitas **zero chamadas a modelos externos pela aplicação** nessa execução, portanto não houve cobrança de chamadas de IA do projeto para esses testes. O tempo informado mede a suíte, e o custo de infraestrutura local, o tempo/custo de LLM, embeddings e VPS seguem como **não medidos nesta rodada**.

Para a avaliação integrada, vincule cada medição ao caso, ao commit, ao identificador de execução e às versões de dados, modelo e prompt. Registre duração do workflow e de suas etapas, tentativas, chamadas, tokens de entrada/saída quando disponíveis e valor cobrado com moeda e período de referência. Registre uma medição ausente como “não medido”. [IA08 #24](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/24) · [IA10 #30](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/30)

### Reprodução independente

André reproduziu o roteiro do PR #61 em uma cópia limpa do commit `9130de3d5d130e7554d526b0ea1a5859a35c27ea`. Em um contêiner Linux, passaram 566 testes em 36,616 s, seis verificações QA01, a conferência dos 13 contratos e a validação estrutural do acervo. No Windows com Chrome, conferiu conexão com a API, navegação por teclado com foco visível e retorno à tela Entrar. As jornadas manuais usaram os perfis fictícios.

No Windows com pasta temporária curta, a suíte teve 559 testes aprovados, seis ignorados (cinco de OCR e um de link simbólico) e um erro de permissão na criação de link simbólico (WinError 1314). A reprodução completa da suíte foi feita no Linux. Os downloads, o reinício e a jornada implantada seguem na validação da #32. [Parecer de reprodução](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/61#pullrequestreview-6376092341)

### Candidata das jornadas autenticadas

O PR #74, no commit `34f1d755385db69893aea4d81c7689f2d43dcfb1`, reúne o envio de anexos, o acompanhamento do protocolo, a orientação geral via n8n e as filas individual e gerencial. Passaram 745 testes da suíte local, 159 verificações da IA10 e seis verificações offline da QA01. No CI do mesmo SHA passaram os testes e a verificação do contêiner com persistência. [Candidata integrada](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/74) · [CI da candidata](https://github.com/YLFranco/DESAFIO-FINAL-FIC/actions/runs/49960644107)

O ensaio local usou identidades, anexos e fontes fictícias, SQLite temporário, ChromaDB com embeddings de teste e n8n 2.42.5 em loopback. A execução na VPS e as medições no ambiente de destino seguem para a homologação da #32. A consulta institucional depende do índice construído com as fontes liberadas pela curadoria.

## Limites, riscos e aceite restante

| Risco ou lacuna | Controle e evidência esperada |
| --- | --- |
| Campo ilegível, fonte restrita, conflitante ou de outro ciclo | Preservar a origem do campo ausente, bloquear fonte inelegível e exigir conferência humana antes de liberar. QA-C09 e QA-C13–C17. |
| Confundir sessão fictícia com pedido entregue | Usar os perfis de demonstração em `local`. Examinar a projeção simulada na UI e a entrega autorizada na jornada integrada. |
| Reenvio após falha ou perda de dados em reinício | Conferir os identificadores, o hash e a versão, o limite de tentativas e os efeitos já gravados. Restauração e recuperação no ambiente implantado seguem no [aceite #32](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/32). |
| Expor originais, dados pessoais ou credenciais nas evidências | Usar dados QA, verificar o conteúdo de capturas e logs e preservar os conteúdos privados em seus ambientes de acesso autorizado. |

O PR #61 já registra a reprodução independente do roteiro local. A conclusão da [DOC01 #33](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/33) aguarda as evidências de homologação da #32 e a revisão final. A ficha de reprodução identifica cada caso como aprovado, falhou, não executado ou limitação. [Roteiro e ficha](doc01-roteiro-demonstracao.md)

## Publicação em homologação em 17/12/2026

O commit `bc1fb79129599ea86b49d084c3e1254f0eee365b` entrou na `release` pelo PR #74 e inclui o PR #73. O CI da `release` registrou 743 testes aprovados, dois ignorados, 13 contratos, seis verificações offline da QA01 e cinco testes de OCR na imagem. [CI da release](https://github.com/YLFranco/DESAFIO-FINAL-FIC/actions/runs/49971229518)

Uma consulta HTTPS externa, sem autenticação, recebeu HTTP 200 na interface, no health check do Streamlit e no `/health` da API. A API informou o SHA acima, ambiente `homologacao` e contratos `1.0.0`. André registrou na #32 a conferência de três perfis pelo AppTest, quatro workflows ativos no n8n 3.6.4 e a abstenção do chat com o índice institucional vazio. [Interface](https://homolog.eduorientamt.tech/) · [Saúde da API](https://homolog.eduorientamt.tech/health) · [Registro da #32](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/32)

O aceite da #32 ainda inclui jornadas manuais autenticadas de outra rede, teclado e tela pequena, processamento e download dos oito formatos, consulta com fontes liberadas pela curadoria e recuperação após reinício, rollback e restauração. A revisão final da DOC01 e o encerramento da #33 dependem desse registro.

## Verificações da versão publicada após o reinício

A API respondeu em `homologacao` no SHA `462137c52778e1212d8c52f80cc5a02b31e9b897`. Foram confirmados contratos `1.0.0`, n8n `3.6.4` e quatro workflows ativos. Na verificação externa, a interface e os dois endpoints de saúde responderam HTTP 200 por HTTPS, com WebSocket 101. [CI da versão](https://github.com/YLFranco/DESAFIO-FINAL-FIC/actions/runs/50055403524) · [Matriz registrada na #32](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/32#issuecomment-7807022691).

O AppTest na VPS verificou entrada, área do perfil, revalidação e saída de cidadão, revisor e gestor. Com o JSON fictício do protocolo `LAB-EDU-0001`, foram conferidos o andamento do cidadão, o download e a decisão de complemento do revisor. O original baixado, a trilha, a minuta e a decisão coincidiram antes e depois do reinício de API, Streamlit e n8n. A resposta ao cidadão ficou indisponível enquanto não havia liberação. A fila gerencial respondeu HTTP 200. [Identificadores e comparação antes/depois](evidencias/issue-32-api11/homologacao-2026-12-17.md#persistência-do-protocolo-fictício).

O [print de Tab e Enter da UI08](evidencias/issue-31-ui08/qa-c12-foco-teclado.png) documenta a demonstração de referência. Na versão publicada, foi observado foco visível no campo Senha após Tab a partir de Usuário. A validação de foco e Enter dentro das três áreas autenticadas, o complemento de um anexo ilegível, o isolamento com dois cidadãos e a entrega da versão aprovada permanecem no aceite da #31.

O [PR #78](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/78), publicado no SHA c107c2f, confirmou a identificação automática de SED10 e o esclarecimento para dois serviços. Naquela rodada, a pergunta sobre vaga retornou sem fontes. [Registro da segunda rodada](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/32#issuecomment-7807586071).

Após a indexação da F03 e a integração do [PR #87](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/87), a homologação no SHA c7508218d2fddc782576ea3713bb4d25d45c1ff3 foi testada com uma conta cidadã fictícia. As perguntas “Até quando posso pedir uma vaga para 2027?” e “Até quando posso solicitar vagas para 2027?” reconheceram SED10 e informaram 23 de outubro de 2026 como prazo de solicitação de vaga para o ano letivo de 2027. Ambas citaram a F03, página 1, com o link cadastrado. Ao acrescentar uma pergunta sobre histórico escolar, o assistente pediu que os assuntos fossem consultados um de cada vez. [Evidência na #32](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/32#issuecomment-7845663107).

Para concluir a #33, faltam as evidências restantes da #32 e a reprodução desta revisão por outro integrante. Entre essas evidências estão os oito formatos, o deploy automático e o rollback real na VPS, a restauração integral e as medições de tempo e custo do provedor. A rodada aqui registrada é de homologação. [Evidência completa](evidencias/issue-32-api11/homologacao-2026-12-17.md).
