# EduOrienta MT

Projeto acadêmico de atendimento escolar para o FIC_DEV, no contexto SEDUC-MT.

Esta base reúne API01 (#2), dados fictícios QA01 (#3), curadoria IA01 (#4), CI API02 (#5), persistência API05 (#7) e preparação do CD API04 (#14). O contexto aprovado está em [docs/contexto-mvp.md](docs/contexto-mvp.md). A VPS ainda será disponibilizada; o deploy está desativado até a configuração e validação dos ambientes.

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

## Verificações

Windows:

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts/export_contracts.py --check
.\.venv\Scripts\python.exe -m pip check
~~~

No Linux, substitua o executável por .venv/bin/python. A suíte usa unittest; os testes HTTP iniciam um processo Uvicorn temporário em 127.0.0.1, em uma porta livre, e o encerram ao terminar. Não dependem de serviços de IA, credenciais ou sistemas da SEDUC.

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
app/examples/v1/    payloads fictícios validados, empacotados com a aplicação
contracts/v1/       JSON Schemas e OpenAPI exportados
scripts/            exportação e conferência dos esquemas
tests/              contratos, exemplos, configuração e HTTP
docs/               contexto, decisões e integração entre as frentes
~~~

## Escopo e fluxo de desenvolvimento

A validação de um payload comprova sua estrutura e as invariantes locais do contrato. As funcionalidades de persistência, protocolo único, autenticação, anexos privados, extração, RAG, aprovação e entrega serão implementadas nas Issues correspondentes.

Branches de tarefa são criadas da release e retornam a ela por PR revisado. A release é destinada à homologação; após validação, um PR de release para main promove a versão destinada à produção. O [CI](docs/ci.md) verifica testes, estilo, contratos, fixtures, acervo e exports n8n. O [CD preparado](docs/deploy.md) publica o mesmo commit validado, verifica `/health`, preserva diretórios persistentes e permite rollback. A ativação e o aceite real na VPS permanecem nas Issues #6 e #14.

Detalhes: [API01 e decisões de contrato](docs/api01.md) · [integração com QA01](docs/api01-qa01.md).
