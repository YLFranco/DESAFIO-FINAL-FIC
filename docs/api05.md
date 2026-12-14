# API05 — Persistência operacional (#7)

Esta entrega implementa SQLAlchemy/SQLite, sessões, transações, protocolos e idempotência como uma camada **interna**. Não adiciona endpoints operacionais: autenticação, autorização por sessão/token e upload/download privado pertencem à #8. A máquina completa de estados e a integração de revisão/liberação pertencem à #13; a auditoria por etapa e a retomada API/n8n pertencem à #23.

## Banco e separação do acervo

`EDUORIENTA_DATABASE_PATH` configura o arquivo, por padrão `data/operacional.sqlite3`. O caminho relativo é resolvido a partir do diretório de execução. Em contêiner, executar de `/app` usa o bind mount `/app/data`; na VPS, preparar sua propriedade e permissões conforme `docs/deploy.md`. O arquivo e suas cópias ficam fora do Git. Importar a aplicação ou consultar `/health` não cria nem migra o banco.

O esquema tem 16 tabelas operacionais:

| Grupo | Registros e integridade |
| --- | --- |
| Pessoas | `usuarios`, `papeis_usuario`, `vinculos_usuario`: titular e solicitante separados, perfil e vínculo confirmado armazenados |
| Solicitação | `solicitacoes`, `contadores_protocolo`: protocolo e número únicos, categoria/ciclo, situação, versão, datas e chave de criação |
| Entrada | `anexos`, `extracoes`: anexo particular por protocolo, hash, metadados e extrações versionadas com origem e valores nulos preservados |
| Individual | `versoes_individuais`, `revisoes_individuais`, `entregas_individuais`: versão única por protocolo, decisão do revisor e destinatário vinculados à versão/protocolo corretos |
| Gerencial | `versoes_gerenciais`, `revisoes_gerenciais`, `entregas_gerenciais`: versões, decisão gerencial e publicação independentes das individuais |
| Controle | `idempotencias`, `eventos`, `schema_migrations`: resposta do efeito, eventos mínimos e evolução do esquema |

Não há tabela de fontes, documentos institucionais ou índice RAG neste banco. Referências citadas nas minutas são snapshots do contrato e não autorizam uma fonte. O catálogo `acervo/` e o futuro índice Chroma continuam separados. Anexos não são promovidos a fontes; esta etapa persiste seus metadados, sem implementar recebimento dos bytes ou armazenamento/download privado da #8.

As FKs são habilitadas em **cada conexão**, e as relações usam `RESTRICT` para impedir exclusões que perderiam histórico. Datas de colunas operacionais são gravadas em ISO UTC e lidas com fuso; snapshots JSON preservam o contrato. A camada valida os objetos Pydantic antes da gravação. Alterar os snapshots diretamente por SQL não substitui essas validações; somente componentes internos confiáveis devem usar o repositório.

## Inicialização e migração explícitas

Com Python 3.12 e dependências instaladas, executar da raiz:

```bash
python scripts/manage_database.py status
python scripts/manage_database.py migrate
python scripts/manage_database.py status
```

Para um arquivo explícito:

```bash
python scripts/manage_database.py migrate --database /diretorio/privado/operacional.sqlite3
```

`status` não cria um arquivo ausente. `migrate` inicializa um banco vazio e aplica migrações pendentes dentro de uma transação. A versão 1 contém o SQL inicial congelado; a 2 adiciona o índice de eventos por protocolo/instante. Os SQLs são recursos do pacote em `app/persistence/migrations/`; SHA-256 do texto UTF-8 com LF é registrado em `schema_migrations`. Não se usa `executescript`, `drop_all`, recriação destrutiva ou aplicação automática durante importação/health check.

Antes de atualizar um banco versionado existente, o comando de administração cria uma cópia consistente pela API `sqlite3.backup`, verifica a integridade e informa o caminho. Essa cópia anterior à migração não substitui a política de backup/restauração de produção da #29. Chamadas diretas a `Database.migrate()` por código interno não criam backup automaticamente: a ferramenta de administração é o procedimento operacional recomendado.

Banco não gerenciado, histórico incompleto, checksum alterado, esquema futuro, downgrade ou divergência em tabelas/colunas/constraints/índices/views/triggers são recusados sem reparar ou apagar os dados. A estrutura real é comparada ao SQL versionado, não somente ao número de versão. Falha de migração reverte DDL e histórico na mesma transação.

Para evoluir o esquema:

1. Parar os consumidores que gravam no banco e registrar a versão atual e o backup consistente.
2. Adicionar **novo** SQL numerado e sua entrada em `MIGRATIONS`, em PR revisado; preservar os arquivos/checksums já aplicados. Alterar os modelos junto da nova migração, sem editar o baseline para acomodar o estado novo.
3. Testar um banco da versão anterior com dados, falha injetada, repetição e leitura após atualização. Aplicar primeiro em cópia/homologação.
4. Executar a ferramenta de administração no ambiente e conferir o resultado antes de iniciar os consumidores da versão nova.
5. Em falha, preservar o banco e o backup para investigação. Rollback de código não desfaz uma migração; restauração/migração corretiva exige procedimento próprio e compatibilidade da aplicação.

## Protocolos e reenvio

O protocolo segue `LAB-EDU-0001`, sem equivalência com numeração oficial. O contador é incrementado na mesma transação do pedido; uma restrição única protege protocolo e número. Não há `count()+1`. Ao ultrapassar 9999, o formato continua válido, por exemplo `LAB-EDU-10000`.

Uma operação idempotente usa `UNIQUE(titular_id, operacao, chave)`, fingerprint SHA-256 do JSON canônico e resultado persistido. O titular é o dono do pedido nas operações individuais; na publicação gerencial, o escopo usa o usuário gestor que solicitou a operação.

| Situação | Comportamento |
| --- | --- |
| Mesmo titular/operação/chave e conteúdo | Retorna o resultado original com `repetida=True` |
| Mesma chave com outro conteúdo nesse escopo | `ConflitoPersistencia`, sem substituir o registro |
| Mesma chave em outro titular ou operação | Escopo independente |
| Arquivo com o mesmo SHA em pedidos distintos | Ambos os pedidos e anexos legítimos são preservados |
| Mesma entrega/versão com outra chave | Retorna a entrega existente, sem novo efeito ou evento de entrega |
| Falha após pedido/entrega/evento/idempotência | Rollback de todas as gravações; retry pode concluir uma vez |
| Usuário inativo ou vínculo não confirmado | Recusa antes de devolver resultado em cache |

A resposta idempotente é um snapshot: reenvio da criação devolve a confirmação original, enquanto `obter_solicitacao` consulta a situação atual. Replay de uma entrega histórica conserva seu resultado; uma nova tentativa de entregar versão superada é recusada. Versões aceitam apenas inteiros positivos, sem coerção de booleanos, texto ou floats.

SQLite permite um escritor por vez. As transações de escrita começam com `BEGIN IMMEDIATE`; as de leitura usam `BEGIN`. O prazo padrão de espera é 10 segundos, configurável no construtor entre zero e 60. Esgotado o prazo, `DatabaseBusy` informa a necessidade de tentar novamente com a mesma chave. Não há reserva de idempotência confirmada fora da transação nem locks somente em memória para proteger concorrência entre processos/conexões. A adequação desse limite de SQLite ao volume real será validada na infraestrutura.

## Uso interno pelas próximas tarefas

```python
from pathlib import Path
from app.contracts.v1.enums import Perfil, Vinculo
from app.contracts.v1.models import SolicitacaoCriarV1
from app.persistence import Database
from app.persistence.repository import RepositorioOperacional

db = Database(Path("data/operacional.sqlite3"))
db.migrate()  # instalacao de desenvolvimento; usar a CLI no ambiente operacional
repo = RepositorioOperacional(db)
repo.registrar_usuario("FICTICIO-A", "Pessoa ficticia", [Perfil.CIDADAO])
repo.registrar_vinculo("FICTICIO-A", "FICTICIO-A", Vinculo.ESTUDANTE_MAIOR, verificado=True)
resultado = repo.criar_solicitacao(SolicitacaoCriarV1(
    titular_id="FICTICIO-A", solicitante_id="FICTICIO-A", vinculo=Vinculo.ESTUDANTE_MAIOR,
    mensagem="DADO FICTICIO, SEM VALIDADE. Conferir documentos.",
    categoria="SED10", ano_letivo=2027, chave_idempotencia="envio-ficticio-1",
))
print(resultado.dados.protocolo, resultado.repetida)
db.close()
```

Provisionamento e confirmação de vínculo são operações internas confiáveis; os valores do exemplo não demonstram identidade, maioridade ou representação real. A #8 deverá estabelecer identidade pelo mecanismo de autenticação e autorizar cada chamada, sem confiar nos IDs/perfis enviados pelo navegador ou n8n.

`salvar_minuta` e `salvar_relatorio` recebem versões aguardando revisão. Decisões individuais e gerenciais são registradas separadamente, com papel correspondente e referência exata. Uma decisão existente não é sobrescrita por reprocessamento. Os métodos internos de entrega/publicação exigem a decisão aprovada da versão vigente, constroem o snapshot e gravam o efeito atomicamente. Esses guardas de integridade não equivalem à máquina completa de transições, concorrência otimista, endpoints ou aprovação humana da #13.

Os eventos desta entrega registram os efeitos mínimos uma vez, sem copiar mensagens/documentos pessoais. Auditoria detalhada de cada recebimento, retry, ferramenta, modelo, prompt e retomada será integrada na #23. Os indicadores de reenvios e as jornadas finais não são declarados concluídos por esta entrega.

## Verificação e base das aulas

```bash
python -m unittest discover -s tests -v
python scripts/check_repository.py
python scripts/export_contracts.py --check
python tests/qa01/validar_offline.py
python scripts/validar_acervo.py --estrutural
python -m pip check
```

Os testes usam arquivos SQLite temporários, conexões independentes, concorrência, reinício, falhas intermediárias e upgrade com dados. Não acessam IA, SEDUC, VPS ou dados pessoais reais. A integração de produção depende das tarefas #6/#8/#13/#23 e dos respectivos testes.

Base: Python 11 (`main_sqlalchemy.py` e seção 3 do material, SQLite/SQLAlchemy/Session/commit/rollback), Engenharia de Dados Dia 11 — Desafio 1 (`ingestao/persistencia.py` e `documentacao/arquitetura.md`, unicidade/upsert/transações) e Agentes 15, seção 6 (reexecução após falha sem sobrescrever dados decididos por humanos). Migrações usam SQL, Python padrão e SQLAlchemy; não foi acrescentado Alembic. Detalhes do controle transacional e FKs foram conferidos na [documentação SQLAlchemy/SQLite](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html).
