# API08 — auditoria restrita e retomada de etapas SQL

Refs #23. Entrega de biblioteca persistente e consultas HTTP restritas. A branch
integra a autenticação #8 e a revisão #13, com rotas montadas e testadas usando
sessões Bearer reais. A biblioteca SQL e as consultas são uma entrega parcial
integrada como dependência da API09. A issue #23 permanece aberta até a integração
e validação do fluxo de agente/n8n (#17/#18/#24). Esta entrega não conclui os workflows.

## Interface interna

```python
from hashlib import sha256
from app.operational.audit import EtapaEntrada, ServicoAuditoria

entrada = EtapaEntrada(
    execucao_id="RUN-001", etapa="persistir_extracao", ferramenta="extracao",
    protocolo="LAB-EDU-0001", entrada_sha256=sha256(entrada_canonica).hexdigest(),
    fontes_ids=["F02"], modelo=None, versao_prompt=None,
)

def persistir(session):
    # Somente SQL na Session recebida; sem commit, rollback ou I/O externo.
    session.add(extracao_validada)

resultado = ServicoAuditoria(database).executar_etapa(entrada, persistir)
# resultado: evento_id, execucao_id, etapa, repetida
```

O chamador interno deve calcular `entrada_sha256` sobre a entrada real da
operação e usar identidade estável de execução. O serviço não recebe essa
entrada privada. A chave de idempotência é `(execucao_id, etapa)`, global ao
banco; repetir uma etapa com outro contexto, hash, fonte, modelo ou versão
de prompt gera conflito. Alterar a entrada de uma etapa exige nova execução.
`fontes_ids` é normalizada em ordem e não aceita duplicatas.

`executar_etapa` abre `BEGIN IMMEDIATE`, valida contexto, procura checkpoint
concluído e só então chama o callback. Efeito SQL, evento e checkpoint são
confirmados juntos. O checkpoint é o próprio evento `concluida`, sem nova
tabela/migração. Reenvio concluído retorna o ID existente e não chama o
callback. Chamadas concorrentes são serializadas pelo SQLite e produzem um
único efeito confirmado.

Callback que falha ou produz SQL inválido sofre rollback. Uma transação
posterior registra `FALHA_ETAPA`, sem mensagem ou traceback da exceção, e o
serviço lança `FalhaEtapa` com mensagem fixa. Reenvio da mesma entrada pode
executar novamente essa etapa; etapas anteriores concluídas são ignoradas.
Chamadas de `Session.commit` e `Connection.commit` do SQLAlchemy dentro do
callback são bloqueadas; rollback ou troca da transação também impedem o
checkpoint de sucesso. O callback é código confiável e não deve acessar a
conexão DBAPI bruta, outra conexão ou encerrar transações. O retorno do
callback é ignorado e nunca é serializado no evento.

A gravação posterior da falha também depende de o SQLite estar disponível;
se o banco estiver ocupado/inacessível, essa gravação pode falhar. Efeitos SQL
da transação original continuam revertidos. Antes de gravar falha, a nova
transação confere novamente o checkpoint. Se outro concorrente concluiu
nesse intervalo, devolve a conclusão como reenvio e não acrescenta uma falha
posterior ambígua. A consulta procura uma conclusão válida da chave.

## Formato dos eventos e segurança dos dados

Tabela existente `eventos`, `tipo="auditoria_etapa"`; `protocolo`, `ator_id`
opcional e `instante` UTC ficam nas colunas. `ator_id` humano exige cadastro
ativo e respeita a FK existente. Worker interno pode usar `ator_id=null`.
O escopo é um protocolo existente ou `relatorio_id` + `relatorio_versao`.
Relatório deve existir ao confirmar sucesso, podendo ser criado pelo próprio
callback. Uma falha anterior à criação conserva a referência reservada para
consulta pelo gestor.

`detalhes` segue allowlist Pydantic com campos extras proibidos:

| Campos | Significado |
|---|---|
| execucao_id, etapa | chave lógica da etapa |
| ferramenta | enum: extracao, ocr, rag, analise_documental, geracao_minuta, indicadores, relatorio, processamento, validacao |
| fontes_ids, modelo, versao_prompt | referências técnicas, sem texto de fonte ou prompt |
| entrada_sha256 | digest da entrada fornecido pelo pipeline |
| payload_sha256 | digest dos metadados/contexto calculado pelo serviço |
| relatorio_id, relatorio_versao | referência gerencial, ou null para solicitação |
| duracao_ms | tempo monotônico decorrido, incluindo espera pela transação |
| resultado, erro_codigo | concluida/null ou falha/FALHA_ETAPA |

Não há campo para mensagem, documento, resposta do modelo, anexo, prompt,
cabeçalhos, token ou senha. Identificadores têm tamanho e sintaxe limitados;
prefixos de campos sensíveis e padrões conhecidos de credenciais são
recusados em todas as referências técnicas, incluindo fontes: famílias
`gh[pousr]_`, `github_pat_`, `sk-` e Bearer, alinhadas ao verificador do
repositório. A allowlist não identifica
todo segredo possível dentro de um identificador: o pipeline confiável deve
enviar somente referências técnicas. Nunca converter conteúdo livre de
modelo em nome de etapa/modelo/fonte. O serviço também valida o formato na
leitura e não retorna campos extras eventualmente presentes em registros
alterados fora desta interface.

## Leitura HTTP

Montagem explícita depois de configurar as dependências autenticadas da #8:

```python
from app.operational.dependencies import actor, database
from app.operational.router_audit import build_audit_router

instance.include_router(build_audit_router(actor, database))
```

| GET | Acesso |
|---|---|
| `/api/v1/auditoria/solicitacoes/{protocolo}` | revisor_individual |
| `/api/v1/auditoria/relatorios/{relatorio_id}/{versao}` | gestor |

Consulta revalida perfil na sessão e no cadastro SQL ativo. Cidadão e
curador não recebem a auditoria. Não existe endpoint HTTP de gravação,
execução, aprovação ou liberação. Os schemas de dados v1 são preservados;
`main.py` monta as consultas e o OpenAPI as documenta. A configuração vem da
dependência API06, sem nova opção própria da auditoria. Paginação: `apos_id` exclusivo,
`limite` entre 1 e 100, ordenação estável por ID. Resultado `{eventos: [...]}`.

## Limite da retomada e integração pendente

A atomicidade cobre **somente SQL no banco operacional**, usando a Session
recebida. Não cobrir SQL em outra conexão, arquivos, chamadas de modelo,
envio de mensagem, HTTP, nós do n8n ou alterações em serviços externos. O
callback não deve fazer essas operações. Esta biblioteca não comprova
recuperação de execução externa e não oferece exatamente uma execução de
efeitos remotos. Integração n8n #17 precisa definir credencial de máquina,
fronteiras de transação e idempotência de cada efeito externo.

Os eventos desta biblioteca complementam os eventos de estado e entrega da
API07. A API09 #25 deve usar `situacao_anterior`, `situacao_nova`, categoria,
pendência e instante dos eventos de domínio para métricas de atendimento;
`duracao_ms` aqui mede uma etapa técnica, não o tempo de atendimento.

## Verificação e referências

Na árvore integrada com API06/API07, a suíte local executou 379 testes sem
falhas, com 44 skips por dependências opcionais da interface ausentes no host.
O CI Linux deverá exercer a suíte com essas dependências instaladas. Os
contratos e o OpenAPI gerado são conferidos separadamente antes do PR.

```powershell
python -m unittest tests.test_audit tests.test_audit_http -v
python scripts/export_contracts.py --check
```

Testes usam SQLite em arquivo e HTTP local real: callback+checkpoint
atômicos, callback com falha após flush, rollback de checkpoint interrompido,
bloqueio de commit indevido, reenvio, conflito de entrada/contexto,
concorrência, reinício e retomada por etapa, referências gerenciais,
paginação, campos privados recusados, exceções sanitizadas, perfis e ausência
de POST. Além das factories com identidades fictícias, um teste separado usa
login e sessões Bearer reais da API06 para conferir o isolamento das consultas
individuais e gerenciais na aplicação montada. Isso não comprova operação na VPS.

Materiais locais conferidos:

- Python 05, `Aula05_Minilab_Excecoes_Logging.docx.pdf`, pp. 4–9 e 13:
  exceções próprias, tratamento de falhas e separação de diagnósticos. A
  adaptação do projeto registra metadados sanitizados no banco; não copia o
  logging de linhas completas e tracebacks do exemplo didático.
- Agentes 03, `exemplos/exemplo03.py`: middleware e conferência antes de
  executar ferramentas.
- Agentes 14, `exemplos/workflow03-registro-de-falhas.json`: registro de falha
  por execução. O exemplo contém mensagem de erro/URL; esta interface usa
  somente código sanitizado e identificador.
- Agentes 15, `exemplos/workflow01-consolidacao-mensal.json`: consolidação,
  contagens determinísticas e separação do resumo produzido pelo modelo.

[Ensaio integrado do atendimento, do chat e da entrega gerencial](aceite-api08.md)
