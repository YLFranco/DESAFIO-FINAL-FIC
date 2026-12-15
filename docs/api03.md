# API03 — preparação e operação da VPS

Refs #6. Este documento prepara a publicação da aplicação mínima em uma VPS Ubuntu 24.04; Hostinger é a proposta de provedor. Os comandos são um roteiro genérico de operação; sua presença no Git não comprova execução nem aceite na VPS. Substituir `IP_DA_VPS`, `HOST_DA_VPS` e os domínios `.example` somente na configuração privada de operação.

Antes de operar, conferir acesso SSH, fingerprint e inventário pelo console do provedor. O fingerprint deste exemplo é `SHA256:FINGERPRINT_CONFERIDO_NO_PAINEL`, sem valor operacional. Registrar resultados reais somente em evidência local privada fora do Git. Não publicar IP, hostname, domínio contratado, fingerprint real ou inventário contratado em issues, PRs, comentários ou artefatos públicos. Este runbook não registra aceite executado de uma VPS.

Os domínios de exemplo são `eduorienta.example` e `homolog.eduorienta.example`. Conferir a resolução DNS dos domínios reais e preservar o resultado na evidência local privada antes de considerar a aplicação acessível. A orientação vigente exige ferramentas comprovadas no curso e exclui Nginx/Certbot fora dessa base. HTTPS público permanece pendente. Não configurar proxy nem certificados por outra tecnologia para contornar essa restrição. O acesso inicial limita-se a loopback e túnel SSH; este registro não afirma domínio operacional ou certificado emitido.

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

Cada raiz contém `releases/<SHA completo>/` para o código, `shared/` para a persistência e `secrets/` fora do checkout. O diretório `secrets` pertence a `root`, modo `0700`; seus arquivos de ambiente usam modo `0600`. Não transferir esses arquivos para capturas, commits ou artefatos públicos. Os comandos administrativos deste roteiro são executados como `root`; uma futura conta de implantação exige permissões planejadas, sem tornar os segredos legíveis por todos.

| Diretório em `shared/` | Montagem no contêiner | Dono numérico | Uso |
| --- | --- | --- | --- |
| `data` | API: `/app/data` | `10001:10001` | SQLite operacional e cópias anteriores a migrações |
| `logs` | API: `/app/logs` | `10001:10001` | Diretório persistente de logs; aplicar a minimização da API08 |
| `private` | API: `/app/private` | `10001:10001` | Originais privados; `EDUORIENTA_PRIVATE_PATH=/app/private` |
| `chroma` | API: `/app/index` | `10001:10001` | Reserva para o índice; integração funcional pertence à IA04 #15 |
| `n8n` | n8n: `/home/node/.n8n` | `1000:1000` | Banco, configuração e estado da instância n8n |

O Streamlit não monta banco ou anexos da API. Sua imagem usa raiz somente leitura e acessa `http://api:8000` pela rede bridge do projeto Compose. A API também executa com raiz somente leitura e grava apenas nas montagens e no temporário previstos. As portas publicadas no host ficam em loopback. Não abrir as portas de API, Streamlit ou n8n diretamente na Internet. Não configurar encaminhamento público de 80/443 enquanto HTTPS permanecer pendente sob a restrição vigente. A separação por projetos e volumes não cria isolamento entre máquinas: os ambientes compartilham os recursos da VPS.

## Base do curso e versões

- Engenharia de Dados, Dia 9, `Conceitos e Técnicas de Visualização de Dados.docx`, §1.5.1–1.5.3: Docker, Compose, Ubuntu e volume de banco. Dia 22, `Metadados_Governanca.docx`, §5: serviços em contêineres e operação com `docker compose up`, `logs` e `ps`.
- Agentes 13, `Aula-13-Introducao-n8n.docx`, §2.1–2.2: n8n **2.42.5**, Docker/Compose para servidor, versão exata da imagem, volume `/home/node/.n8n`, `GENERIC_TIMEZONE` e `TZ` em `America/Cuiaba`. A §8 trata da exportação e preservação dos dados e da chave de cifragem.
- Agentes 13, `exemplos/cliente_n8n.py`, linhas 8–12 e 32–33: endereço e chave da API do n8n vêm do ambiente, sem credencial embutida.
- A versão de implantação escolhida nesta preparação é **n8n 3.6.4**, identificada como estável na conferência das fontes oficiais em 15/12/2026. Fixar `N8N_IMAGE=n8nio/n8n:3.6.4`, sem etiquetas móveis ou atualização automática. Essa versão é uma escolha de implantação; a referência técnica da aula continua sendo 2.42.5. Conferir compatibilidade dos futuros exports antes de importá-los. Fontes: [release 3.6.4](https://github.com/n8n-io/n8n/releases/tag/n8n%403.6.4) e [instalação Docker](https://docs.n8n.io/hosting/installation/docker/).

Não foi comprovado um proxy HTTPS específico nos materiais conferidos. VPS e publicação HTTPS são escolhas explícitas da equipe em [contexto-mvp.md, §8.2](contexto-mvp.md#82-escolhas-explícitas-da-equipe-não-exigidas-pelo-enunciado). A restrição vigente é usar estritamente as ferramentas do curso e manter HTTPS pendente. Não instalar Nginx/Certbot ou substituir esses componentes por outro proxy/certificador para contornar essa restrição. Não atribuir nginx, Caddy, Traefik ou Certbot às aulas.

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

Quando os serviços estiverem instalados e saudáveis, acessar `http://localhost:18501` e `http://localhost:15678` no equipamento do operador. A existência do comando não comprova que esses serviços já estejam disponíveis. O túnel não equivale a publicação HTTPS ou aceite externo pelos domínios. Não habilitar perfis demo ou desativar proteções de autenticação para contornar a ausência de integração.

## Reinício, recriação e evidências

Usar apenas dados fictícios. Registrar SHA da release, ambiente, instante e resultados esperados antes da operação. O ensaio deve conservar um registro SQLite, um arquivo fictício privado e o estado administrativo do n8n após reinício e recriação. Comparar IDs e hashes, sem capturar senhas, cookies ou tokens:

```bash
dc restart api ui n8n
dc ps
dc up -d --force-recreate --no-build api ui n8n
dc ps
```

Repetir as consultas de saúde e comparar os dados preparados antes do ensaio. Para `shared/chroma`, a preservação do diretório é somente um teste de volume; reconstrução, busca e persistência de índice funcional dependem da IA04 #15. Dados e chave do n8n precisam continuar legíveis após a recriação. Não usar `down -v`, apagar `shared/` ou trocar a chave para executar o ensaio.

## Matriz de aceite da #6

| Critério | Preparação incluída | Evidência real necessária |
| --- | --- | --- |
| Aplicação por HTTPS e de outra rede; `/health`; comunicação interna | Procedimento de conferência de SSH/fingerprint; dois projetos Compose preparados; portas em loopback e roteiro de saúde | Comprovar DNS, Docker/Compose e serviços em evidência local privada. HTTPS público segue pendente pela restrição vigente; executar testes da aplicação na VPS e acesso externo pelos domínios antes do aceite |
| Persistência separada do código | Montagens distintas para SQLite, originais, logs, reserva Chroma e dados n8n; donos numéricos definidos | Conferir montagens reais e conservar dados fictícios após reinício/recriação; distinguir volume reservado de índice funcional. Pendente |
| Segredos fora do Git e recursos internos privados | Ambientes externos com permissões restritas; segredo n8n individual; binds de loopback; sem contas padrão | Conferir permissões e portas reais na VPS, sem expor arquivos particulares ou administração. Não há proxy público configurado neste registro. Pendente |
| Reinício/recriação preservam dado de teste; operação documentada | Comandos e comparação de IDs/hashes definidos neste documento | Executar e registrar resultados sanitizados com commit e ambiente. Documentação preparada; ensaio real pendente |

Não marcar #6 como concluída apenas com build, validação do Compose ou teste de contêiner no CI. Atualizar a matriz com resultados observados quando as operações forem realmente executadas.

## Relação com a entrega contínua

A API04 #14 e os scripts atuais de publicação continuam **API-only**: usam o Compose base e administram somente `api`. Não habilitar `DEPLOY_HOMOLOGACAO_ENABLED` ou `DEPLOY_PRODUCAO_ENABLED` para operar esta composição completa sem adaptar e verificar configuração, volumes adicionais, interface e n8n. Até essa adaptação, este procedimento é manual e usa os dois arquivos Compose. As verificações de rollback, backup e aceite externo continuam necessárias; consultar [deploy.md](deploy.md) e [ci.md](ci.md).
