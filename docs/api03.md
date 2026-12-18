# API03 — preparação e operação da VPS

Refs #6. Este documento prepara a publicação da aplicação mínima em uma VPS Ubuntu 24.04; Hostinger é a proposta de provedor. Os comandos são um roteiro genérico de operação; sua presença no Git não comprova execução nem aceite na VPS. Substituir `IP_DA_VPS`, `HOST_DA_VPS` e os domínios `.example` somente na configuração privada de operação.

Antes de operar, conferir acesso SSH, fingerprint e inventário pelo console do provedor. O fingerprint deste exemplo é `SHA256:FINGERPRINT_CONFERIDO_NO_PAINEL`, sem valor operacional. Registrar resultados reais somente em evidência local privada fora do Git. Não publicar IP, hostname, domínio contratado, fingerprint real ou inventário contratado em issues, PRs, comentários ou artefatos públicos. Este runbook não registra aceite executado de uma VPS.

Os domínios de exemplo são `eduorienta.example` e `homolog.eduorienta.example`. Após a proposta explícita de Nginx e Certbot, o usuário autorizou esses dois componentes como exceção de infraestrutura para resolver HTTPS. As demais ferramentas continuam seguindo os materiais do curso. Essa autorização permite preparar e operar a terminação TLS; não comprova DNS correto, certificado emitido ou HTTPS disponível. Os valores reais e as evidências de operação permanecem privados.

## Ambientes e persistência

Homologação e produção usam projetos Compose, portas e diretórios separados. Um ambiente nunca monta o banco, os anexos ou os dados do n8n do outro.

| Configuração | Homologação | Produção |
| --- | --- | --- |
| Domínio de exemplo | `homolog.eduorienta.example` | `eduorienta.example` |
| `APP_ENV` | `homologacao` | `producao` |
| Projeto Compose | `eduorienta-homologacao` | `eduorienta-producao` |
| Raiz operacional | `/srv/eduorienta-homologacao` | `/srv/eduorienta-producao` |
| API no host | `127.0.0.1:8001` | `127.0.0.1:8000` |
| Streamlit no host | `127.0.0.1:18501` | `127.0.0.1:8501` |
| n8n no host | `127.0.0.1:15678` | `127.0.0.1:5678` |
| Configuração Compose | `/srv/eduorienta-homologacao/secrets/compose.env` | `/srv/eduorienta-producao/secrets/compose.env` |
| `N8N_ENV_FILE` | `/srv/eduorienta-homologacao/secrets/n8n.env` | `/srv/eduorienta-producao/secrets/n8n.env` |

Nesta etapa, a publicação HTTPS é somente da homologação. Se os registros DNS de `eduorienta.example` e `www.eduorienta.example` estiverem preparados e validados, esses nomes serão aliases de redirecionamento para `https://homolog.eduorienta.example`. Isso não publica a aplicação de produção, não promove `release` para `main` e não habilita o CD. A coluna de produção registra a separação planejada para uma implantação futura.

Cada raiz contém `releases/<SHA completo>/` para o código, `shared/` para a persistência e `secrets/` fora do checkout. O diretório `secrets` pertence a `root`, modo `0700`; seus arquivos de ambiente usam modo `0600`. Não transferir esses arquivos para capturas, commits ou artefatos públicos. Os comandos administrativos deste roteiro são executados como `root`; uma futura conta de implantação exige permissões planejadas, sem tornar os segredos legíveis por todos.

| Diretório em `shared/` | Montagem no contêiner | Dono numérico | Uso |
| --- | --- | --- | --- |
| `data` | API: `/app/data` | `10001:10001` | SQLite operacional e cópias anteriores a migrações |
| `logs` | API: `/app/logs` | `10001:10001` | Diretório persistente de logs; aplicar a minimização da API08 |
| `private` | API: `/app/private` | `10001:10001` | Originais privados; `EDUORIENTA_PRIVATE_PATH=/app/private` |
| `chroma` | API: `/app/index` | `10001:10001` | EDUORIENTA_INDEX_PATH=/app/index. O índice embarcado pertence à IA04 #15 |
| `n8n` | n8n: `/home/node/.n8n` | `1000:1000` | Banco, configuração e estado da instância n8n |

O Streamlit não monta banco ou anexos da API. Sua imagem usa raiz somente leitura e acessa `http://api:8000` pela rede bridge do projeto Compose. A API também executa com raiz somente leitura e grava apenas nas montagens e no temporário previstos. As portas publicadas pelos contêineres ficam em loopback; não abrir as portas de API, Streamlit ou n8n diretamente na Internet. Somente o proxy do host recebe tráfego público em 80/443, conforme o procedimento HTTPS abaixo. O n8n continua acessível apenas pela rede interna e pelo túnel SSH administrativo. A separação por projetos e volumes não cria isolamento entre máquinas: os ambientes compartilham os recursos da VPS.

## Base do curso e versões

O overlay exige **Docker Compose 2.24.0 ou superior** pelo campo [env_file.required](https://docs.docker.com/compose/how-tos/environment-variables/set-environment-variables/#use-the-env_file-attribute). Conferir com `docker compose version --short` antes de subir a aplicação.

- Engenharia de Dados, Dia 9, `Conceitos e Técnicas de Visualização de Dados.docx`, §1.5.1–1.5.3: Docker, Compose, Ubuntu e volume de banco. Dia 22, `Metadados_Governanca.docx`, §5: serviços em contêineres e operação com `docker compose up`, `logs` e `ps`.
- Agentes 13, `Aula-13-Introducao-n8n.docx`, §2.1–2.2: n8n **2.42.5**, Docker/Compose para servidor, versão exata da imagem, volume `/home/node/.n8n`, `GENERIC_TIMEZONE` e `TZ` em `America/Cuiaba`. A §8 trata da exportação e preservação dos dados e da chave de cifragem.
- Agentes 13, `exemplos/cliente_n8n.py`, linhas 8–12 e 32–33: endereço e chave da API do n8n vêm do ambiente, sem credencial embutida.
- A versão de implantação escolhida nesta preparação é **n8n 3.6.4**, identificada como estável na conferência das fontes oficiais em 15/12/2026. Fixar `N8N_IMAGE=n8nio/n8n:3.6.4`, sem etiquetas móveis ou atualização automática. Essa versão é uma escolha de implantação; a referência técnica da aula continua sendo 2.42.5. Conferir compatibilidade dos futuros exports antes de importá-los. Fontes: [release 3.6.4](https://github.com/n8n-io/n8n/releases/tag/n8n%403.6.4) e [instalação Docker](https://docs.n8n.io/hosting/installation/docker/).

Não foi comprovado um proxy HTTPS específico nos materiais conferidos. VPS e publicação HTTPS são escolhas explícitas da equipe em [contexto-mvp.md, §8.2](contexto-mvp.md#82-escolhas-explícitas-da-equipe-não-exigidas-pelo-enunciado). Nginx e Certbot são a exceção de infraestrutura autorizada pelo usuário após a proposta desses componentes; não são atribuídos às aulas nem autorizam acrescentar outras ferramentas fora do escopo.

## Preparar acesso e diretórios

Conferir a chave de host apresentada pelo SSH com o fingerprint recebido pelo console e manter a chave conhecida nas conexões seguintes; uma mudança exige nova conferência por canal confiável. A chave privada permanece no equipamento do operador ou no secret específico do CI. Não aceitar uma chave de host desconhecida por coleta automática. Registrar a validação de SSH, DNS e instalação de Docker/Compose somente na evidência operacional local antes de tratar esses itens como atendidos.

Os exemplos Bash seguintes pressupõem sessão administrativa na VPS e código versionado em `releases/<SHA>`. Para preparar homologação:

```bash
sudo -i
install -d -o root -g root -m 0700 /srv/eduorienta-homologacao
install -d -o root -g root -m 0700 /srv/eduorienta-homologacao/releases
install -d -o root -g root -m 0700 /srv/eduorienta-homologacao/shared
install -d -o root -g root -m 0700 /srv/eduorienta-homologacao/secrets
install -d -o 10001 -g 10001 -m 0700 \
  /srv/eduorienta-homologacao/shared/data \
  /srv/eduorienta-homologacao/shared/logs \
  /srv/eduorienta-homologacao/shared/private \
  /srv/eduorienta-homologacao/shared/chroma
install -d -o 1000 -g 1000 -m 0700 /srv/eduorienta-homologacao/shared/n8n
```

Preparar os caminhos equivalentes de `/srv/eduorienta-producao` somente quando esse ambiente for implantado. Não executar alteração recursiva de dono ou remoção contra dados existentes sem conferir caminho e estado do ambiente.

Preparar `secrets/compose.env` a partir de [vps.env.example](../deploy/vps.env.example). `APP_COMMIT` deve ser o SHA completo do código revisado e presente na pasta de release. Estes valores são configuração de homologação, sem credenciais:

```dotenv
APP_ENV=homologacao
APP_COMMIT=SUBSTITUIR_PELO_SHA_GIT_COMPLETO
API_PORT=8001
UI_PORT=18501
N8N_PORT=15678
SHARED_DIR=/srv/eduorienta-homologacao/shared
N8N_IMAGE=n8nio/n8n:3.6.4
N8N_ENV_FILE=/srv/eduorienta-homologacao/secrets/n8n.env
```

Em produção, usar os valores da tabela de ambientes e outro `N8N_ENV_FILE`. Criar a chave de cifragem do n8n uma única vez, diretamente no arquivo privado. O exemplo recusa sobrescrita e não imprime a chave:

```bash
python3 - <<'PY'
import os
from pathlib import Path
import secrets

caminho = Path('/srv/eduorienta-homologacao/secrets/n8n.env')
descritor = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(descritor, 'w', encoding='utf-8') as arquivo:
    arquivo.write('N8N_ENCRYPTION_KEY=' + secrets.token_hex(32) + '\n')
PY
chmod 0600 /srv/eduorienta-homologacao/secrets/compose.env
```

Se o arquivo já existir, preservar sua chave. Recriá-la pode impedir a leitura das credenciais persistidas. O backup protegido precisa conservar dados do n8n e esse arquivo de ambiente, sem publicá-los no Git. O Compose carrega o arquivo por `N8N_ENV_FILE`. Não imprimir a configuração resolvida, que pode conter segredos; para validar, usar `config --quiet`.

## Subir a aplicação mínima manualmente

O arquivo base é [compose.yml](../deploy/compose.yml). O complemento [compose.vps.yml](../deploy/compose.vps.yml) acrescenta serviços e volumes da VPS. Usar os dois arquivos, o mesmo nome de projeto e a mesma configuração em todas as operações do ambiente:

```bash
cd /srv/eduorienta-homologacao/releases/SUBSTITUIR_PELO_SHA_GIT_COMPLETO
VPS_ENV_FILE=/srv/eduorienta-homologacao/secrets/compose.env
PROJETO=eduorienta-homologacao
dc() {
  docker compose --env-file "$VPS_ENV_FILE" --project-name "$PROJETO" \
    -f deploy/compose.yml -f deploy/compose.vps.yml "$@"
}
dc config --quiet
dc build api ui
dc pull n8n
```

Executar a migração explicitamente antes de atender requisições operacionais. A imagem da API inclui os scripts administrativos; não montar scripts do host nem instalar Python adicional no contêiner:

```bash
dc run --rm --no-deps api python scripts/manage_database.py status
dc run --rm --no-deps api python scripts/manage_database.py migrate
dc run --rm --no-deps api python scripts/manage_database.py status
dc up -d api ui n8n
dc ps
```

O servidor não migra nem cria contas automaticamente na inicialização. `migrate` preserva uma cópia antes de atualizar um esquema existente; uma mudança incompatível exige backup e plano de restauração próprios. O retorno de código não desfaz uma migração.

Provisionar somente contas autorizadas, explicitamente e em terminal interativo. O exemplo usa identidade fictícia de homologação. A senha é solicitada por `getpass`, sem argumento, variável de ambiente ou valor padrão:

```bash
dc run --rm --no-deps api python scripts/provisionar_usuario.py \
  criar --id QA-REVISOR-HML --nome 'Revisor ficticio de homologacao' --perfil revisor_individual
```

Para cidadão e gestor, usar os perfis correspondentes. O vínculo entre titular e solicitante também requer provisionamento verificado. Criar conta na API não cria um proprietário do n8n: realizar o primeiro acesso administrativo do n8n por acesso restrito, sem conta ou senha padrão.

O Streamlit sobe com perfis de demonstração desativados. Sua presença e a chamada de saúde não comprovam login e jornadas operacionais: a integração real da interface continua nas tarefas de Dev 1. O n8n, nesta entrega, é infraestrutura; workflows, ferramentas e credenciais das integrações pertencem a Dev 2 (#17/#18/#24/#27). Não publicar workflows de demonstração como se fossem o atendimento integrado.

## Conferir saúde e comunicação interna

Na VPS, os exemplos de homologação consultam somente endpoints de saúde:

```bash
curl --fail --silent --show-error http://127.0.0.1:8001/health
curl --fail --silent --show-error http://127.0.0.1:18501/_stcore/health
curl --fail --silent --show-error http://127.0.0.1:15678/healthz
dc exec -T ui python -c \
  'import urllib.request; print(urllib.request.urlopen("http://api:8000/health", timeout=5).status)'
dc exec -T n8n node -e \
  'fetch("http://api:8000/health").then(r => { if (!r.ok) process.exit(1); console.log(r.status); }).catch(() => process.exit(1))'
```

Conferir na resposta da API o ambiente `homologacao` e o SHA esperado. Repetir em produção com as portas 8000/8501/5678 e ambiente `producao`. Esses testes demonstram transporte interno; não comprovam execução de ferramenta pelo agente.

O acesso inicial à interface e à administração do n8n usa somente túnel SSH para os serviços em loopback. No equipamento do operador, após confirmar o fingerprint, o comando abaixo encaminha as mesmas portas de homologação para `localhost`:

```powershell
ssh -o KexAlgorithms=curve25519-sha256 -o StrictHostKeyChecking=yes -o "UserKnownHostsFile=CAMINHO_KNOWN_HOSTS_CONFERIDO" -i "CAMINHO_CHAVE_PRIVADA" -N -L 127.0.0.1:18501:127.0.0.1:18501 -L 127.0.0.1:15678:127.0.0.1:15678 root@IP_DA_VPS
```

A opção `KexAlgorithms=curve25519-sha256` limita a negociação no **cliente OpenSSH 9.5 do Windows**, como ajuste de compatibilidade para falha de negociação/coleta de chave com `sntrup`. Se esse ajuste for necessário, usar o cliente SSH normal e a chave de host previamente conferida; não alterar os algoritmos aceitos pelo servidor. O comando mantém a sessão ocupada enquanto o túnel estiver em uso.

Quando os serviços estiverem instalados e saudáveis, acessar `http://localhost:18501` e `http://localhost:15678` no equipamento do operador. A existência do comando não comprova que esses serviços já estejam disponíveis. O túnel não equivale a publicação HTTPS ou aceite externo pelos domínios; permanece sendo o acesso administrativo do n8n mesmo após a publicação da UI. Não habilitar perfis demo ou desativar proteções de autenticação para contornar a ausência de integração.

## Preparar HTTPS de homologação

Este procedimento usa a exceção autorizada de Nginx e Certbot. Executá-lo no host, depois da conferência dos serviços locais. Os comandos usam somente nomes `.example`; substituir esses nomes e os destinos de DNS exclusivamente na configuração privada. Certificados, chaves, configurações resolvidas e saídas com nomes reais não entram em commits, PRs, comentários ou artefatos públicos.

1. Validar os registros **A e AAAA** do nome canônico, por resolução externa, contra os endereços realmente atendidos pela VPS. Um AAAA antigo ou apontando para outro servidor também precisa ser corrigido antes do ACME. Incluir os aliases raiz e `www` somente depois de validar o DNS de cada um; caso contrário, omitir os respectivos `--redirect-domain` e `-d`. Não emitir certificado para nomes ainda não preparados.
2. Manter os serviços em loopback. `scripts/render_https.py` recebe nomes e portas validados e produz a configuração em stdout; não instala arquivos, não emite certificados e não opera serviços. Os upstreams da aplicação são apenas `127.0.0.1` nas portas da UI e da API; não encaminhar a IP público, Docker socket, volumes privados ou administração do n8n.
3. Preparar `/var/lib/eduorienta-acme/.well-known/acme-challenge` legível pelo Nginx. Renderizar o modo `http`, instalar a configuração no contexto `http` do Nginx e executar `nginx -t` antes de ativar ou recarregar. Nesse bootstrap, a porta 80 serve somente `/.well-known/acme-challenge/`; as demais rotas retornam **503**, sem disponibilizar a aplicação em HTTP.

Exemplo de renderização do bootstrap, com aliases já validados. A gravação é em arquivo privado de preparação; a instalação e a conferência do arquivo ativo são operações explícitas do operador:

```bash
python3 scripts/render_https.py --mode http \
  --domain homolog.eduorienta.example --ui-port 18501 --api-port 8001 \
  --redirect-domain eduorienta.example --redirect-domain www.eduorienta.example \
  > /root/eduorienta-http.conf
```

Após ativar essa configuração e confirmar o challenge por outra rede, solicitar o certificado Let's Encrypt pelo autenticador webroot. Usar o mesmo conjunto de nomes que foi validado no DNS:

```bash
certbot certonly --webroot --webroot-path /var/lib/eduorienta-acme \
  --cert-name homolog.eduorienta.example \
  -d homolog.eduorienta.example -d eduorienta.example -d www.eduorienta.example
```

Somente depois da emissão bem-sucedida, renderizar o modo TLS. O nome do certificado identifica `/etc/letsencrypt/live/NOME/fullchain.pem` e `privkey.pem`; esses arquivos ficam no host, sem montagem nos contêineres da aplicação:

```bash
python3 scripts/render_https.py --mode https \
  --domain homolog.eduorienta.example --certificate-name homolog.eduorienta.example \
  --ui-port 18501 --api-port 8001 \
  --redirect-domain eduorienta.example --redirect-domain www.eduorienta.example \
  > /root/eduorienta-https.conf
```

Instalar a configuração TLS, executar `nginx -t` e só então recarregar o Nginx. A porta 80 preserva o challenge e redireciona as outras requisições ao HTTPS canônico. A porta 443 termina TLS e encaminha a UI, incluindo o upgrade de WebSocket do Streamlit. A rota **exata** `/health` encaminha somente ao `/health` da API para expor seus metadados de saúde; não publicar o restante da API nem criar rota pública para o n8n. Os aliases validados redirecionam ao nome de homologação, sem encaminhar tráfego para o projeto de produção.

Antes de registrar aceite, conferir por outra rede a cadeia e o nome do certificado, a UI e seu WebSocket, os redirecionamentos HTTP/aliases e `https://homolog.eduorienta.example/health`, sem ignorar a verificação TLS. No JSON de saúde, conferir `status=ok`, `ambiente=homologacao` e o SHA completo esperado. Essa rota não substitui a verificação de banco, persistência ou jornada autenticada. Guardar os resultados reais em evidência local privada; publicar somente um resultado sanitizado, sem os identificadores de infraestrutura.

## Renovação do certificado

Manter o webroot ACME acessível na porta 80 após habilitar TLS. Preparar um deploy hook executável em `/etc/letsencrypt/renewal-hooks/deploy/eduorienta-nginx`, pertencente a `root`, para validar a configuração antes de recarregar:

```sh
#!/bin/sh
set -eu
nginx -t
systemctl reload nginx
```

Confirmar a unidade de renovação fornecida pela instalação do Certbot e habilitar seu timer, sem criar outro agendamento concorrente. Na instalação com `certbot.timer`, a verificação é:

```bash
systemctl enable --now certbot.timer
systemctl list-timers certbot.timer
certbot renew --cert-name homolog.eduorienta.example --dry-run --run-deploy-hooks
```

O ensaio usa o serviço de staging e não instala um certificado de teste. `--run-deploy-hooks` inclui o hook no ensaio bem-sucedido, usando o certificado ativo; sem essa opção, um dry run não comprova o hook. Conferir também seu resultado e o reload, pois êxito na renovação não prova que o servidor adotou o certificado. Na operação manual de homologação de 15/12/2026, a simulação com hook foi bem-sucedida e o timer ficou ativo; a evidência detalhada permanece privada. Referência técnica da exceção: [guia oficial do Certbot — renovação e hooks](https://eff-certbot.readthedocs.io/en/stable/using.html#renewing-certificates).

## Reinício, recriação e evidências

Usar apenas dados fictícios. Registrar SHA da release, ambiente, instante e resultados esperados antes da operação. O ensaio deve conservar um registro SQLite, um arquivo fictício privado e o estado administrativo do n8n após reinício e recriação. Comparar IDs e hashes, sem capturar senhas, cookies ou tokens:

```bash
verificar() {
  python3 -B scripts/check_vps_runtime.py --project-name "$PROJETO" \
    --env-file "$VPS_ENV_FILE" -f deploy/compose.yml -f deploy/compose.vps.yml "$@"
}
verificar
# Somente em ambiente de ensaio autorizado, com janela de interrupção
verificar --exercise-persistence
```

Repetir todos os overlays do comando de subida na mesma ordem, inclusive os privados. A CLI do Compose resolve o arquivo e o verificador recusa variáveis exportadas que mudem o resultado. Sem a opção de persistência, a conferência é somente leitura. Antes do ensaio e novamente antes da recriação, uma divergência de imagens, ambiente, volumes ou portas interrompe a operação. Conferir o projeto, SHA, arquivo de ambiente e overlays em caso de falha. Evitar imprimir o modelo resolvido ou o ambiente dos contêineres.

Repetir as consultas de saúde e comparar os dados preparados antes do ensaio. Para `shared/chroma`, a preservação do diretório é somente um teste de volume; reconstrução, busca e persistência de índice funcional dependem da IA04 #15. Dados e chave do n8n precisam continuar legíveis após a recriação. Não usar `down -v`, apagar `shared/` ou trocar a chave para executar o ensaio.

## Persistência do índice da IA04

O overlay fixa o índice em /app/index, separado do SQLite e dos anexos. Quando a IA04 estiver na árvore de integração, o CI executará a consulta da fixture dentro da imagem da API antes do reinício e depois de cada etapa. A fixture usa Chroma real com embeddings simulados, duas fontes sintéticas e uma revogação. Somente o runner descartável usa essa opção. A prova não requer chave do provedor e não autoriza conteúdo institucional.

Na VPS, a validação isolada em 16/12/2026 com a candidata dddfca4 da IA04 recuperou somente F90 nas três consultas. A revogação de F91 persistiu após reinício e recriação do contêiner. O ensaio usou um volume temporário exclusivo, sem portas publicadas nem acesso de rede. Falta repetir a verificação com a versão integrada e revisada de homologação.

## Matriz de aceite da #6

| Critério | Preparação incluída | Resultado manual de homologação em 15/12/2026 |
| --- | --- | --- |
| Aplicação por HTTPS e de outra rede; `/health`; comunicação interna | Projetos Compose; bootstrap ACME e TLS Nginx/Certbot; saúde pública exata e WebSocket da UI | DNS conferido, certificado público emitido, cadeia e nomes validados de outra rede, UI 200, WebSocket 101 e redirecionamentos 308. Saúde retornou ambiente e SHA esperados; comunicação interna já conferida. Navegador exibiu a tela de entrada e API disponível |
| Persistência separada do código | Montagens distintas para SQLite, originais, logs, reserva Chroma e dados n8n; donos numéricos definidos | Banco, anexos, logs e n8n separados do código, com ensaio de preservação. Diretório Chroma reservado e persistente; índice funcional depende da #15. Critério ainda parcial |
| Segredos fora do Git e recursos internos privados | Ambientes externos restritos; segredo n8n individual; binds de loopback; certificados no host; sem contas padrão nem rota pública n8n | Permissões e bindings conferidos. Sondagem externa não conectou às portas da aplicação; somente SSH e ingresso HTTP/HTTPS foram liberados. Identificadores, chaves e configurações resolvidas permanecem privados |
| Reinício/recriação preservam dado de teste; operação documentada | Smoke e comparação de IDs/hashes; migração explícita | Três serviços saudáveis após reinício e recriação; marcadores próprios preservados e limpos por UUID. Esquema operacional atual antes e depois do ensaio. Evidências reais fora do Git |

O código da aplicação usado neste aceite manual é `8bb9beff482f469f6afaf45edf4daff53fe453da`; a configuração HTTPS do host é uma operação separada, sem substituir contêineres. As evidências privadas incluem o certificado servido e os resultados de acesso externo. A #6 continua aberta pela integração efetiva do índice; o PR também depende de revisão e integração na `release`. Não houve promoção para `main`. Login integrado, workflows e jornadas completas continuam nas tasks próprias.

## Relação com a entrega contínua

A API04 #14 e os scripts atuais de publicação continuam **API-only**: usam o Compose base e administram somente `api`. Não habilitar `DEPLOY_HOMOLOGACAO_ENABLED` ou `DEPLOY_PRODUCAO_ENABLED` para operar esta composição completa sem adaptar e verificar configuração, volumes adicionais, interface e n8n. Até essa adaptação, este procedimento é manual e usa os dois arquivos Compose. As verificações de rollback, backup e aceite externo continuam necessárias; consultar [deploy.md](deploy.md) e [ci.md](ci.md).
