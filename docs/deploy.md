# Entrega contínua preparada — API04 (#14)

O CI valida cada PR e push em `release`/`main`. Somente depois dos checks **Testes e validacoes** e **Container e persistencia** passarem, um push em `release` pode publicar em **homologacao**; um push em `main` pode publicar em **producao**. O deploy vem desativado. A preparação e o aceite da VPS são operações distintas, documentadas sem identificadores reais em [api03.md](api03.md).

O deploy automatizado atual opera somente o serviço API, que já inclui persistência, autenticação, revisão e indicadores. A composição manual API/Streamlit/n8n e seus volumes está descrita em [api03.md](api03.md), com o overlay `deploy/compose.vps.yml`. O CD ainda precisa ser ampliado na #14 para publicar e recuperar os três serviços. Após proposta explícita, o usuário autorizou Nginx e Certbot como exceção de infraestrutura para HTTPS; esses componentes não são atribuídos às aulas. A simulação no runner não equivale ao aceite de HTTPS externo, RAG ou produção. As issues #6 e #14 continuam abertas até as verificações reais.

Nesta etapa, somente a homologação recebe a preparação HTTPS. Os nomes de exemplo `eduorienta.example` e `www.eduorienta.example`, se seus registros DNS forem validados, redirecionam a `https://homolog.eduorienta.example`. Esse redirecionamento não promove código para `main`, não publica o ambiente de produção e não habilita as variáveis de CD.

## Ativação após preparar a VPS

1. Na #6, preparar VPS Linux com Python 3.12+, Docker e Compose plugin, usuário de implantação e acesso SSH por chave. Validar DNS A/AAAA e aplicar o procedimento autorizado Nginx/Certbot de [api03.md](api03.md#preparar-https-de-homologação): bootstrap HTTP apenas para ACME, emissão webroot e depois TLS com redirecionamento. Os upstreams continuam em loopback; apenas a UI e a rota exata `/health` são publicadas. O n8n permanece privado. Não abrir as portas dos serviços diretamente na Internet.
2. Criar `/srv/eduorienta-homologacao` e `/srv/eduorienta-producao`, pertencentes ao usuário de implantação, com permissão 700. Criar `shared/data` e `shared/logs` dentro de cada raiz; esses dois diretórios devem pertencer a UID/GID **10001:10001**, usados pelo contêiner. Não compartilhar diretórios operacionais entre os ambientes. O script não altera a propriedade de dados existentes.
3. Criar GitHub Environments com nomes exatos `homologacao` e `producao`. Em cada um, cadastrar secrets **VPS_HOST**, **VPS_USER**, **VPS_SSH_KEY** e **VPS_KNOWN_HOSTS**. A chave privada fica exclusivamente no secret. Confirmar a chave pública do servidor por canal confiável e gravar a linha no formato `known_hosts`; para porta SSH diferente de 22, usar `[host]:porta`. O fluxo exige verificação estrita e não aceita chave descoberta automaticamente durante o deploy.
4. Em cada Environment configurar variables **VPS_PORT** (22 por padrão) e **API_PORT** (por exemplo, 8001 para homologação e 8000 para produção). As portas devem ser distintas se os ambientes dividirem a VPS. O script aceita portas de aplicação entre 1024 e 65535. A configuração atual de host SSH aceita IPv4 ou nome DNS.
5. Configurar regras de implantação por branch: `release` para `homologacao`, `main` para `producao`, e revisores de produção conforme a política da equipe. Configurar também os checks e revisão das branches descritos em [ci.md](ci.md). Estas regras estão documentadas, sem alegação de já estarem ativas.
6. Manter `DEPLOY_HOMOLOGACAO_ENABLED` e `DEPLOY_PRODUCAO_ENABLED` desativadas durante a preparação manual da composição completa. Antes de habilitar a primeira, adaptar o CD API-only para essa composição e conferir conectividade, reinício, HTTPS, persistência e rollback reais. Produção exige também homologação e aceite próprios. Ausência dessas variáveis deixa o deploy ignorado, sem solicitar credenciais. Segredos e identificadores reais de infraestrutura nunca são enviados a PRs.

O usuário SSH precisa operar os projetos Docker e apenas os diretórios designados. Acesso ao daemon Docker permite controle amplo da máquina; usar conta exclusiva e uma chave dedicada, restringindo a origem e operações no servidor quando a infraestrutura for configurada. O token GitHub só tem leitura de conteúdo; ele não é enviado à VPS. A VPS não precisa de acesso ao repositório ou token GitHub.

## Como uma publicação funciona

O workflow reutilizável `deploy.yml` só aceita pushes e confere a combinação branch/ambiente e o SHA completo do mesmo commit validado pelo CI. Antes de transferir, compara com o head atual da branch e ignora execuções superadas. Há uma fila de deploy por ambiente no Actions, sem cancelamento de execução ativa, e locks separados no receptor e no script da VPS.

`git archive` gera um pacote do código versionado. SSH/SCP usam chave temporária no runner, permissões restritas e chave de servidor previamente confirmada. O receptor confere SHA-256 do pacote, paths e tipos dos membros TAR; rejeita links e travessias de diretório. Cada release fica em `releases/<commit>`, com marcador de integridade; uma nova transferência do mesmo commit não substitui conteúdo já recebido.

O script constrói a imagem `eduorienta-api:<commit>` antes da troca se ela ainda não existe. Uma imagem existente do mesmo commit é reutilizada, inclusive na promoção de homologação para produção na mesma VPS. Isso preserva o artefato e impede sobrescrever a imagem de retorno ao repetir uma publicação. O projeto Compose é estável por ambiente e substitui somente o serviço `api`. `/health` precisa confirmar `status=ok`, ambiente e commit esperados. Apenas após essa verificação, `state.json` registra `current` e `previous`. `manifest.json` guarda commit, imagem e SHA-256 de cada export n8n presente no pacote. Isso identifica os exports versionados; sua importação na instância n8n ainda será implementada com esses workflows.

Os diretórios `shared/data` e `shared/logs` são montados fora da release. Não há `down -v`, exclusão de volumes ou limpeza automática de releases/imagens. O contêiner executa como UID 10001, com raiz somente leitura, sem capabilities e porta publicada apenas em `127.0.0.1`. O banco operacional já está implementado; a migração é uma operação administrativa explícita. No overlay da #6, anexos usam `shared/private`, o índice tem reserva em `shared/chroma` e o n8n usa `shared/n8n`, com segredos externos ao Git e volumes separados por ambiente.

## Falha e retorno de versão

Se o build falhar, o contêiner anterior continua ativo. Se a troca ou o health check falhar, o script tenta subir a imagem/configuração anterior e validar seu `/health`; o workflow continua com falha, mesmo quando a recuperação funciona. Na primeira publicação sem versão anterior, para a API criada. Uma falha na própria recuperação exige intervenção e fica explícita no log. O estado anterior é preservado.

Rollback manual na VPS, usando a release corrente indicada em `state.json`:

```bash
python3 /srv/eduorienta-homologacao/releases/COMMIT_ATUAL/scripts/deploy_vps.py \
  --root /srv/eduorienta-homologacao --environment homologacao --port 8001 --rollback
```

Para produção, substituir raiz, ambiente e porta. O rollback exige a imagem local anterior e sua pasta de release, sem reconstruí-las a partir de dependências potencialmente alteradas. Retenção e limpeza só devem ocorrer depois de preservar uma versão válida de retorno. Rollback de código **não reverte migrações, dados, índice ou estado do n8n**; mudanças incompatíveis exigem plano de migração e backup próprios antes da implantação.

## Evidências e limites de validação

O Actions mostra o resultado do CI, construção/recriação local e, quando habilitada, publicação. O resumo de deploy registra ambiente e commit; a VPS mantém estado e manifesto. Não publicar arquivos de dados, `.env`, chaves, certificados privados, IP, domínio contratado, fingerprint ou logs com informações particulares como evidência. Usar apenas `.example` e placeholders nos exemplos públicos.

Os testes de scripts usam dublês para Docker, health check e transporte: exercitam build antes da troca, preservação de dados, retorno automático, falha da restauração, integridade do pacote e idempotência. O job de contêiner executa a construção e recriação reais no runner Linux. A validação Nginx/TLS no CI usa configuração genérica e certificado de fixture, sem emissão pública. O aceite na VPS ainda precisa demonstrar SSH, DNS, HTTPS de outra rede, metadados de `/health`, WebSocket da UI, renovação com hook, reinício, persistência e recuperação reais.

Base: Docker/Compose e persistência nos exemplos de Engenharia de Dados e Agentes 13, Python/Git/configuração externa de Python 17 e DataOps. GitHub Actions e VPS são escolhas explícitas da equipe. Detalhes da integração seguem as documentações de [reuso de workflows do GitHub](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows) e [interpolação no Compose](https://docs.docker.com/reference/compose-file/interpolation/).
