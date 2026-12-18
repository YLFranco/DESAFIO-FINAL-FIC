# Entrega contínua da stack — API04 (#14)

O CD publica **API, Streamlit e n8n** pelo mesmo projeto Compose de cada ambiente. Um push em `release` pode publicar em `homologacao`; um push em `main`, em `producao`. O job depende do sucesso de **Testes e validacoes** e **Container e persistencia**. PRs não implantam nem recebem os secrets de implantação. A descrição da entrega e seus limites estão em [api04.md](api04.md).

O código prepara esse fluxo; a ativação depende das configurações manuais do GitHub e do provisionamento administrativo descritos abaixo. A homologação já teve DNS e HTTPS validados em operação privada. Isso não confirma o novo gateway, não habilita o CD e não representa aceite de produção. IP, domínio contratado, fingerprint, chaves e evidências reais permanecem fora do Git. Os exemplos usam apenas `.example`, `IP_DA_VPS` e `SHA256:FINGERPRINT`.

## Preparação administrativa

O host de referência é Ubuntu 24.04, com Docker e Compose plugin. O operador `root` prepara cada ambiente antes de autorizar sua chave de CD. Usar raízes, portas, contas e chaves distintas; os ambientes compartilham a máquina, mas não os diretórios persistentes.

| Item | Homologação | Produção |
| --- | --- | --- |
| Branch | `release` | `main` |
| GitHub Environment | `homologacao` | `producao` |
| Raiz | `/srv/eduorienta-homologacao` | `/srv/eduorienta-producao` |
| Projeto Compose | `eduorienta-homologacao` | `eduorienta-producao` |
| API em loopback, exemplo | `8001` | `8000` |
| UI em loopback, exemplo | `18501` | `8501` |
| n8n em loopback, exemplo | `15678` | `5678` |

Cada raiz contém `releases/<SHA>/`, `shared/` e `secrets/`. O engine exige os volumes já provisionados: `shared/{data,logs,private,chroma}` pertencem a `10001:10001` e `shared/n8n` a `1000:1000`, com acesso restrito. `data/operacional.sqlite3` precisa existir e ter schema compatível. Não aplicar `chown` recursivo sobre dados existentes durante uma publicação. A UI não monta o banco nem os anexos. `chroma` reserva a persistência do índice; sua existência não comprova RAG integrado.

`secrets/` pertence a `root:root`, modo `0700`. Seus arquivos `deploy.json` e `n8n.env` pertencem a `root:root`, modo `0600`. A configuração de portas e da imagem n8n vem exclusivamente desse arquivo privado; o runner não pode alterá-la pelo protocolo de deploy. Exemplo de estrutura, substituindo a versão pela imagem exata já aprovada no ambiente:

```json
{
  "api_port": 8001,
  "ui_port": 18501,
  "n8n_port": 15678,
  "n8n_image": "n8nio/n8n:VERSAO_EXATA"
}
```

`VERSAO_EXATA` é um placeholder de documentação, não uma imagem executável. Não usar `latest` nem atualização automática. Conservar a chave de cifragem existente em `n8n.env`; recriá-la pode impedir a leitura das credenciais persistidas. Uma mudança de versão n8n exige backup e plano administrativo próprios antes do CD, pois o estado persistente pode sofrer migrações incompatíveis.

A migração SQLite é **sempre administrativa e explícita**. Antes de qualquer troca, o engine faz preflight usando tanto a imagem atual registrada quanto a alvo, inclusive em rollback; na adoção sem estado anterior, verifica a imagem adotada. Recusa a operação se o schema estiver ausente, antigo, futuro, divergente ou incompatível com qualquer uma dessas imagens. O operador faz backup e revisa a compatibilidade das versões de ida e retorno antes de executar `scripts/manage_database.py migrate`, conforme [api03.md](api03.md). O gateway não oferece uma operação de migração. Nenhum deploy ou rollback reverte banco, anexos, índice, credenciais ou estado n8n.

## Credenciais privadas da API

Somente na VPS, cada arquivo opcional pertence a root, modo 0600, dentro de secrets/ do ambiente. Gravar uma única atribuição literal por arquivo, sem aspas, espaços, comentários ou outras variáveis. Os tokens aceitam letras e números ASCII, ponto, hífen e sublinhado.

| Arquivo | Variável | Uso |
| --- | --- | --- |
| openai.env | OPENAI_API_KEY | Chave do provedor, até 512 caracteres |
| n8n-api.env | EDUORIENTA_N8N_CHAVE_API | Serviço n8n para a API, de 32 a 128 caracteres |
| n8n-evento.env | EDUORIENTA_N8N_CHAVE_EVENTO | Entrada da API no webhook, de 32 a 128 caracteres |
| cadastro-origem.env | EDUORIENTA_CADASTRO_CHAVE_ORIGEM | Assinatura da origem do autocadastro, de 32 a 128 caracteres |

O n8n envia a chave de serviço no cabeçalho `X-EduOrienta-Workflow-Key` da API. Para a orientação geral da UI04, a API envia a chave de evento no cabeçalho `X-EduOrienta-Evento` do webhook interno `http://n8n:5678/webhook/eduorienta/orientacoes`. Esse endereço fica fixo no overlay administrativo. O arquivo de evento é opcional e exige o de serviço com valor distinto. Sem a chave de evento o chat fica indisponível. As duas chaves são independentes da cifragem do n8n em n8n.env. Vincule as credenciais aos nós correspondentes antes de ativar os workflows. Nunca mover esses valores para o Git ou para os secrets de transporte do GitHub. O overlay administrativo define o diretório /app/index e desativa o acervo fictício. A configuração privada só pode mudar as credenciais previstas nessa tabela. A construção das imagens e o teste de esquema dispensam esses tokens.

Para publicar o autocadastro com origem assinada, o operador prepara `secrets/cadastro-origem.env` com uma chave aleatória exclusiva do ambiente, no mesmo formato e com as mesmas permissões dos demais arquivos. Instale a atualização da cópia confiável de `deploy_stack.py` antes de publicar a release que declara a chave. O preflight exige a declaração na API e na interface, confere a configuração efetiva e para antes do build quando o arquivo estiver ausente. A chave chega apenas à API e à interface durante a ativação. Antes da homologação funcional, confirme que a UI é acessível pelo proxy que sobrescreve `X-Real-IP`. O Compose das releases anteriores continua válido e essas versões podem ser restauradas com o arquivo privado presente.

Se uma credencial ativa divergir dos arquivos, interromper a publicação. Corrigir a configuração ou realizar rotação administrativa com a versão atual, verificando os três serviços antes de tentar publicar novamente. A remoção de uma chave ativa também exige essa operação.

## Instalar o gateway confiável

A chave de CD autentica uma conta SSH exclusiva de cada ambiente. Essa conta não integra o grupo `docker`, não recebe shell de administração, escrita nas releases/segredos ou `sudo` amplo. O acesso a Docker fica no gateway instalado por `root`; acesso direto ao daemon equivaleria a controle amplo do host.

O operador revisa e instala a cópia confiável de `deploy_gateway.py`, `receive_release.py`, `deploy_stack.py`, `deploy_vps.py`, `check_vps_runtime.py` e `deploy_stack.images.yml` em `/usr/local/lib/eduorienta/scripts/`, pertencente a `root`, sem escrita pela conta SSH. O overlay de imagens é aplicado por último e fixa API/UI nos IDs OCI registrados, inclusive em rollback; não vem da release recebida. A conta pública de exemplo é `eduorienta-ci-exemplo`, com home `/var/lib/eduorienta-ci-exemplo` e subdiretório `.ssh` pertencentes a root, modo `0755`, e `authorized_keys` de root, modo `0644`. Esse arquivo contém somente a chave pública: a conta precisa conseguir lê-lo durante a autenticação OpenSSH, mas não pode modificá-lo ou remover o forced command. A chave privada permanece fora desses caminhos, em arquivo `0600` ou ACL equivalente restrita. O forced command é `sudo -n /usr/bin/python3 -E -s /usr/local/lib/eduorienta/scripts/deploy_gateway.py homologacao`, combinado com `restrict` na entrada da chave. Produção usa conta/chave próprias e ambiente fixo `producao` quando for preparada.

A regra `sudoers` permite somente essa linha exata, com `env_reset`, `secure_path` administrativo e preservação apenas de `SSH_ORIGINAL_COMMAND`, que o gateway valida como dado. As opções Python `-E -s` ignoram configuração Python externa e site packages do usuário. Conferir o provisionador e as opções antes de instalar. O comando remoto só admite `deploy SHA HASH REQUEST`, com formatos estritos; rollback permanece administrativo. Não oferece shell arbitrário, PTY, forwarding ou upload SCP/SFTP. Uma chave de homologação não pode selecionar produção.

O gateway instalado **não é atualizado pelo pacote recebido**. Releases são código não confiável para fins de privilégio: o gateway executa sua cópia administrativa do engine, não o script da release. Atualizações futuras dessa base exigem nova revisão e instalação manual por `root`. O deploy ainda executa Dockerfiles e imagens da release autorizada; por isso o privilégio de publicar depende também da revisão do código, do CI e da proteção de branches.

Gerar uma chave exclusiva por ambiente fora do checkout, com arquivo privado `0600`. Conservar a chave pública na configuração administrativa e cadastrar a privada somente no secret do Environment correspondente. Confirmar a chave de host por console/canal confiável e salvar a linha `known_hosts` exata. O valor público `SHA256:FINGERPRINT` representa somente o fingerprint de exemplo; não serve como entrada `known_hosts`. Não usar `ssh-keyscan` como mecanismo de confiança durante o deploy.

## Configurar o GitHub e ativar

1. Criar os Environments `homologacao` e `producao`. Em cada um, configurar secrets `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY` e `VPS_KNOWN_HOSTS`; configurar a variable `VPS_PORT` se a porta SSH não for 22. Portas API/UI/n8n permanecem na configuração privada da VPS.
2. Restringir branches de implantação: `release` para homologação e `main` para produção. Aplicar proteção de PR, checks e revisão por outro integrante conforme [ci.md](ci.md), com revisão de produção quando a política da equipe exigir.
3. Instalar e verificar o gateway com a conta/chave própria de homologação; adotar a stack manual já saudável e validar publicação, persistência e recuperação reais. Manter `DEPLOY_HOMOLOGACAO_ENABLED` desativada até esse aceite.
4. Somente depois do aceite, definir a variable de repositório `DEPLOY_HOMOLOGACAO_ENABLED=true`. Produção tem preparação e aceite próprios antes de `DEPLOY_PRODUCAO_ENABLED=true`. Variável ausente ou diferente de `true` mantém o respectivo job ignorado.

Essas configurações e a ativação são ações administrativas pendentes até sua execução e conferência. Ter o YAML no Git não comprova Environments, secrets, proteção ou CD ativos. Não são necessários token GitHub na VPS, novos serviços pagos ou contas de e-mail.

### Aceite do deploy automático na homologação

1. Antes da publicação, registre o SHA do `/health` e crie ou selecione um protocolo fictício com anexo para conferir a persistência. Registre também a versão estável para o rollback administrativo.
2. Depois de configurar e aceitar o gateway, habilite a variável de homologação. Use o próximo merge revisado para `release` como gatilho. No Actions, confira a execução do CI para o evento `push` desse SHA e o resultado do job **Publicar na VPS**.
3. Confira que o resumo do job registra `homologacao` e o SHA completo, que o `/health` responde com o mesmo SHA e que o protocolo fictício e o anexo ainda podem ser abertos. Se houver falha, siga o procedimento de recuperação desta página e registre o SHA efetivamente servido.
4. Na #14, registre o link da execução do Actions, os SHAs inicial e final, horário de Cuiabá e o resultado do ensaio de persistência. Use evidências sem credenciais, identificadores pessoais ou logs privados do gateway.

## Transporte e publicação

O workflow reutilizável valida evento push, combinação branch/ambiente e SHA completo idêntico ao commit aprovado pelo CI. Confere o head atual da branch para ignorar publicações superadas. `concurrency` por ambiente com `cancel-in-progress: false` preserva a execução ativa; os locks no gateway e no engine também impedem sobreposição no host.

O runner gera `git archive` e SHA-256, envia o TAR pelo **stdin da mesma conexão SSH** ao gateway forçado e exige `StrictHostKeyChecking=yes`, `IdentitiesOnly=yes` e `BatchMode=yes`. Chave e `known_hosts` temporários usam permissões restritas e são removidos ao terminar. Não há envio de um programa Python para execução remota nem um caminho remoto escolhido livremente pelo cliente.

O receptor verifica o hash, limites, tipos e caminhos dos membros TAR antes de disponibilizar a release. Rejeita links, travessias, caminhos absolutos e arquivos especiais. Registra integridade e não substitui silenciosamente uma release existente do mesmo commit. O gateway serializa o recebimento e chama o engine confiável, preservando o retorno de falha ao runner.

O upload tem limite total de 120 segundos e até 30 segundos sem dados. O engine dispõe de 1.200 segundos para a operação normal e reserva separada de 600 segundos para recuperação; os subprocessos respeitam o prazo restante. O receptor mantém watchdog externo de 2.400 segundos. Esses limites permitem a recuperação antes do encerramento externo e não garantem sucesso em indisponibilidade do host ou perda da conexão.

Antes da troca, o engine valida configuração e estado anterior, constrói as imagens API/UI com tags `eduorienta-AMBIENTE-api:SHA` e `eduorienta-AMBIENTE-ui:SHA`, obtém a imagem n8n fixada e verifica o schema com a imagem alvo e a atual, quando registrada, sem migrar. Também valida a configuração Compose efetiva contra os serviços, montagens, rede e privilégios permitidos. O overlay confiável resolve `API_IMAGE`/`UI_IMAGE` para os IDs OCI originais; as tags de build não substituem a identidade registrada. Um manifesto existente só pode ser reutilizado com os mesmos arquivos e IDs locais; divergência impede a implantação.

A validação considera as diferenças de saída das CLIs Compose 2 e 5. Primeiro confere a fonte sem resolução de `env_file`, exigindo o caminho privado n8n e as constantes permitidas. Se o JSON efetivo já expandiu o arquivo, usa a própria CLI para interpretar dotenv a partir de um modelo confiável temporário `0600` dentro de `secrets/`. O modelo contém somente caminho e constantes; os valores resolvidos permanecem em memória e o temporário é removido. Assim, aspas e `$` seguem a semântica da CLI sem aceitar outra fonte ou variáveis extras na release.

O projeto Compose estável sobe os três serviços sem `down -v`. O smoke confere `/health` da API com commit/ambiente, `/_stcore/health` da UI, readiness n8n, comunicação interna e bindings em loopback. Sempre inspeciona também as montagens reais: API data/logs/private/index e n8n precisam ser bind mounts graváveis dos diretórios exatos `shared/{data,logs,private,chroma,n8n}` desse ambiente, sem trocar fontes ou aceitar volumes nomeados. Isso é obrigatório também na adoção e no retorno, sem depender da flag de marcadores. O estado muda somente depois dessa verificação.

`stack-state.json` usa `schema_version: 2`, com `current` e `previous`, caminhos de releases, portas e IDs das três imagens. Cada `stack-manifest.json` registra commit/ambiente, API/UI, imagem n8n, IDs, hashes dos arquivos da release, incluindo Compose, e hashes dos exports presentes em `workflows/n8n/`. Isso identifica os artefatos disponíveis; **não importa exports, não ativa workflows e não valida credenciais n8n**. Zero exports significa zero workflows de negócio publicados.

## Adotar a stack manual e retornar versão

O gateway recusa a primeira publicação remota sem estado de retorno. Antes do primeiro CD, o operador registra a stack manual já em execução, usando o engine administrativo instalado e uma release correspondente ao código das imagens. A adoção obtém os IDs dos containers em execução e verifica imagens locais, Compose, schema, healths, rede e portas antes de gravar estado/manifesto; não exige novas tags para as imagens legadas, não constrói, troca containers ou migra dados. Não inventar um estado a partir do antigo `state.json` API-only.

Forma da CLI administrativa (executar a cópia confiável instalada, representada pelo caminho de exemplo):

```bash
/usr/bin/python3 -E -s /usr/local/lib/eduorienta/scripts/deploy_stack.py \
  --root /srv/eduorienta-homologacao --environment homologacao \
  --release /srv/eduorienta-homologacao/releases/SHA_COMPLETO --commit SHA_COMPLETO --adopt

/usr/bin/python3 -E -s /usr/local/lib/eduorienta/scripts/deploy_stack.py \
  --root /srv/eduorienta-homologacao --environment homologacao --rollback
```

`SHA_COMPLETO` representa 40 caracteres hexadecimais. O rollback exige a release e as imagens locais registradas, com IDs intactos, configuração compatível e schema atual compatível com a versão de retorno. Não reconstrói a imagem anterior nem baixa uma substituta. Preservar ao menos uma versão válida de retorno antes de qualquer limpeza manual de imagens/releases.

Se o build ou preflight falha, a stack confirmada permanece. Se a troca ou health falha, o engine tenta restaurar e verificar os três serviços anteriores. O comando termina com falha mesmo após recuperação bem-sucedida; não registra a release defeituosa como atual. Falha na recuperação exige intervenção administrativa e permanece explícita. Sem estado anterior confirmado, não há garantia de uma versão para recuperar.

## Evidência e limites

O [smoke real Linux](../scripts/check_stack_deploy_runtime.py) adota A já saudável, promove B, retorna de B para A e publica uma fixture C que compila/inicia, mas anuncia commit inválido no health. Observa a API C ativa, exige exit de falha e confirma recuperação de A, três healths e preservação de quatro marcadores e um registro SQLite fictício. É executado somente no runner com marcador explícito de fixture; não executar esse exercício na VPS. Builds usam o cache Docker normal, sem simular Docker ou adulterar manifests.

Antes da stack, o CI chama [check_compose_policy_runtime.py](../scripts/check_compose_policy_runtime.py) com a CLI Compose real, diretório temporário e segredo somente sintético com aspas e `$`. O ensaio não consulta o daemon e exige que o modelo permitido seja aceito e sete mutações adversariais sejam recusadas; não inicia containers nem acessa dados operacionais. Conferir o resultado do job antes de declarar esse ensaio aprovado.

O CI mantém ainda a validação de reinício/recriação dos três serviços e o ensaio TLS/WebSocket com certificado de fixture. Quando aprovados no CI, esses ensaios comprovam o cenário local descrito, sem representar deploy SSH real, novo aceite público da VPS, restauração de backup, RAG/OCR integrado ou workflows de atendimento. O HTTPS operacional de homologação já foi validado separadamente; o novo gateway/CD precisa de sua própria evidência privada, e produção permanece sem aceite declarado.

Base: Python/Git/configuração externa de Python 17 e DataOps; Docker/Compose/persistência e n8n dos materiais indicados em [api03.md](api03.md). GitHub Actions e VPS são escolhas explícitas da equipe. Nginx e Certbot são a exceção de infraestrutura previamente autorizada para HTTPS, sem atribuí-los às aulas.
