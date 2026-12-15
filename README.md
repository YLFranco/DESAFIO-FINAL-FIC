# EduOrienta MT

Projeto acadêmico de atendimento escolar para o FIC_DEV, no contexto SEDUC-MT.

Esta base reúne API01 (#2), dados fictícios QA01 (#3), curadoria IA01 (#4), CI API02 (#5), persistência API05 (#7), preparação do CD API04 (#14), a estrutura da interface UI01 (#9), a tela Nova solicitação da UI02 (#19), a tela Minhas solicitações da UI03 (#20) e o Assistente virtual da UI04 (#21). O contexto aprovado está em [docs/contexto-mvp.md](docs/contexto-mvp.md). A VPS ainda será disponibilizada; o deploy está desativado até a configuração e validação dos ambientes.

## Executar localmente

Requisitos: **Python 3.12** e pip. As versões diretas e transitivas estão fixadas em requirements.txt.

Windows / PowerShell:

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
~~~

Linux / VPS, para execução de desenvolvimento:

~~~bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
~~~

O arquivo .env.example contém apenas configurações sem credenciais. O ambiente do processo tem prioridade sobre .env. O nome e o ambiente da aplicação são configuráveis; ambientes aceitos: local, homologacao e producao.

| Rota | Finalidade |
| --- | --- |
| GET /health | **Health check**: verificar se a aplicação iniciou e responde |
| GET /docs | Documentação interativa OpenAPI |
| GET /redoc | Documentação de referência |
| GET /api/v1/contratos | Catálogo dos contratos v1 |
| GET /api/v1/contratos/{nome}/schema | JSON Schema de um contrato |
| GET /api/v1/contratos/{nome}/exemplo | Exemplo fictício validado |
| POST /api/v1/contratos/{nome}/validar | Validar um payload sem gravar dados nem executar uma operação |

Após iniciar, acesse [o health check](http://127.0.0.1:8000/health) e [a documentação interativa](http://127.0.0.1:8000/docs).

## Interface Streamlit (UI01)

A interface usa dependências próprias, em requirements-ui.txt, que incluem as da API. A imagem Docker da API não muda.

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-ui.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# em outro terminal, a partir da raiz do repositório
.\.venv\Scripts\python.exe -m streamlit run ui/streamlit_app.py
~~~

A interface abre em http://localhost:8501. Sem a API em execução, ela continua navegável e informa a falha de conexão. Variáveis: EDUORIENTA_API_URL, EDUORIENTA_API_TIMEOUT e EDUORIENTA_UI_PERFIS_DEMO. Os perfis fictícios da QA01 só são aceitos com EDUORIENTA_APP_ENV=local, enquanto o login da #8 não existe. Detalhes em [docs/ui01.md](docs/ui01.md). A área do cidadão tem três telas:

- **Nova solicitação** — enquanto a rota de registro da #8 não existe, mostra uma prévia identificada como teste local, sem protocolo ([docs/ui02.md](docs/ui02.md)).
- **Minhas solicitações** — consulta protocolos e recebe complementos; sem as rotas da #8, funciona apenas como simulação local com os casos fictícios da QA01 ([docs/ui03.md](docs/ui03.md)).
- **Assistente virtual** — separa a orientação geral com fontes da consulta de protocolo. Enquanto o RAG (#16), o workflow do n8n (#18) e a consulta autorizada (#8) não existem, responde apenas em simulação local com os casos fictícios da QA01; a consulta de protocolo usa a mesma simulação de Minhas solicitações na sessão, de modo que um complemento enviado lá aparece no chat ([docs/ui04.md](docs/ui04.md)).

A área do revisor tem a **Fila de revisão individual**: anexo, campos extraídos com a origem, fontes, pendências e versões da minuta, com edição e decisão por versão. Enquanto os endpoints de revisão (#13) e o workflow (#18) não existem, funciona apenas como simulação local com o caso fictício QA-C17 ([docs/ui05.md](docs/ui05.md)).

## Verificações

Windows:

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts/export_contracts.py --check
.\.venv\Scripts\python.exe -m pip check
~~~

No Linux, substitua o executável por .venv/bin/python. A suíte usa unittest; os testes HTTP iniciam um processo Uvicorn temporário em 127.0.0.1, em uma porta livre, e o encerram ao terminar. Não dependem de serviços de IA, credenciais ou sistemas da SEDUC. Os testes da interface executam o script Streamlit com AppTest, sem navegador, e são ignorados quando requirements-ui.txt não foi instalado; o CI instala esse arquivo.

Para regenerar os JSON Schemas e OpenAPI após uma alteração intencional:

~~~powershell
.\.venv\Scripts\python.exe scripts/export_contracts.py
~~~

As três frentes podem usar os mesmos [exemplos de contratos](app/examples/v1), [esquemas exportados](contracts/v1) e [mapeamento da QA01](docs/api01-qa01.md).

## Banco operacional

A [API05](docs/api05.md) fornece persistência interna com SQLite/SQLAlchemy, protocolos únicos e reenvios idempotentes. O banco é separado do acervo institucional e não é criado pelo health check. Autenticação e endpoints operacionais continuam nas tarefas seguintes.

```bash
python scripts/manage_database.py status
python scripts/manage_database.py migrate
```

`EDUORIENTA_DATABASE_PATH` configura o arquivo; o padrão é `data/operacional.sqlite3`. Migrações são explícitas, versionadas e transacionais; upgrades de bancos existentes pela CLI geram cópia consistente anterior. Procedimento e limites em [docs/api05.md](docs/api05.md).

## Organização

~~~text
app/api/v1/          rotas HTTP de contratos
app/contracts/v1/    modelos, enumerações e invariantes dos dados
app/core/           configuração externa e erros padronizados
app/agente/         ferramentas internas do agente coordenador (IA06)
app/examples/v1/    payloads fictícios validados, empacotados com a aplicação
contracts/v1/       JSON Schemas e OpenAPI exportados
ui/                 interface Streamlit (UI01): sessão, conexão com a API e áreas por perfil
scripts/            exportação e conferência dos esquemas
tests/              contratos, exemplos, configuração e HTTP
docs/               contexto, decisões e integração entre as frentes
~~~

## Escopo e fluxo de desenvolvimento

A validação de um payload comprova sua estrutura e as invariantes locais do contrato. A persistência e os protocolos únicos estão disponíveis como camada interna na API05. Autenticação, anexos privados, extração, RAG e a integração completa de aprovação/entrega serão implementados nas Issues correspondentes.

Branches de tarefa são criadas da release e retornam a ela por PR revisado. A release é destinada à homologação; após validação, um PR de release para main promove a versão destinada à produção. O [CI](docs/ci.md) verifica testes, estilo, contratos, fixtures, acervo e exports n8n. O [CD preparado](docs/deploy.md) publica o mesmo commit validado, verifica `/health`, preserva diretórios persistentes e permite rollback. A ativação e o aceite real na VPS permanecem nas Issues #6 e #14.

Detalhes: [API01 e decisões de contrato](docs/api01.md) · [agente coordenador e ferramentas](docs/ia06.md) · [integração com QA01](docs/api01-qa01.md).
