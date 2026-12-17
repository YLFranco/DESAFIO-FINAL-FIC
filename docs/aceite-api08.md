# Ensaio integrado da API08

Este ensaio exige os workflows IA07–09 e as jornadas autenticadas da UI02 e da UI04. A branch da #23 parte da `release`. Na versão anterior às jornadas, o CI indica a etapa como ignorada. Isso não é evidência de aceite. Quando o despachante entra na composição, o CI executa os três cenários pela API. A execução com o n8n real é separada.

## Como reproduzir

Use um checkout limpo da composição integrada com Python 3.12 e as dependências de `requirements-ui.txt`. Para exercitar os contratos HTTP diretamente e obter o diagnóstico por teste, rode o comando abaixo.

```sh
python -m unittest -v tests.aceite_api08
```

Para repetir com o n8n 3.6.4 no Linux, use Docker com a imagem do n8n disponível localmente. Execute os comandos na raiz do mesmo checkout. O ensaio exige o ID da imagem criada a partir daquele código.

```sh
docker pull n8nio/n8n:3.6.4
docker build -t eduorienta-api:qa-api08 .
python3 scripts/ensaiar_api08.py --imagem-api "$(docker image inspect --format '{{.Id}}' eduorienta-api:qa-api08)"
```

O script usa dois contêineres descartáveis na mesma rede de loopback, sem publicar portas. O n8n inicia uma vez para criar a chave ativa. O script importa cópias de IA07, IA09 e UI04 com credenciais aleatórias e troca o hostname interno por loopback. O segundo início carrega esses três webhooks. Os contêineres não recebem diretórios de dados ou de segredos da aplicação. O teste monta somente código e fixtures em leitura. Nenhum provedor externo é consultado.

## O que conferir

| Cenário | Evidência exigida |
| --- | --- |
| Chat | A consulta de matrícula retorna a fonte fictícia QA-FONTE-01, página 1. Sem evidência, a resposta não cita fonte. O gestor não tem acesso à consulta do cidadão. |
| Atendimento | A repetição do cadastro e do anexo JSON devolve as mesmas referências. Uma falha simulada depois de escrever a minuta e antes do commit retorna 503, mantém o pedido e a mesma execução pendente, sem extração, minuta nem entrega persistida. |
| Retomada | Após recuperação e reenvio há uma extração e uma versão. A decisão autenticada gera outra execução. Repetir a decisão pendente não cria novo efeito. A resposta permanece indisponível até a liberação e continua inacessível a outro cidadão. |
| Gestão | O relatório mantém a versão e o recorte do painel. O gestor decide e libera separadamente. Reenviar o comando preserva uma única versão e uma única entrega. |
| Auditoria | O revisor e o gestor consultam suas trilhas. A API recusa gravação pelo usuário e consulta pelo cidadão. As tentativas de extração e RAG usam o identificador registrado. O teste verifica ausência de chaves, sessões e textos privados na resposta de auditoria. |

O registro de ferramenta corresponde a uma tentativa. A falha antes do commit pode exigir repetir o processamento. A garantia de unicidade conferida aqui vale para os efeitos persistidos. A retomada depois da decisão é chamada explicitamente na fila HTTP, com reenvio da mesma referência. O agendador periódico do n8n e os testes de navegação do Streamlit têm roteiros próprios.

## Alcance da evidência

O teste usa perfis fictícios, índice Chroma temporário, embeddings simulados e aprovação humana representada por ações autenticadas nos perfis de teste. A fonte de teste não autoriza nenhuma resposta institucional. O aceite da #32 ainda exige uma versão publicada, os oito formatos, uso externo da interface, persistência e recuperação operacionais. Para a #23, conferir separadamente a correlação da geração gerencial original com o relatório e os erros, além da retomada da decisão exercitada aqui.

Na rodada de 16/12/2026 (horário de Cuiabá), a composição temporária dos commits `34f1d75` (#74, incluindo #73) e `6d47b13` (#60, incluindo #56) passou pelos três cenários pela API e pelos mesmos três no n8n 3.6.4 isolado na VPS. A CLI do Compose 5.8.1 aceitou o modelo previsto e recusou oito alterações indevidas com segredos sintéticos. A homologação em uso não foi substituída.
