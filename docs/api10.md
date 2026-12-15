# API10 (#29) — Backup e restauração operacional parcial

Esta entrega prepara e testa **localmente** a recuperação do banco operacional e dos bytes dos anexos particulares. A Issue #29 permanece aberta: ainda não comprova backup integral, execução na VPS, recuperação do n8n nem reconstrução do índice. A aplicação não recebe uma rota para baixar ou restaurar backups.

## Contrato com o armazenamento API06

O banco é informado explicitamente. A raiz privada contém `anexos/{UUID-canônico}.bin`, conforme a #8. O arquivo deve ser criado exclusivamente, gravado e sincronizado antes da transação que registra `Anexo.id`, `sha256` e `tamanho_bytes`. Depois do registro, seus bytes são imutáveis e não são removidos pelo fluxo atual.

`sqlite3.Connection.backup` cria uma fotografia consistente, incluindo transações confirmadas que ainda estejam no WAL. O arquivo copiado é consolidado em modo DELETE, sem depender de arquivos WAL/SHM. A seleção dos anexos usa **o banco copiado**, não uma consulta posterior ao banco ativo. Cada arquivo copiado deve conferir com o hash e o tamanho registrados nessa fotografia. Arquivos órfãos, temporários ou confirmados apenas depois da fotografia ficam fora do pacote.

Esse procedimento admite novas gravações simultâneas sob o contrato de imutabilidade acima. Não dá suporte a alteração/remoção concorrente dos bytes nem à migração simultânea de esquema. Se uma futura política introduzir exclusão de anexos, combinar retenção/lock com o backup antes de habilitá-la. Enquanto isso, usar janela de manutenção para essas operações. Um anexo ausente ou divergente interrompe o backup; não há tentativa de esconder a inconsistência.

O módulo usa a biblioteca padrão e não importa os modelos ORM nem executa migrações. Confere integridade SQLite, chaves estrangeiras, presença das tabelas operacionais e sequência/checksums do histórico de migrações. A compatibilidade exata do esquema com o código continua sendo verificada por `Database` na abertura do banco restaurado.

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

Exemplo Linux; ajustar os caminhos explícitos ao ambiente. Preparar as raízes fora do checkout, com o usuário operacional:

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
  --destino /srv/eduorienta-recuperacoes/ensaio-20261214
```

Para um ensaio sem commit versionado, omitir `--commit` ou usar `local`. O pacote aceita qualquer esquema operacional com histórico sequencial reconhecido; o uso efetivo exige código e migrações compatíveis, sem downgrade automático.

A restauração confere o pacote inteiro **antes de criar o destino**. Copia o banco e os anexos para a árvore nova, verifica o banco novamente e sempre remove as linhas de `sessoes_autenticadas`, quando a tabela API06 existe. Não há opção para manter tokens antigos. Senhas e perfis permanecem no banco; a equipe deve rever contas e credenciais antes de ativar o ambiente recuperado. O pacote original e o banco ativo não são alterados.

`restauracao.json` registra o hash original, o novo hash do banco depois da invalidação das sessões, a quantidade removida, os anexos preservados e os componentes pendentes. Uma restauração não é automaticamente publicada nem promovida a novo pacote de backup. Para ativá-la, primeiro abrir o banco com a aplicação compatível em ambiente isolado, confirmar o protocolo/anexo/histórico/decisão e só então executar o procedimento operacional definido pela equipe. O CD existente não faz essa troca automaticamente.

Uma falha retorna código 1 e mensagem sanitizada. Pode restar uma árvore incompleta com dados privados; ela não deve ser ativada nem reutilizada como destino. `manifesto.json` é escrito apenas ao final da criação; um pacote incompleto ou alterado é recusado por `verificar`. Não há limpeza automática, retenção ou agendamento nesta preparação. O operador deve identificar e tratar cópias incompletas em diretório privado, sem apagar a única cópia válida.

## Matriz de evidência e trabalho pendente

| Critério da #29 | Evidência desta entrega | Situação |
|---|---|---|
| Banco consistente e anexos referenciados | Testes com SQLite real, writer concorrente em WAL, arquivo posterior ao snapshot e checagem de hashes/tamanhos | Exercitado localmente |
| Recuperar protocolo, bytes, histórico e decisão | Teste abre o banco restaurado por `RepositorioOperacional` e confere os registros/bytes | Exercitado localmente |
| Invalidação de sessões recuperadas | Teste com tabela `sessoes_autenticadas`, tokens removidos apenas da cópia e hash final registrado | Exercitado localmente com tabela equivalente; integrar com a #8 |
| Caminhos privados e destinos restritos | Testes de sobrescrita, travessia, origem, Git, adulteração e CLI | Exercitado localmente; symlinks dependem da permissão do SO |
| Permissões Linux 0700/0600 | Implementação e teste condicionado a POSIX | Não executado no Windows; executar no CI Linux |
| Dados/configurações do n8n e segredos externos | Listados como componentes pendentes; nenhum export é tratado como backup completo | Não implementado; depende da #24 e configuração real |
| Acervo autorizado e reconstrução/restauração do Chroma | Listados como componentes pendentes; inventário antigo não é restaurado sobre a autorização vigente | Não implementado; depende da #15 |
| Fonte removida não reaparecer por cache/backup | Não há restauração de acervo/cache/índice nesta preparação; ensaio de retirada ainda necessário | Não executado; integrar #15/#24 |
| Reiniciar/atualizar contêiner e restaurar na VPS | Testes de contêiner existentes não substituem esse ensaio completo | Não executado; depende da VPS/#6 |

Antes do aceite integral: definir consistência/quiescência do n8n e seus dados/configurações, recuperação separada dos segredos, retenção/cópia externa e teste de perda do ambiente. Restaurar/reconstruir o índice somente após reconciliar as fontes com a autorização atual; exclusão/restrição vigente não pode ser desfeita por um inventário antigo. Registrar evidências sanitizadas de reinício, atualização, recuperação e abertura do protocolo em ambiente separado.

## Verificação e referências das aulas

```bash
python -B -m unittest tests.test_backup -v
python -B scripts/check_repository.py
```

Base usada: persistência SQLite de `Aulas/1 - Python para IA/Aula 11/main_sqlite.py`; logging e tratamento de erros de Python 5, com exemplo em `Aulas/1 - Python para IA/desafios/Desafio-01-python/src/relatorios.py`; identificação/export de workflows em `Aulas/4 - Agentes Autônomos/Aula13/exemplos/cliente_n8n.py`; exemplo de cópia de workflows em `Aulas/4 - Agentes Autônomos/aula15/exemplos/workflow03-backup-workflows.json`. O exemplo da aula exporta workflows e não comprova recuperação integral do n8n. A API `sqlite3.backup` já é usada no repositório por `scripts/manage_database.py` para a cópia pré-migração.
