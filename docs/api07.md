# API07 — estados, revisão humana e liberação por versão

Refs #13. Depende da persistência #7 e da identidade autenticada #8. Esta
branch entrega o serviço persistente e a fábrica de rotas, integra a dependência
API06 do PR #50 e já monta as rotas em `create_app` com sessões Bearer reais.
A integração das telas e dos workflows continua separada da implementação da API.

## Integração

`app/operational/review.py` usa as tabelas da API05, sem novas dependências nem
migração própria. Os schemas de dados v1 são preservados; o OpenAPI é atualizado
com as rotas de revisão. A alteração na
API05 impede uma nova decisão sobre versão antiga; o reenvio da decisão já
gravada continua retornando o registro original.

Depois de configurar a sessão e o banco da #8, a montagem em `create_app` usa:

```python
from app.operational.dependencies import actor, database
from app.operational.router_review import build_review_router

instance.include_router(build_review_router(actor, database))
```

`actor` deve resolver no servidor `id`, `nome` e `perfis` da sessão Bearer,
sem aceitar cabeçalhos de identidade/perfil. `database` deve devolver a
instância operacional configurada no servidor. A fábrica não possui uma
implementação anônima de identidade nem se instala automaticamente.

## Rotas e comandos

Prefixo `/api/v1/revisoes`. Todas as operações exigem identidade humana.

| Recurso | Operações | Perfil |
|---|---|---|
| `/individual/{protocolo}/{artefato_id}/{versao}` | GET, POST `/decisao`, `/edicao`, `/liberacao` | revisor_individual |
| `/gerencial` | GET, lista com a versão vigente de cada relatório e seu recorte | gestor |
| `/gerencial/{artefato_id}` | GET, histórico com instantâneos, hashes e registros de edição e publicação | gestor |
| `/gerencial/{artefato_id}/{versao}` | GET, POST `/decisao`, `/edicao`, `/liberacao` | gestor |
| `/solicitacoes/{protocolo}/situacao` | POST | revisor_individual |

GET por versão devolve `{artefato, sha256}`. O hash identifica todo o conteúdo da versão,
incluindo fontes, ano letivo, criação e indicadores; exclui somente os campos
mutáveis `situacao` e `revisao`. Comandos de decisão, edição e liberação
exigem `esperado_sha256` e `chave_idempotencia`. Decisão acrescenta `decisao`
e `justificativa`. A edição recebe `texto` e, na fila gerencial, pode registrar
`justificativa` como motivo no histórico. Edições antigas seguem legíveis
com o motivo vazio. O servidor não recebe do corpo os campos
`revisor_id`, `perfil`, `instante`, titular ou revisão embutida. Identidade e
instante da decisão são atribuídos pelo servidor. Resposta de comando:
`{dados, repetida}`.

Transição recebe `versao_solicitacao`, `destino`, `justificativa` e
`chave_idempotencia`. Valida a versão da solicitação, que é independente da
versão da minuta. Perfil é conferido tanto na sessão quanto no cadastro SQL
atual, inclusive antes de devolver resultado de reenvio. Rotas retornam 403
para perfil inválido, 404 para recurso divergente/ausente, 409 para conflito,
422 para entrada inválida e 503 com Retry-After para banco ocupado. Usam o
envelope de erro v1 existente, sem ampliar o enum versionado.

## Estados e preservação das versões

| Estado anterior | Operação | Estado novo |
|---|---|---|
| recebida | iniciar processamento | em_processamento |
| em_processamento | solicitar complemento / falha | aguardando_complementacao / erro_processamento |
| aguardando_complementacao, erro_processamento, em_correcao, reprovada | retomada controlada | em_processamento |
| em_processamento | salvar nova minuta pendente | aguardando_revisao |
| aguardando_revisao | decisão humana | aprovada, reprovada, em_correcao ou aguardando_complementacao |
| aprovada | liberação da versão aprovada | respondida |
| aguardando_revisao, aprovada, reprovada, em_correcao, respondida | edição humana | nova versão aguardando_revisao |

Decisão é imutável por artefato/versão. Edição preserva o snapshot e a decisão
anterior, incrementa a versão e grava `revisao=null`. Nova versão não herda
aprovação. O relatório gerencial tem série, decisão e entrega próprias; gestor
não decide minuta individual por possuir o perfil gerencial.

**Consulta do cidadão na #8:** exibir o texto entregue somente se a situação
atual do pedido for `respondida`. Uma edição posterior à entrega coloca o
pedido em revisão novamente. Entregas antigas permanecem como evidência;
selecionar uma entrega histórica sem conferir o estado atual exporia uma
resposta superada.

## Transações e evidências

Todas as mutações usam `Database.transaction()` com `BEGIN IMMEDIATE` do
SQLite. Na mesma transação a revisão confere versão mais recente, protocolo,
hash e estado anterior; grava decisão, snapshot, evento e idempotência. A
liberação confere a revisão persistida da mesma versão e o hash do evento
humano antes de criar o snapshot de entrega e mudar o estado. Isso também
detecta alteração do conteúdo depois da aprovação. Não há liberação de uma
minuta por aprovação de relatório com o mesmo ID.

Reenvio com a mesma chave/conteúdo devolve o resultado histórico, sem novo
efeito. Outra chave de entrega da mesma versão também devolve a entrega já
persistida. Mesma chave com conteúdo divergente conflita. Nova tentativa de
revisar/entregar versão antiga conflita; replay de uma operação concluída
preserva o resultado histórico. Falha antes do commit reverte revisão,
entrega, estado, eventos e idempotência juntos.

O worker também reconhece o reenvio da minuta ou relatório original depois
da decisão humana, entrega/publicação ou criação de versão posterior. Compara
o hash do conteúdo imutável, excluindo somente `situacao` e `revisao`, e
devolve o snapshot persistido daquela versão sem reaplicar efeitos ou alterar
o estado vigente. Conteúdo, fontes, ciclo, datas ou indicadores divergentes
continuam em conflito. O worker só aceita entradas pendentes, sem revisão
embutida; reconhecer a decisão já persistida não permite criá-la.

Eventos de transição registram `situacao_anterior`, `situacao_nova`,
`categoria`, `versao_solicitacao` e instante UTC do banco. Complementação
registra `pendencia_id`, `pendencia_acao` (abertura/resolucao) e motivo
classificado, permitindo reconstituir as pausas na #25 sem conteúdo de anexo.
Transições humanas preservam a `justificativa` e identificam sua `origem`
sem substituir o motivo documental da pendência.
Eventos de decisão humana registram identidade, justificativa, versão e hash;
esses eventos são internos, não integram a projeção pública.

## Worker, fontes e limites

`ServicoProcessamento` é exclusivamente interno, sem rota de máquina nesta
entrega. Expõe transição de processamento e gravação de minutas/relatórios
pendentes. Não possui operações de revisão ou liberação. Não oferecer o
repositório completo nem `ServicoRevisao` como ferramenta de agente ou n8n.
Uma futura credencial de máquina não deve alcançar as dependências humanas.

A aprovação individual exige referências presentes, `APROVADO`, origem
institucional, localizador e ciclo compatível. Os campos são novamente
validados antes da projeção. O hash inclui os metadados das fontes. O contrato
v1 não contém hash do arquivo da fonte; este hash é do artefato, não um hash
do PDF nem prova de autenticidade documental. O serviço recebe os snapshots
das fontes do pipeline interno confiável; não implementa a curadoria da #4
nem consulta um catálogo dinâmico para detectar revogação posterior. A
integração de curadoria/RAG deve fornecer os metadados autorizados e a
revalidação de vigência; não se deve converter fonte pendente em aprovada
pela simples saída de um modelo.

## Verificação e aulas

```powershell
python -m unittest tests.test_review tests.test_review_http tests.test_repository tests.test_repository_regressions -v
python scripts/export_contracts.py --check
```

Os testes usam SQLite em arquivo e HTTP local real: perfis, injeção de
identidade, estados, complemento/correção/reprovação, fontes restritas/ciclo,
versão antiga, hash adulterado, edição após aprovação/entrega, independência
gerencial, reinício, rollback, concorrência entre dois revisores, entregas e
edição versus entrega. Além do teste isolado da fábrica com identidades fictícias,
há HTTP com login e Bearer real da API06: o revisor aprova/libera, o titular recebe
o texto exato e uma edição posterior bloqueia a resposta anterior. Isso não
representa homologação na VPS nem validação das telas e workflows completos.

Referências locais efetivamente conferidas: Python 11,
`main_sqlalchemy.py` (Session e transações); Agentes 06,
`exemplos/revisor.py` (separação agente, ferramentas e formulário); IA
Generativa 08, `exemplos/exemplo03.py` (saída estruturada com Pydantic). Esses
exemplos orientam as fronteiras e a validação de esquema; a autorização e a
aprovação humana são regras do projeto, não uma decisão delegada ao modelo.
