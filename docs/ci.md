# Integração contínua — API02 (#5)

O workflow [CI](../.github/workflows/ci.yml) executa em PRs para `release` e `main` e em pushes nessas branches. O check visível no PR é **Testes e validacoes**, do workflow **CI**. Ele testa o resultado de integração proposto pelo PR; uma execução bem-sucedida não equivale à homologação funcional nem à revisão de outro integrante.

## Verificações

1. Python 3.12, instalação das versões de `requirements-ui.txt` (que inclui `requirements.txt`) e `pip check`. O runner também instala `tesseract-ocr` e `tesseract-ocr-por`.
2. Sintaxe e indentação com `compile`, `tokenize` e `tabnanny`; sem tabs de indentação, espaços ao final ou falta de quebra de linha final nos arquivos Python em `app/`, `scripts/` e `tests/`. Os arquivos são lidos e compilados em memória, sem executar seu código.
3. Integridade e padrões conhecidos de segredos dos exports em `workflows/n8n/**/*.json`.
4. `EDUORIENTA_EXIGIR_OCR=1 OMP_THREAD_LIMIT=1 python -m unittest discover -s tests -v`, incluindo testes HTTP locais, OCR real em português e dados fictícios, sem API de IA ou serviço institucional externo. A ausência do executável Tesseract ou do idioma `por` gera falha nos testes de OCR, em vez de skip.
5. `python scripts/export_contracts.py --check`.
6. `python tests/qa01/validar_offline.py`, explicitamente: esse arquivo não é descoberto pelo padrão `test*.py` do unittest.
7. `python scripts/validar_acervo.py --estrutural`. Confere metadados e governança; não baixa as fontes, não abre o ZIP controlado e não comprova a integridade dos binários.

QA01 e IA01 estão integradas à base deste workflow. Os dois validadores são obrigatórios: arquivo ausente ou falha nesses comandos faz o CI falhar. Os casos de aceite ainda dependentes de funcionalidades futuras continuam registrados como não executados na matriz QA01; as verificações offline não presumem essas jornadas concluídas.

O runner baixa Python e dependências públicas durante a preparação. As verificações da aplicação usam fixtures e processos locais; não recebem secrets nem credenciais de produção. A permissão do token é apenas `contents: read` e o checkout não preserva suas credenciais. Não se usa `pull_request_target`. Execuções antigas do mesmo PR são canceladas; pushes não interrompem uma implantação em andamento.

O check **Container e persistencia** constrói a imagem e simula uma implantação no runner Linux, confere o commit e ambiente em `/health`, grava um marcador fictício e um usuário fictício no banco operacional da API05, recria o contêiner e confirma a persistência do arquivo e do registro SQLite. Na mesma imagem de runtime, executa também os cinco testes `tests.test_extracao_pdf.TestOCRReal`, com OCR obrigatório, usuário sem privilégios, raiz somente leitura e `/tmp` gravável conforme o Compose. As fixtures fictícias são montadas somente para leitura durante o teste e não são incluídas na imagem.

A preparação da #6 também constrói a imagem Streamlit e inicia o overlay API/UI/n8n. Uma chave n8n fictícia é gerada somente no runner, em arquivo externo ao checkout, sem exibir seu valor. A migração é executada explicitamente. `scripts/check_vps_runtime.py` confere os três serviços, comunicação pela rede interna e portas somente em loopback; com `--exercise-persistence`, cria marcadores exclusivos nos volumes, reinicia e recria os três serviços, confirma a persistência e remove apenas seus próprios marcadores. O teste não acessa provedores de IA, cria contas ou executa workflows de negócio. Isso não comprova HTTPS público, jornadas integradas ou restauração de backup.

Nginx e Certbot foram autorizados pelo usuário como exceção de infraestrutura após proposta explícita para resolver HTTPS. As demais ferramentas continuam seguindo o curso; não atribuir esses dois componentes às aulas. O gerador `scripts/render_https.py` valida domínios e portas e produz configuração genérica: no bootstrap HTTP, somente o challenge ACME é servido e as demais rotas retornam 503; após a emissão, o modo TLS mantém o challenge, redireciona HTTP, encaminha a UI com WebSocket e publica apenas o `/health` exato da API. O n8n não recebe rota pública.

Antes de considerar uma publicação, o CI valida a configuração Nginx em ambos os modos, incluindo TLS com certificado de fixture e nomes `.example`. Esse ensaio não usa DNS operacional, ACME público, domínio/IP contratados ou chaves de produção; não comprova emissão Let's Encrypt, acesso por outra rede, timer de renovação ou hook na VPS. A operação real, os registros DNS A/AAAA e o teste `certbot renew --dry-run --run-deploy-hooks` são conferidos em ambiente privado conforme [api03.md](api03.md). Não publicar esses identificadores ou configurações resolvidas nos logs e artefatos.

O job `deploy` depende do sucesso dos jobs `ci` e `container`, executa somente em push e chama o workflow reutilizável `deploy.yml`. A publicação de `release` exige a variável de repositório `DEPLOY_HOMOLOGACAO_ENABLED=true`; a de `main` exige `DEPLOY_PRODUCAO_ENABLED=true`. O ambiente é, respectivamente, `homologacao` ou `producao`, e o commit enviado é `github.sha`. A ativação depende da configuração e validação da VPS descritas em [deploy.md](deploy.md). Variáveis ausentes ou diferentes de `true` deixam o deploy desativado; isso não significa que houve uma publicação. PRs nunca recebem o job de implantação nem seus segredos.

O CD da #14 continua API-only e desativado para esta preparação manual. Aprovar a configuração HTTPS ou redirecionar os nomes raiz/`www` à homologação não habilita o CD, não amplia seu escopo aos três serviços e não promove `release` para `main`.

## Exports n8n

Guardar os workflows exportados individualmente em **`workflows/n8n/`**, inclusive em subpastas, no formato objeto JSON. O validador aceita referências às credenciais por `id` e/ou `name`, sem os seus valores. Valida nome, nós únicos, tipos/versões, posições, parâmetros e destinos das conexões. Rejeita JSON inválido, chaves repetidas, números não finitos, arquivo de credenciais no lugar de workflow, `pinData` ou `staticData` preenchidos, credenciais inline e padrões conhecidos de tokens/segredos em parâmetros, cabeçalhos e URLs.

Valores secretos devem ser configurados nas credenciais da instância n8n. Quando adequado ao nó, o validador permite referência sem valor no formato `={{ $env.NOME_DA_VARIAVEL }}`; isso não configura nem disponibiliza essa variável ao n8n. Não exportar amostras de execução nem dados particulares. Os erros não imprimem os valores suspeitos.

Se não há export, o log registra **zero exports**, sem alegar que um workflow de atendimento foi testado. Os testes do próprio validador usam um workflow sintético e exercitam casos permitidos e rejeitados. A detecção por padrões não é uma garantia de ausência de qualquer segredo: a revisão do diff continua necessária. A validação estrutural não executa workflows, não verifica a existência das credenciais na VPS e não substitui os testes de integração n8n.

## Reprodução local

```sh
sudo apt-get update
sudo apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-por
python -m pip install -r requirements-ui.txt
python -m pip check
python scripts/check_repository.py
EDUORIENTA_EXIGIR_OCR=1 OMP_THREAD_LIMIT=1 python -m unittest discover -s tests -v
python scripts/export_contracts.py --check
python tests/qa01/validar_offline.py
python scripts/validar_acervo.py --estrutural
```

## Revisão e proteção das branches

O fluxo da equipe é branch de tarefa criada de `release` → PR para `release` → CI e revisão por outro integrante → merge → homologação. A promoção é PR de `release` para `main`, com CI, revisão e aceite da homologação antes de produção. Não aprovar o próprio PR nem registrar uma revisão humana que não ocorreu.

Um administrador deve configurar regras para **ambas** as branches: exigir PR, pelo menos uma aprovação de outro integrante, descartar aprovação após alteração e exigir o check **Testes e validacoes** do workflow **CI**. Depois da primeira execução, selecionar o nome mostrado no GitHub, pois a interface pode acrescentar o nome do workflow. Impedir exclusão/force push e restringir quem pode atualizar `main`, conforme as permissões da equipe. Se usar fila de merge no futuro, incluir o evento `merge_group` antes de ativá-la.

Este documento descreve a configuração necessária; não afirma que as proteções estão ativas. A disponibilidade depende das permissões e do plano do repositório. Sem regra ativa, o GitHub pode permitir merge com check reprovado, e a equipe deve respeitar o mesmo critério manualmente.

## Base das aulas e Actions

As verificações seguem qualidade/exceções de Python 5, integração/Git/variáveis de ambiente de Python 17, princípios de testes e entrega contínua de Engenharia de Dados Dia 1 (DataOps) e exportação sem segredos de Agentes 13–15. GitHub Actions é a escolha explícita da equipe para executar esses comandos; não se acrescentou um serviço de IA ou ferramenta de formatação externa.

As Actions oficiais estão fixadas pelo SHA verificado dos tags: [checkout v6.0.2](https://github.com/actions/checkout/releases/tag/v6.0.2), `de0fac2e4500dabe0009e67214ff5f5447ce83dd`, e [setup-python v6.2.0](https://github.com/actions/setup-python/releases/tag/v6.2.0), `a309ff8b426b58ec0e2a45f0f869d46889d02405`. A configuração de Python segue a [documentação oficial do GitHub](https://docs.github.com/en/actions/tutorials/build-and-test-code/python). Atualizações desses pins devem passar por PR e CI.
