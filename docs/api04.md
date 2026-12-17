# API04 — entrega contínua e recuperação da stack

Refs #14 e #6. A API04 amplia o CD da API para a composição **API + Streamlit + n8n**, com publicação condicionada ao CI, persistência fora das releases, artefatos identificados e recuperação da versão anterior. O roteiro administrativo está em [deploy.md](deploy.md); as verificações estão em [ci.md](ci.md).

## Fluxo implementado

| Origem | Condição | Destino |
| --- | --- | --- |
| PR para `release`/`main` | Testes e verificações locais Linux | Sem deploy e sem secrets de implantação |
| Push em `release` | CI completo e `DEPLOY_HOMOLOGACAO_ENABLED=true` | Environment `homologacao` |
| Push em `main` | CI completo e `DEPLOY_PRODUCAO_ENABLED=true` | Environment `producao` |

O workflow valida branch, ambiente e commit completo, ignora um commit superado na branch e serializa publicações por ambiente sem cancelar a execução ativa. O host usa locks próprios. O pacote versionado viaja em stdin SSH com hash verificado, chave exclusiva por ambiente e chave de host previamente confirmada.

O acesso remoto passa por gateway instalado manualmente por `root`, associado a uma conta exclusiva sem grupo Docker ou `sudo` amplo. O forced command limita a chave ao ambiente e protocolo definidos; o pacote não pode substituir o gateway confiável nem executar seu próprio engine com privilégios. A configuração privada determina portas, versão n8n e arquivos secretos. Nenhum segredo, IP, domínio contratado ou fingerprint real compõe esta documentação ou o pacote Git.

## Stack e estado

O engine exige volumes existentes, valida a configuração Compose efetiva, constrói API/UI e obtém n8n com versão exata. Antes de qualquer troca faz preflight do schema com a imagem alvo e, quando há versão atual registrada, também com a imagem atual. Incompatibilidade em qualquer uma recusa a troca; migração continua uma operação administrativa própria, com backup e compatibilidade de retorno revisada. Troca a stack e só confirma o novo estado após os três healths, commit/ambiente API, rede interna, portas de loopback e inspeção das fontes reais dos bind mounts. Adoção e rollback também precisam usar os diretórios persistentes exatos do ambiente, graváveis e distintos; health e IDs de imagem corretos não bastam. Os volumes separados por ambiente preservam SQLite, logs, anexos privados, índice e estado n8n.

A política considera as representações distintas de `env_file` nas CLIs Compose 2 e 5. Confere primeiro a fonte sem resolução para exigir o arquivo n8n privado e as constantes permitidas. Quando a CLI expande esse arquivo no JSON, compara o ambiente resolvido com um modelo confiável privado, usando o parser dotenv da própria CLI. Não há parser caseiro nem impressão dos valores resolvidos.

`stack-state.json` e `stack-manifest.json` usam schema 2. Registram releases, ambiente, portas, IDs das três imagens e hashes dos arquivos da release, incluindo Compose e exports versionados. Um artefato existente com conteúdo ou ID divergente é recusado. O manifesto registra exports disponíveis; sua importação/ativação e a execução de workflows n8n de negócio não estão implementadas por esta entrega.

Uma stack manual saudável pode ser adotada explicitamente, sem migração ou recriação. O rollback usa imagens locais e releases registradas e valida os três serviços de retorno. Após uma falha de troca, a recuperação automática preserva o estado confirmado e o comando continua com exit de falha. Migrações SQLite e atualização de versão n8n exigem procedimento administrativo próprio com backup e compatibilidade revisada. Rollback de código não desfaz dados ou migrações.

## Adoção da interface e credenciais da API

Na adoção, o manifesto usa a revisão OCI da imagem da interface quando ela difere do commit da API. O estado também preserva essa diferença no campo opcional `ui_commit`. A conferência do estado em disco independe da disponibilidade do Docker. O gateway SSH exige adoção administrativa anterior. O operador confere as imagens, os volumes e a revisão de cada serviço antes de liberar o primeiro deploy.

O overlay confiável fixa o índice em `/app/index` e deixa o acervo fictício desativado. Os arquivos privados opcionais descritos em [deploy.md](deploy.md) entram na validação e na subida da API, inclusive no rollback. Antes de trocar a versão, a política compara os dois modelos completos, com e sem credenciais da API, e recusa qualquer outra mudança. A verificação dos contêineres recusa perda de chave ou presença na UI ou no n8n. Os testes usam apenas valores sintéticos. A configuração, por si só, não comprova consulta ao provedor nem indexação institucional.

## Verificação entregue

Os testes unitários exercitam validação de entrada, integridade, estado, falhas e recuperação usando dublês. O job Linux executa Docker/Compose reais: inicia a stack, adota A, constrói/promove a release fictícia B, confere persistência, retorna a A e confirma os três healths. Depois constrói C com alteração apenas na cópia de fixture, observa seu health com commit incorreto e exige falha do deploy, restauração de A e preservação do estado anterior. Quatro arquivos fictícios em data/private/index/n8n e um registro SQLite exclusivo sobrevivem às trocas; a limpeza remove somente esses marcadores.

Antes de iniciar a stack, `scripts/check_compose_policy_runtime.py` exercita a CLI Compose real em diretório temporário, sem consultar o daemon ou iniciar containers. Usa somente segredo sintético com aspas e `$`, exige aceitação do modelo permitido e rejeição de sete mutações adversariais de fonte, constantes e variáveis extras. Esse ensaio valida a política de configuração; não constitui teste de runtime dos serviços.

Esse é o cenário implementado no job; sua execução deve ser conferida no resultado do CI antes de registrar o aceite. A presença do script não comprova um ensaio concluído. O exercício não executa o gateway SSH da VPS, não acessa provedores de IA e não comprova jornadas RAG/OCR/n8n, restauração de backup ou produção. O ensaio de TLS/WebSocket usa certificado e domínios `.example` de fixture. A validação operacional de DNS/HTTPS de homologação já ocorreu separadamente, com evidência privada.

## Ativação e aceite

O código de CD está preparado; instalar/verificar o gateway, configurar Environments/secrets/regras GitHub e habilitar cada variável são etapas administrativas que só podem ser declaradas concluídas após execução. Não se declara CD ativo ou produção aceita por existir um workflow versionado. O fluxo da equipe continua branch de tarefa → PR para `release` → revisão de outro integrante e CI → homologação; promoção para `main` exige seu próprio PR e aceite.

Registrar evidências operacionais reais em local privado, sem anexar dados, `.env`, chaves, fingerprints, IP ou domínio contratado a issues, PRs e artefatos. Os exemplos públicos usam `.example`, `IP_DA_VPS`, `SHA256:FINGERPRINT` e SHA fictício. A integração não adiciona serviço pago ou conta de e-mail.
