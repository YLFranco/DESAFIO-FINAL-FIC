# API01 — Estrutura e contratos v1

Issue: [#2](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/2). Base: CTX01 aprovada no [PR #35](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/35), integrada à release.

## Entrega

- Aplicação FastAPI modular com health check em /health.
- Configuração por os.getenv e python-dotenv, com exemplo sem segredos e .env ignorado.
- Dependências de execução diretas e transitivas com versões exatas.
- Contratos v1.0.0 consultáveis em JSON Schema, OpenAPI e exemplos.
- Validação de payloads com os mesmos modelos usados pelos testes.
- Erros com código enumerado, mensagem, detalhes sanitizados e ID de correlação gerado pela aplicação.

O health check informa que o processo responde HTTP. Nesta fase não verifica banco, índice vetorial ou n8n, que ainda pertencem às tarefas seguintes.

## Catálogo

| Nome | Uso entre as frentes |
| --- | --- |
| solicitacao_criar | Entrada da solicitação; campos de protocolo e decisão não são escolhidos pelo cliente |
| solicitacao | Registro interno com protocolo de laboratório, situação, versão e datas |
| anexo | Metadados do original particular, com ID, formato e hash; sem URL de acesso público |
| extracao | Campos com valor explícito, estado, origem e erro estruturado |
| fonte | Referência do acervo institucional, com versão, localizador, ciclo e autorização |
| resposta_rag | Resposta fundamentada, abstenção ou conflito, com encaminhamento à revisão |
| minuta_individual | Texto interno, verificações e revisão da versão correspondente |
| revisao_individual | Decisão vinculada à minuta, protocolo, pessoa revisora e versão |
| revisao_gerencial | Decisão exclusiva sobre o relatório agregado |
| resposta_publica | Projeção dos campos autorizados ao titular |
| indicadores | Recorte, versão dos dados, contagens, taxas e medianas com denominadores |
| relatorio_gerencial | Texto e snapshot de indicadores, com revisão própria |
| erro | Resposta de erro padronizada |

O campo versao_contrato identifica 1.0.0. O namespace HTTP é /api/v1. Os JSON Schemas e OpenAPI exportados estão em contracts/v1; o comando export_contracts.py --check detecta alterações não exportadas. Mudanças incompatíveis devem ser publicadas em uma nova versão, preservando o contrato já adotado pelas frentes.

## Decisões da CTX01

| CTX01 | Decisão implementada nesta tarefa |
| --- | --- |
| D01–D02 | Categorias SED01–SED10 e NAO_CLASSIFICADA; nove situações com nomes técnicos estáveis |
| D03 | Contratos representam estados; executar transições e auditoria será responsabilidade das #7, #13 e #23 |
| D04 | Cinco estados de verificação documental, sem equiparar ausência a indeferimento |
| D05 | Ano letivo explícito e obrigatório para SED01–SED03 e SED10; fontes históricas continuam representáveis |
| D06–D07 | Referências com versão/localizador; dados extraídos sempre apontam para anexo e localização |
| D08–D09 | Titular, solicitante e vínculo separados; cidadão, revisor individual, gestor e curador têm vocabulário próprio |
| D10 | Contrato público exclui notas internas, extrações, anexos, chave de reenvio e dados da pessoa revisora |
| D11 | Artefato, protocolo e versão da revisão devem coincidir; revisões individual e gerencial são tipos distintos |
| D12–D13 | Chave de idempotência representada na entrada; protocolos LAB-EDU-* no registro, emitidos pela implementação futura |
| D14 | Instantes exigem fuso; recortes representam o intervalo [início, fim), com America/Cuiaba como referência |
| D15 | Estados APROVADO, HISTORICO, PENDENTE_VALIDACAO, RESTRITO e EXCLUIDO separados; anexo particular não é fonte institucional |

O contrato não exige que o leitor complete fatos ausentes. Por exemplo, um endereço ilegível mantém valor null com estado ilegivel e origem. Não se substitui ausência por zero, string vazia ou texto presumido.

Fontes aprovadas e ciclo compatível são exigidos de uma resposta RAG declarada fundamentada. Ausência ou conflito exige revisão. Isso valida a representação enviada; curadoria, recuperação de evidências e permissões serão executadas pelas respectivas funcionalidades.

A projeção pura de uma minuta aprovada para resposta pública valida a revisão individual correspondente antes de selecionar os campos. A API01 não publica essa operação como endpoint e não implementa a transação ou autorização de entrega da #13.

## HTTP e erros

O catálogo, os esquemas e os exemplos usam GET. A única rota POST valida estrutura; não registra solicitações e não persiste o corpo.

Todo erro tratado usa ErroV1. Respostas de validação devolvem 422; contrato ou rota inexistentes, 404; método não permitido, 405; falha inesperada, 500 com mensagem genérica. O cabeçalho X-Correlation-ID corresponde ao ID do erro. Campos recebidos, contexto interno de validação e traceback não fazem parte do corpo de erro.

As rotas operacionais futuras deverão usar os mesmos contratos e acrescentar autenticação e autorização. Um payload contendo revisor_id ou perfil não prova a identidade de quem o enviou.

## Verificação e aceite

Os comandos do README executam a suíte e conferem os artefatos versionados. A validação da QA01 registra compatibilidade de estrutura; testes de jornadas com banco, IA, interface e n8n permanecem nas suas tarefas.

As três frentes devem conferir, no PR:

- Dev 1: entrada, estados públicos, exemplos e consumo dos erros.
- Dev 2: origem das extrações, fontes, abstenção e revisão de versões.
- Dev 3: esquemas, enumerações, configuração e comportamento HTTP.

O aceite da integração e a revisão por outro integrante permanecem visíveis no PR da #2; não são substituídos pelo resultado de testes automatizados.

## Base nas aulas

| Técnica | Material e localizador |
| --- | --- |
| FastAPI, BaseModel/Field, HTTPException, Uvicorn e documentação automática | Python 17 — Integração Final, seção 3/3.1 |
| Separação em módulos, ambiente virtual e requirements | Python 17, Mini-lab — Estrutura do Projeto e Passo 1 |
| os.getenv, python-dotenv, .env e dependências fixadas | Python 12 — Web/APIs, seção 4.3; Python 17, seção 1.1 e Mini-lab Passo 2 |
| Esquemas, dados opcionais/nulos e validação de negócio | IA Generativa 08 — Extração e Saída Estruturada, seções 5.1–5.3 e 7.1–7.3; exemplos 03 e 05 |
| unittest | Python — Desafio 01, tests/test_validacao.py |

Os contratos específicos do domínio, seu versionamento e a padronização dos erros são a aplicação dessas técnicas aos critérios da #2. Os testes HTTP usam subprocess e urllib da biblioteca padrão, sem acrescentar um framework de testes.
