# EduOrienta MT

Protótipo acadêmico do FIC_DEV para atendimento escolar no contexto da SEDUC-MT. A demonstração usa dados fictícios da QA01, com foco na conferência de documentos de matrícula de 2027 (SED10). Consulte a [ficha de contexto e as regras de negócio](docs/contexto-mvp.md).

**Proteção de dados e LGPD.** A demonstração é destinada a dados fictícios. Os anexos de solicitações ficam em armazenamento privado, o acesso é verificado por perfil e vínculo, e a resposta individual só é liberada após revisão humana. Veja os [controles, testes e limites](#proteção-de-dados-e-lgpd).

| Quero | Consulte |
| --- | --- |
| Reproduzir a entrega e registrar o resultado | [Roteiro de demonstração da DOC01](docs/doc01-roteiro-demonstracao.md) |
| Usar a interface como cidadão, revisor ou gestor | [Manual dos três perfis](docs/manual-uso.md) |
| Conferir arquitetura, PEAS, evidências, medições e pendências | [Relatório técnico da DOC01](docs/doc01-relatorio-tecnico.md) |
| Consultar contratos, exemplos e casos de aceite | [Contratos](docs/api01.md), [exemplos v1](app/examples/v1), [matriz QA01](tests/qa01/matriz_aceite.csv) |
| Operar a API, CI ou implantação | [Banco](docs/api05.md), [CI](docs/ci.md), [deploy](docs/deploy.md) |

## Instalação e execução local

Use **Python 3.12** e pip. Execute os comandos a partir da raiz de uma cópia de teste. `requirements-ui.txt` fixa as dependências do Streamlit e inclui as da API. Para instalar apenas a API, use `requirements.txt`.

No PowerShell, prepare o ambiente e mantenha a API aberta no primeiro terminal.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-ui.txt
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
$env:EDUORIENTA_APP_ENV = 'local'
$env:EDUORIENTA_APP_COMMIT = (git rev-parse HEAD)
.\.venv\Scripts\python.exe -B scripts/manage_database.py migrate
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
~~~

No segundo terminal, na mesma pasta, abra a interface.

~~~powershell
$env:EDUORIENTA_APP_ENV = 'local'
$env:EDUORIENTA_API_URL = 'http://127.0.0.1:8000'
$env:EDUORIENTA_UI_PERFIS_DEMO = 'true'
.\.venv\Scripts\python.exe -m streamlit run ui/streamlit_app.py --server.address 127.0.0.1
~~~

No Linux, prepare o ambiente e inicie a API no primeiro terminal.

~~~bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-ui.txt
test -f .env || cp .env.example .env
export EDUORIENTA_APP_ENV=local
export EDUORIENTA_APP_COMMIT="$(git rev-parse HEAD)"
.venv/bin/python -B scripts/manage_database.py migrate
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
~~~

No segundo terminal Linux, na mesma pasta, inicie o Streamlit.

~~~bash
EDUORIENTA_APP_ENV=local EDUORIENTA_API_URL=http://127.0.0.1:8000 \
  EDUORIENTA_UI_PERFIS_DEMO=true .venv/bin/python -m streamlit run ui/streamlit_app.py --server.address 127.0.0.1
~~~

Abra a interface em [127.0.0.1:8501](http://127.0.0.1:8501). Confirme o ambiente e o commit em [/health](http://127.0.0.1:8000/health). A API oferece [OpenAPI interativo](http://127.0.0.1:8000/docs) e [catálogo v1](http://127.0.0.1:8000/api/v1/contratos). O catálogo inclui rotas `/{nome}/schema`, `/{nome}/exemplo` e `POST /{nome}/validar` para conferir o contrato sem gravar uma operação.

## Configuração e operação

As variáveis do processo prevalecem sobre as de [`.env.example`](.env.example) copiadas para `.env`. Use os valores locais na cópia de demonstração e mantenha os dados de cada ambiente em diretórios próprios.

| Configuração | Uso |
| --- | --- |
| `EDUORIENTA_APP_NAME`, `EDUORIENTA_APP_ENV`, `EDUORIENTA_APP_COMMIT` | Nome, ambiente (`local`, `homologacao` ou `producao`) e SHA completo divulgado no health check |
| `EDUORIENTA_API_URL`, `EDUORIENTA_API_TIMEOUT` | Endereço da API usado pelo Streamlit e tempo limite em segundos (5 por padrão) |
| `EDUORIENTA_UI_PERFIS_DEMO` | Perfis fictícios, permitidos apenas em `local` |
| `EDUORIENTA_DATABASE_PATH`, `EDUORIENTA_PRIVATE_PATH` | SQLite e originais privados. Padrões `data/operacional.sqlite3` e `data/privado` |

Use `scripts/manage_database.py status` para conferir o esquema. A migração é explícita e gera uma cópia consistente antes de atualizar um banco existente. O health check indica a disponibilidade do processo. Para validar o banco e autorizar uma operação, confira o esquema e use uma sessão provisionada conforme a [API06](docs/api06.md). Guarde senhas, tokens, banco, anexos e configurações locais fora do Git.

A API desta versão oferece autenticação, registro, consulta e anexos privados [API06](docs/api06.md), decisões e liberação por versão [API07](docs/api07.md), consulta de auditoria [API08](docs/api08.md) e indicadores agregados [API09](docs/api09.md). O formulário **Login** autentica pela API06, que confirma a sessão e os perfis. **Sair** encerra a sessão da interface e, no login pela API, solicita a revogação do token. Para reproduzir com uma conta provisionada, siga o [ensaio da UI01](docs/ui01.md#demonstração-do-login-no-powershell). As jornadas das áreas usam os dados de demonstração abaixo.

| Perfil fictício | Recursos na demonstração |
| --- | --- |
| Cidadão A ou B | [Nova solicitação](docs/ui02.md), [Minhas solicitações](docs/ui03.md) e [Assistente virtual](docs/ui04.md) |
| Revisor de teste | [Fila de revisão individual](docs/ui05.md), anexos, origens e prévia da versão aprovada |
| Gestor de teste | [Dashboard gerencial](docs/ui06.md), [Revisão do relatório](docs/ui07.md) e publicação simulada |

Em **Entrar → Modo de desenvolvimento**, selecione o perfil e clique em **Entrar com perfil fictício**. A tela de entrada verifica a API automaticamente. Use **Sair** para voltar à seleção de perfis e reiniciar os dados da sessão.

## Testes e verificações

A suíte usa `unittest`, dados fictícios, API temporária em loopback e Streamlit AppTest. Para repetir a verificação completa do CI, instale Tesseract com idioma `por` e confirme com `tesseract --list-langs`. Em Debian/Ubuntu, os pacotes são `tesseract-ocr` e `tesseract-ocr-por`. Com `EDUORIENTA_EXIGIR_OCR=1`, a falta do OCR em português reprova os testes que o exigem. Veja [IA02](docs/extracao-pdf-ocr.md) e [CI](docs/ci.md).

~~~powershell
$python = '.\.venv\Scripts\python.exe'
$env:EDUORIENTA_EXIGIR_OCR = '1'
$env:OMP_THREAD_LIMIT = '1'
& $python -m pip check
& $python -B scripts/check_repository.py
& $python -B -m unittest discover -s tests -v
& $python -B scripts/export_contracts.py --check
& $python -B tests/qa01/validar_offline.py
& $python -B scripts/validar_acervo.py --estrutural
~~~

No Linux, execute os mesmos scripts com `.venv/bin/python` e defina as variáveis com `export EDUORIENTA_EXIGIR_OCR=1 OMP_THREAD_LIMIT=1`. Se mudar os contratos intencionalmente, rode `scripts/export_contracts.py` sem `--check` para atualizar os esquemas.

## Proteção de dados e LGPD

Os controles do protótipo foram desenhados considerando a limitação da coleta, a segurança e a prevenção. A tabela indica o que é implementado e como verificar. Os arts. 6º e 46 da LGPD e o guia da ANPD são referências para esses controles. [Lei nº 13.709/2018](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709compilado.htm) · [Guia da ANPD sobre segurança da informação](https://www.gov.br/anpd/pt-br/centrais-de-conteudo/materiais-educativos-e-publicacoes/guia-orientativo-sobre-seguranca-da-informacao-para-agentes-de-tratamento-de-pequeno-porte)

| Controle | O que o sistema faz | Evidência reproduzível |
| --- | --- | --- |
| Acesso por perfil e vínculo | O cadastro público cria apenas o perfil cidadão. Consultas e uploads passam pela autorização da API. Outra conta cidadã não recebe o protocolo nem o anexo de que não é titular ou representante autorizado. | [Regras da API06](docs/api06.md) · [Testes de sessão, vínculo e isolamento](tests/test_api06.py) |
| Proteção das credenciais | Senhas são guardadas como derivação PBKDF2-HMAC-SHA256 com salt individual. O banco guarda o hash do token de sessão. Logout e troca de senha revogam sessões conforme as regras da API. | [Armazenamento de credenciais](docs/api06.md) · [Testes da API06](tests/test_api06.py) |
| Originais privados e integridade | Arquivos ficam em armazenamento privado e são entregues somente por rotas autorizadas. A API valida formato, limites e SHA-256. O hash permite verificar integridade. | [Upload e armazenamento](docs/api06.md) · [Testes da API06](tests/test_api06.py) |
| Revisão humana e auditoria | A liberação da resposta individual é explícita e exige versão aprovada. Eventos registram a operação e recusam campos privados e credenciais nos metadados da trilha. | [Aceite integrado](tests/aceite_api08.py) · [Testes de auditoria](tests/test_audit.py) |
| Separação entre documentos individuais e orientação | O índice de orientação usa o acervo institucional autorizado. A consulta pública ao portal da SEDUC usa endereço fixo e compara os termos localmente. Essa consulta não envia a pergunta, credenciais ou anexos ao portal. | [Índice e recuperação](docs/ia05.md) · [Consulta ao portal](docs/ui04.md) · [Testes do portal](tests/test_portal_seduc.py) |
| Processamento externo de IA | O envio de áudio a um provedor externo é desativado por padrão. Quando embeddings externos forem configurados, o texto da pergunta pode ser enviado ao provedor. A equipe deve avaliar esse fluxo antes de habilitá-lo com dados reais. | [Áudio e DOCX](docs/extracao-audio-docx.md) · [Configuração de IA](docs/ia07.md) · [Testes de áudio](tests/test_ia03_audio.py) |

**Demonstração do isolamento.** Use duas contas cidadãs fictícias em sessões separadas.

1. Com a conta A, abra um protocolo com anexo fictício e confirme que consegue consultar o protocolo e abrir o anexo.
2. Em uma sessão de revisor, aprove a minuta e libere explicitamente a versão aprovada para o titular. Volte à sessão de A e confirme que a resposta exibida corresponde à versão liberada.
3. Depois dessa confirmação, tente consultar o mesmo protocolo, o mesmo anexo e a mesma resposta com a conta B. Confirme que os três acessos são recusados. A API retorna `404` para a resposta de A enquanto ela aguarda liberação, por isso só registre o isolamento da resposta quando A tiver conseguido consultá-la e B tiver recebido a recusa.

Registre somente identificadores fictícios, a versão liberada e os resultados. O [roteiro de demonstração](docs/doc01-roteiro-demonstracao.md) orienta o registro das evidências.

**Limite do aceite acadêmico.** Uma operação com dados reais ainda exige definir e validar a finalidade, a base legal e os responsáveis pelo tratamento, a retenção e o descarte (inclusive dos backups), o atendimento aos titulares, a resposta a incidentes e o uso de provedores externos. Avalie separadamente o tratamento de dados de crianças e adolescentes e as proteções do ambiente implantado, incluindo criptografia em repouso. Os ensaios com dados fictícios comprovam os comportamentos testados do protótipo.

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

## CI/CD e VPS

Abra PRs de tarefa para `release`. Os checks **Testes e validacoes** e **Container e persistencia** verificam o candidato à integração. A promoção de `release` para `main` segue a homologação e a revisão por outro integrante conforme a [política do CI](docs/ci.md).

O [guia de deploy](docs/deploy.md) descreve a preparação da VPS e a publicação de API, Streamlit e n8n. O CD confere a saúde dos três serviços e permite voltar aos IDs das imagens anteriores preservando os volumes persistentes. Configure os segredos no GitHub Environment conforme o guia. A verificação de HTTPS externo, jornadas integradas e restauração em VPS pertence ao [aceite da #32](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/32).

Detalhes: [API01 e decisões de contrato](docs/api01.md) · [agente coordenador e ferramentas](docs/ia06.md) · [integração com QA01](docs/api01-qa01.md).
