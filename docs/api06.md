# API06 (#8) — autenticação, autorização e originais privados

O servidor oferece login, encerramento de sessão, autocadastro de cidadãos, cadastro autenticado de cidadãos e revisores, solicitações e anexos privados. A administração local provisiona o gestor inicial. Cada conta tem credenciais próprias.

## Preparar o banco e contas fictícias

Use Python 3.12 e `requirements.txt`. A migração **003** acrescenta credenciais, sessões e limite de tentativas; preserva os dados e o SQL congelado das versões 001 e 002. O comando existente cria uma cópia consistente antes de atualizar um banco anterior.

```sh
python scripts/manage_database.py migrate
python scripts/provisionar_usuario.py criar --id QA-ATOR-A --nome "Pessoa fictícia A" --perfil cidadao
python scripts/provisionar_usuario.py vinculo --titular QA-ATOR-A --solicitante QA-ATOR-A --tipo estudante_maior --verificado
```

O comando `criar` pede a senha duas vezes sem eco no terminal. Para revisor e gestor, provisionar outras contas com `--perfil revisor_individual` e `--perfil gestor`. Representação de terceiros exige cadastro e verificação explícitos do vínculo pelo operador; o corpo HTTP não verifica identidade. Nunca levar as senhas de teste ou o banco aos commits. Repetir `criar` com a mesma conta troca a senha e revoga suas sessões; alteração de nome/perfil/atividade exige procedimento de administração separado.

`EDUORIENTA_DATABASE_PATH` aponta ao SQLite gerenciado; `EDUORIENTA_PRIVATE_PATH` à raiz privada, por padrão `data/privado`. O provisionamento não executa migrações implicitamente. Sem banco inicializado, as operações retornam erro 503 sanitizado; `/health` e o catálogo de contratos continuam disponíveis.

## Cadastro na interface

Na tela **Entrar**, selecione **Cadastrar** e escolha suas próprias credenciais na tela **Cadastro**. Após a confirmação, o sistema volta à tela de login. O autocadastro habilita a área do cidadão e mantém a verificação do vínculo como uma operação administrativa. Para permitir pedidos de um cidadão já cadastrado, confira o vínculo e use o comando `vinculo` acima com os identificadores correspondentes.

Abra **Cadastro de usuários** na área autenticada. O gestor cadastra cidadãos. Um revisor individual ativo cadastra outros revisores autorizados pela equipe. O provisionamento local continua responsável pelas contas de gestor e pelos vínculos verificados de responsáveis e representantes.

Para um cidadão com vínculo próprio de estudante maior verificado, marque a opção correspondente. A conta usa seu identificador como código do próprio estudante. Para testar o isolamento em homologação, cadastre uma segunda conta cidadã com identificador fictício distinto. Entregue a senha inicial por um canal protegido e use a segunda conta em uma sessão separada.

O cadastro confere a sessão e o perfil dentro da transação, rejeita identificadores existentes e grava juntos a conta, a credencial, o vínculo próprio quando verificado e o evento `usuario_cadastrado`. O evento registra o operador, o identificador cadastrado, o perfil e a confirmação do vínculo.

## Rotas

| Método e rota | Entrada / controle |
| --- | --- |
| `POST /api/v1/auth/login` | JSON `usuario_id`, `senha`; devolve `access_token`, `token_type`, `expira_em`, `usuario` com id/nome/perfis |
| `POST /api/v1/auth/cadastro-cidadao` | JSON `usuario_id`, `nome`, `senha`; cria conta de cidadão (201), preserva contas existentes (409) e limita a 10 tentativas por origem e 60 no total por minuto (429) |
| `GET /api/v1/auth/me` | Identidade e perfis atuais, conferidos no banco |
| `POST /api/v1/auth/logout` | Revoga o token apresentado; resposta 204 |
| `POST /api/v1/usuarios` | Cadastro autenticado. JSON `usuario_id`, `nome`, `perfil`, `senha` e `estudante_maior_verificado` opcional. Resposta 201 com a identidade criada, 403 para perfil sem permissão e 409 para identificador existente |
| `POST /api/v1/solicitacoes` | `SolicitacaoCriarV1`; solicitante igual ao cidadão autenticado; vínculo verificado; idempotência da API05 |
| `GET /api/v1/solicitacoes` | Lista autorizada por perfil/vínculo |
| `GET /api/v1/solicitacoes/{protocolo}` | Cidadão vinculado ou revisor individual ativo |
| `POST /api/v1/solicitacoes/{protocolo}/anexos` | Bytes originais no corpo; query `nome` e `formato`; headers `X-Content-SHA256` e `Idempotency-Key`; cidadão vinculado |
| `GET /api/v1/solicitacoes/{protocolo}/anexos` | Metadados autorizados |
| `GET /api/v1/anexos/{id}` | Metadados autorizados, sem caminho de armazenamento |
| `GET /api/v1/anexos/{id}/conteudo` | Download autenticado, integridade reconferida, `attachment`, `no-store`, `nosniff` |
| `GET /api/v1/solicitacoes/{protocolo}/resposta` | Somente titular/representante cidadão com vínculo ativo e pedido respondido; devolve a projeção pública persistida |

Em homologação ou produção com o gateway, configure a chave em `secrets/cadastro-origem.env` conforme o [procedimento de deploy](deploy.md). O gateway repassa a mesma `EDUORIENTA_CADASTRO_CHAVE_ORIGEM` à API e à interface. Habilite a chave com a interface acessível exclusivamente pelo proxy HTTPS do projeto, que sobrescreve `X-Real-IP` com o endereço da conexão. A interface assina esse endereço na chamada interna. A API usa o endereço da conexão direta quando a assinatura estiver ausente ou inválida.

Enviar `Authorization: Bearer TOKEN` nas operações protegidas. Identidade, titularidade e papéis não vêm de cabeçalhos inventados pela interface. Gestor e curador não recebem acesso a anexos individuais pelo seu perfil. Um revisor pode conferir originais, mas isso não lhe dá o vínculo de titular na rota de resposta. Recurso ausente e recurso de outra pessoa têm a mesma resposta 404.

O corpo JSON tem limite de 64 KiB e os arquivos de **10 MiB**; a leitura do upload é limitada inclusive com transferência em partes. Cada arquivo tem sua própria requisição/erro. `Idempotency-Replayed` distingue o reenvio que reutilizou o resultado. Uma chave reutilizada com conteúdo diferente é recusada; reenvios concorrentes iguais não duplicam bytes ou metadados.

## Armazenamento e validação

Os nomes originais são metadados; o caminho real é exclusivamente `RAIZ_PRIVADA/anexos/{UUID}.bin`. Os bytes são criados com exclusividade, concluídos e sincronizados antes do commit dos metadados. Não há atualização ou exclusão automática desses objetos. Falha após a escrita pode deixar um órfão privado, nunca um registro público de arquivo incompleto; a seleção de backup deve seguir o banco, sem copiar órfãos. O backend não serve essa pasta como conteúdo estático. No Linux, diretórios novos usam modo 0700 e arquivos 0600; na VPS, atribuir os volumes ao UID/GID 10001 e restringir sua administração.

A validação confere SHA-256, limite, extensão/formato, UTF-8, JSON finito sem chaves duplicadas, estrutura CSV, assinatura/índice/fim de PDF, estrutura/CRC/limites do pacote DOCX/XLSX e assinaturas de áudio (WAV também confere amostras). Pacotes com travessia, links, criptografia, macros ou XML com DTD/entidades são recusados. Os arquivos nunca são executados. A interpretação completa de PDF e áudio e a extração dos campos pertencem à IA02/IA03/DAT01; o tipo textual/digitalizado de PDF continua declarado pela pessoa e a IA02 registra páginas mistas.

## Sessões e senhas

Senhas têm salt aleatório por registro e PBKDF2-HMAC-SHA256 com 600.000 iterações, usando `hashlib`; comparação com `hmac.compare_digest`. Tokens aleatórios de 256 bits têm somente seu SHA-256 no banco, validade de oito horas e revogação no logout/troca de senha. Conta ativa e perfis são relidos no servidor. Nem senha, token ou bytes privados são registrados nos eventos da operação.

Na criação de solicitações, a sessão, sua expiração, a conta ativa e o perfil cidadão são conferidos novamente após a leitura do corpo, na mesma transação que verifica o vínculo e grava o pedido ou seu recebimento idempotente. Revogações durante um envio lento impedem tanto uma nova criação quanto o reenvio de um resultado anterior.

Após oito falhas por origem em quinze minutos, o login retorna 429. Login bem-sucedido não zera o orçamento de palpites da origem. Não confiar em `X-Forwarded-For` recebido do cliente: proxy e terminação HTTPS serão configurados na #6. Sessões/cópias do banco são material privado, fora do Git; a restauração deve invalidar sessões antigas.

Base do curso: validação/exceções e biblioteca padrão de Python, persistência da Aula 11, configuração externa da Aula 17, isolamento de papéis de Agentes e `hashlib`/`hmac` dos exemplos de Dados. A derivação é uma escolha de implementação com esses módulos, não uma alegação de que há um exemplo de login pronto nas aulas. Referências técnicas do método: [Python 3.12 — derivação de chaves](https://docs.python.org/3.12/library/hashlib.html#key-derivation) e [OWASP — armazenamento de senhas](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html#pbkdf2).

## Validação

`python -m unittest tests.test_api06 -v` usa apenas contas e documentos fictícios em diretórios temporários: hashes/salts, sessão após reabertura, revogação, expiração, bloqueio de tentativas, papéis múltiplos, vínculo revogado, upload/download HTTP, hash/formato inválido, ZIP corrompido, nomes, reenvio concorrente e isolamento entre A/B/revisor/gestor. A suíte de migração continua verificando rollback, checksum e assinatura real do esquema. O aceite HTTPS e os testes funcionais da interface ficam para a integração e homologação.
