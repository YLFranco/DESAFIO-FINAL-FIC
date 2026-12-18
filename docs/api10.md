# API10 (#29) — Backup e restauração do banco e anexos

O procedimento recupera o SQLite operacional e os bytes dos anexos particulares. O ensaio isolado da VPS usa uma imagem local da API e dados sintéticos. A recuperação conjunta do n8n e do acervo continua pendente. A aplicação não expõe rotas de download ou restauração de backups.

## Contrato com o armazenamento API06

O banco é informado explicitamente. A raiz privada contém `anexos/{UUID-canônico}.bin`, conforme a #8. O arquivo deve ser criado exclusivamente, gravado e sincronizado antes da transação que registra `Anexo.id`, `sha256` e `tamanho_bytes`. Depois do registro, seus bytes são imutáveis e não são removidos pelo fluxo atual.

`sqlite3.Connection.backup` cria uma fotografia consistente, incluindo transações confirmadas que ainda estejam no WAL. O arquivo copiado é consolidado em modo DELETE, sem depender de arquivos WAL/SHM. A seleção dos anexos usa **o banco copiado**, não uma consulta posterior ao banco ativo. Cada arquivo copiado deve conferir com o hash e o tamanho registrados nessa fotografia. Arquivos órfãos, temporários ou confirmados apenas depois da fotografia ficam fora do pacote.

Esse procedimento admite novas gravações simultâneas sob o contrato de imutabilidade acima. Não dá suporte a alteração/remoção concorrente dos bytes nem à migração simultânea de esquema. Se uma futura política introduzir exclusão de anexos, combinar retenção/lock com o backup antes de habilitá-la. Enquanto isso, usar janela de manutenção para essas operações. Um anexo ausente ou divergente interrompe o backup; não há tentativa de esconder a inconsistência.

O módulo usa a biblioteca padrão e não importa os modelos ORM nem executa migrações. Confere integridade SQLite, chaves estrangeiras, presença das tabelas operacionais e sequência/checksums do histórico de migrações. A compatibilidade exata do esquema com o código continua sendo verificada por `Database` na abertura do banco restaurado.

### Banco em WAL e escritas contínuas

Em WAL, a cópia mantém uma transação de leitura na mesma versão do banco durante todos os blocos de 256 páginas. Gravações confirmadas em seguida ficam para o próximo pacote. O WAL pode crescer durante essa leitura. Conferir espaço livre antes de iniciar e evitar operações de migração.

Se o prazo de 60 segundos for excedido, preservar o último pacote válido. Não usar o destino incompleto. Registrar a falha sem dados pessoais, aguardar uma janela de menor escrita e repetir `criar` com outro nome de destino. Se a escrita continuar impedindo a conclusão, combinar uma pausa controlada nos produtores de escrita, repetir a cópia com destino novo e retomar os produtores após a verificação. Conferir com `verificar` e restaurar em isolamento antes do aceite. Nunca remover ou copiar manualmente os arquivos WAL e SHM do banco vivo.

## Pacote privado

```text
snapshot-nome/
  manifesto.json
  operacional.sqlite3
  private/
    anexos/
      UUID.bin
```

O manifesto informa formato/versão, data UTC, commit, versão do esquema, hash/tamanho do banco e de cada anexo, diretórios de origem e componentes pendentes. A lista de anexos precisa corresponder exatamente ao banco copiado. A validação recusa arquivos extras, links simbólicos, junções, nomes não canônicos e travessias de diretório. Checksums detectam alteração em relação ao manifesto; o pacote deve permanecer sob controle do operador, pois os hashes não são assinatura de autenticidade.

Os pacotes e as restaurações são recusados dentro de repositórios Git. Raízes de destino devem existir previamente; o destino precisa ser um **filho direto novo** dessa raiz. Caminhos que se sobreponham ao banco ativo, à raiz privada original ou ao pacote de origem são recusados. Não há sobrescrita, substituição automática do ambiente ativo ou exclusão de dados.

No Linux, criar raízes com modo `0700`; os diretórios gerados ficam `0700` e arquivos `0600`. A verificação recusa modos diferentes. No Windows, `chmod` não comprova proteção por ACL NTFS: o operador precisa preparar e conferir a ACL restrita das raízes. Manifesto e saída da CLI registram `acl_ntfs_requer_conferencia_do_operador`; os testes locais não declaram esse aceite. Não guardar os pacotes em diretório servido por HTTP, diretório público ou pasta sincronizada sem controle de acesso.

O banco pode conter hashes de senha e sessões, além dos dados particulares: **todo o pacote é confidencial**. A ferramenta não copia `.env`, chaves SSH, credenciais de provedor, configurações soltas ou outros arquivos da raiz privada. Essas credenciais externas exigem procedimento separado. Não publicar banco, anexos ou manifesto operacional no Git ou como evidência de CI. A CLI imprime somente resumo, contagens e limitações, sem nomes, protocolos ou caminhos de origem.

## Criar, conferir e restaurar

O administrador ajusta os caminhos ao ambiente e prepara as raízes fora do checkout. No Linux, executar os comandos como root no host.

```bash
install -d -m 700 /srv/eduorienta-backups /srv/eduorienta-recuperacoes

python scripts/backup_operacional.py criar \
  --database /srv/eduorienta-homologacao/shared/data/operacional.sqlite3 \
  --private-root /srv/eduorienta-homologacao/shared/private \
  --destinos-root /srv/eduorienta-backups \
  --destino /srv/eduorienta-backups/ensaio-20261214 \
  --commit COMMIT_COMPLETO_DE_40_CARACTERES

python scripts/backup_operacional.py verificar \
  --backup /srv/eduorienta-backups/ensaio-20261214

python scripts/backup_operacional.py restaurar \
  --backup /srv/eduorienta-backups/ensaio-20261214 \
  --destinos-root /srv/eduorienta-recuperacoes \
  --destino /srv/eduorienta-recuperacoes/ensaio-20261214 --preparar-api
```

Para um ensaio sem commit versionado, omitir `--commit` ou usar `local`. O pacote aceita qualquer esquema operacional com histórico sequencial reconhecido; o uso efetivo exige código e migrações compatíveis, sem downgrade automático.

A restauração confere o pacote inteiro **antes de criar o destino**. Copia o banco e os anexos para a árvore nova, verifica o banco novamente e sempre remove as linhas de `sessoes_autenticadas`, quando a tabela API06 existe. Não há opção para manter tokens antigos. Senhas e perfis permanecem no banco; a equipe deve rever contas e credenciais antes de ativar o ambiente recuperado. O pacote original e o banco ativo não são alterados.

`restauracao.json` registra o hash original, o novo hash do banco depois da invalidação das sessões, a quantidade removida, os anexos preservados e os componentes pendentes. Uma restauração não é automaticamente publicada nem promovida a novo pacote de backup. Para ativá-la, primeiro abrir o banco com a aplicação compatível em ambiente isolado, confirmar o protocolo/anexo/histórico/decisão e só então executar o procedimento operacional definido pela equipe. O CD existente não faz essa troca automaticamente.

Uma falha retorna código 1 e mensagem sanitizada. Pode restar uma árvore incompleta com dados privados; ela não deve ser ativada nem reutilizada como destino. `manifesto.json` é escrito apenas ao final da criação; um pacote incompleto ou alterado é recusado por `verificar`. Não há limpeza automática, retenção ou agendamento nesta preparação. O operador deve identificar e tratar cópias incompletas em diretório privado, sem apagar a única cópia válida.

### Operador e acesso pela API

Na VPS, o administrador executa a ferramenta como root a partir da versão revisada. O administrador lê os volumes ativos e controla os pacotes, o diretório de restauração e os comprovantes. A conta SSH de CD não executa esse procedimento. Não conceder leitura pública nem mudar o proprietário dos volumes em uso.

A opção `--preparar-api` só funciona como root no Linux. Depois de conferir a cópia e invalidar suas sessões, a ferramenta entrega somente o novo arquivo do banco e a nova árvore privada ao UID/GID `10001:10001`. Os diretórios continuam em 0700 e os arquivos em 0600. A raiz da restauração e o comprovante continuam com o administrador. Sem a opção, a restauração permanece com quem executou o comando.

Para conferir uma cópia na VPS, usar a imagem local compatível da API pelo ID completo. O exemplo só lê o banco e os anexos restaurados, sem rede e sem montar a raiz da homologação.

~~~bash
copia=/srv/eduorienta-recuperacoes/ensaio-20261214
imagem=$(docker inspect --format '{{.Image}}' eduorienta-homologacao-api-1)
docker run --rm -i --pull never --network none --read-only --user 10001:10001 \
  --cap-drop ALL --security-opt no-new-privileges:true --tmpfs /tmp \
  --mount "type=bind,src=$copia/operacional.sqlite3,dst=/app/data/operacional.sqlite3,readonly" \
  --mount "type=bind,src=$copia/private,dst=/app/private,readonly" \
  "$imagem" python -B - <<'PY'
from hashlib import file_digest
from pathlib import Path
from app.persistence.database import Database

db = Database(Path("/app/data/operacional.sqlite3"))
try:
    with db.session() as session:
        sql = session.connection().exec_driver_sql
        assert sql("SELECT COUNT(*) FROM sessoes_autenticadas").scalar() == 0
        for chave, tamanho, digest in sql("SELECT id, tamanho_bytes, sha256 FROM anexos"):
            anexo = Path("/app/private/anexos") / (chave + ".bin")
            assert anexo.stat().st_size == tamanho
            with anexo.open("rb") as arquivo:
                assert file_digest(arquivo, "sha256").hexdigest() == digest
    print("Esquema, sessões e anexos conferidos.")
finally:
    db.close()
PY
~~~

### Ensaio repetível com dados fictícios

Executar como administrador em Linux com Docker. A imagem deve ser confiável, local e compatível com os contratos e com o esquema de dados. O ensaio não recebe um caminho para o banco ativo. Cada execução cria uma área temporária exclusiva e a descarta ao terminar.

~~~bash
imagem=$(docker inspect --format '{{.Image}}' eduorienta-homologacao-api-1)
python3 -B scripts/ensaiar_backup_vps.py --image "$imagem"
~~~

Um contêiner cria o protocolo, anexo, histórico, decisão e sessão fictícios. O host cria e verifica o pacote, restaura em outro diretório e prepara a propriedade da cópia. Um segundo contêiner, sem rede e com as duas montagens somente para leitura, abre os dados pelo repositório da aplicação e compara o protocolo, os bytes e o hash, o histórico e a aprovação. O teste exige remoção da sessão apenas na cópia e verifica o pacote original de novo. O CI repete o roteiro na imagem que acabou de construir.

## Componentes complementares para a recuperação

Use uma área privada de backup fora do Git. Combine uma janela de manutenção para pausar os produtores de escrita da aplicação, as alterações de curadoria e os gatilhos do n8n. Aguarde as execuções em andamento antes de parar o n8n. Registre o SHA da aplicação, a imagem exata do n8n, os hashes dos componentes e o marco externo do índice. Só libere os produtores após finalizar a captura consistente. Se a captura falhar, preserve o último conjunto verificado.

### Banco do n8n com SQLite

Com o serviço n8n parado, execute no diretório do operador:

~~~bash
umask 077
n8n export:entities --outputDir="$PASTA_ENTIDADES_PRIVADA" --includeExecutionHistoryDataTables=true
~~~

Execute com a mesma versão e variáveis privadas do serviço em uso. Preserve `entities.zip` e o SHA-256 em armazenamento privado. Preserve separadamente a chave de criptografia, o arquivo de ambiente e os demais segredos no controle do operador. Se o n8n estiver configurado para guardar arquivos binários ou dados de nós no volume, preserve também esses diretórios durante a pausa. O ZIP de entidades contém o banco lógico, inclusive dados potencialmente sensíveis. Restrinja acesso e retenção a quem opera a restauração.

Em um contêiner descartável, sem rede e com volume novo, configure a mesma versão, a chave recuperada pelo canal privado e a configuração de armazenamento correspondente. Trabalhe em uma cópia do diretório de entidades e confira seu hash. O n8n inicializa tabelas padrão mesmo em volume novo. O comando abaixo limpa essas tabelas antes de importar. Só o execute na cópia descartável:

~~~bash
n8n import:entities --inputDir="$COPIA_ENTIDADES_PRIVADA" --truncateTables=true
~~~

Com o serviço ainda offline, confirme pelo CLI ou SQLite os IDs, o estado, as versões dos workflows e os registros esperados. Em homologação, confira também uma credencial de teste, o histórico necessário e os metadados ou arquivos binários, se a instalação os usa. Use saída sanitizada. O ensaio local em n8n 2.42.5 restaurou um workflow fictício inativo e confirmou ID, estado e nó com um novo processo. A comprovação com a configuração real e os workflows operacionais ainda depende de execução na VPS.

### Acervo e índice

Preserve o pacote controlado aprovado pela IA01 e o catálogo da release. Recupere o registro de revogações reconciliado com a curadoria e use o [roteiro de reconstrução do índice](indice-chromadb.md#reconstrução-e-recuperação). A pesquisa usa a autorização vigente e a reconstrução parte da fonte original autorizada. Exija o marco externo atual antes de aceitar a cópia. Em isolamento, valide uma citação vigente, a ausência de fonte revogada e a persistência após reabertura.

## Matriz de evidência e trabalho pendente

| Critério da #29 | Evidência desta entrega | Situação |
|---|---|---|
| Banco consistente e anexos referenciados | Testes com SQLite real, writer concorrente em WAL, arquivo posterior ao snapshot e checagem de hashes/tamanhos | Teste multietapa com quatro commits e teste de prazo excedido |
| Recuperar protocolo, bytes, histórico e decisão | Teste abre o banco restaurado por `RepositorioOperacional` e confere os registros/bytes | Conferido no ensaio isolado da VPS |
| Invalidação de sessões recuperadas | Teste com tabela `sessoes_autenticadas`, tokens removidos apenas da cópia e hash final registrado | Conferido no esquema da API06 em contêiner na VPS |
| Caminhos privados e destinos restritos | Testes de sobrescrita, travessia, origem, Git, adulteração e CLI | Exercitado localmente; symlinks dependem da permissão do SO |
| Permissões Linux 0700/0600 | Implementação e teste condicionado a POSIX | Exercitado em Linux com API sob UID 10001 |
| Dados/configurações do n8n e segredos externos | Roteiro de exportação e restauração das entidades, com segredos e armazenamento binário tratados separadamente | Ensaio fictício passou. Falta a configuração operacional |
| Acervo autorizado e reconstrução/restauração do Chroma | CLI reconstrói com catálogo vigente, ZIP verificado e marco externo | Ensaio com ZIP e PDF fictícios passou. Falta o pacote controlado da F03 na restauração isolada |
| Fonte removida não reaparecer por cache/backup | Ensaio recusa índice e registro antigos compatíveis entre si e confirma que a fonte retirada continua excluída após reconstruir | Exercitado com fixture. Falta a verificação do conjunto operacional |
| Reiniciar/atualizar contêiner e restaurar na VPS | Restauração entre dois contêineres descartáveis na VPS em 16/12/2026 | Parcial. Faltam o conjunto integrado e o aceite da versão publicada |

Antes do aceite integral, executar o roteiro em ambiente autorizado com a configuração efetiva do n8n e o ZIP controlado. Aplicar a política de retenção e cópia externa do operador. Registrar evidências sanitizadas da recuperação, da reabertura após reinício e da preservação do protocolo e do acervo na mesma composição.

## Verificação e referências das aulas

```bash
python -B -m unittest tests.test_backup -v
python -B scripts/check_repository.py
```

Base usada: persistência SQLite de `Aulas/1 - Python para IA/Aula 11/main_sqlite.py`; logging e tratamento de erros de Python 5, com exemplo em `Aulas/1 - Python para IA/desafios/Desafio-01-python/src/relatorios.py`; identificação/export de workflows em `Aulas/4 - Agentes Autônomos/Aula13/exemplos/cliente_n8n.py`; exemplo de cópia de workflows em `Aulas/4 - Agentes Autônomos/aula15/exemplos/workflow03-backup-workflows.json`. O exemplo da aula exporta workflows e não comprova recuperação integral do n8n. A API `sqlite3.backup` já é usada no repositório por `scripts/manage_database.py` para a cópia pré-migração.
