# Evidência técnica API05 (#7)

Validação em 13/12/2026, sobre branch `feat/7-api05-persistencia`, originada da release `6eeb2df64dd2385b0b103e1602cf7ef72390c4e1`. Dados de teste exclusivamente fictícios em bancos temporários; sem uso de IA, VPS ou sistemas institucionais.

| Verificação local | Resultado |
| --- | --- |
| `python -B -m unittest discover -s tests` | 202 testes, 201 aprovados e 1 ignorado no Windows (symlink do deploy, previsto para execução Linux) |
| `python scripts/check_repository.py` | 40 arquivos Python aprovados; zero exports n8n reais |
| `python scripts/export_contracts.py --check` | 13 contratos conferidos, sem mudanças de esquema público |
| `python tests/qa01/validar_offline.py` | Seis verificações aprovadas |
| `python scripts/validar_acervo.py --estrutural` | Sem erros; fontes continuam pendentes, sem autorização automática |
| `python -m pip check` | Sem dependências incompatíveis |
| Build do wheel e importação a partir do arquivo, fora do checkout | Ambos os SQLs incluídos; banco migrado para versão 2 pelo pacote distribuído |

Cobertura nova: concorrência com duas engines, uma criação por reenvio e protocolos distintos em envios distintos; mesmo SHA em pedidos legítimos; leitura após reinício; rollback após gravação do pedido/entrega/evento/idempotência; versões/revisões individuais e gerenciais separadas; entrega repetida sem duplicar; vínculo e perfil armazenados; imutabilidade de decisão; protocolo após 9999; migração com dados, falha DDL, checksum, esquema desconhecido/futuro/alterado; cópia consistente anterior ao upgrade.

A revisão técnica independente identificou e levou à correção de três regressões: nova entrega de versão superada, coerção de `True` para versão 1 e histórico de migrações válido mascarando estrutura divergente. Testes específicos cobrem os casos, preservando replay de entrega histórica.

O CI do PR também construirá a imagem, gravará um usuário fictício no SQLite do diretório persistente, recriará o contêiner e consultará o mesmo registro. O resultado dessa execução será vinculado no PR e na Issue após terminar; este registro local não alega execução antecipada.

Entrega interna, sem endpoints operacionais ou autenticação da #8, sem máquina completa de estados da #13 e sem auditoria/retomada completa da #23. Não houve implantação ou aceite em VPS. Revisão por integrante da equipe será registrada no PR; auditoria por agente não é apresentada como revisão humana.
