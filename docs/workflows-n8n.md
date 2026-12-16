# Workflows IA07 a IA10

Implementação das #18, #24, #27 e #30. A API orquestra efeitos persistentes e o
n8n dispara o processamento. A demonstração usa SQLite, originais fictícios da
QA01 e nenhuma chamada de modelo.

## Preparar a demonstração local

1. Migre o banco com `python -m scripts.manage_database migrate` e inicie a
   API com `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`.
   Configure `EDUORIENTA_WORKFLOW_TOKEN` na API, com valor aleatório de pelo
   menos 32 caracteres. Use banco e pasta privada de teste.
2. Importe os quatro JSONs de `workflows/n8n` no n8n 2.42.5. Nos nós HTTP,
   selecione a credencial Header Auth **EduOrienta API workflow** com nome de
   cabeçalho `X-EduOrienta-Workflow` e o valor configurado na API. Nos nós
   Webhook, selecione a credencial **EduOrienta evento webhook** com outro
   valor e cabeçalho `X-EduOrienta-Evento`. Ajuste as URLs fixas dos nós HTTP
   se API e n8n estiverem em hosts diferentes. Publique os workflows no
   ambiente de teste. Os exports começam desativados.
3. Registre uma solicitação pela API06, com sessão de cidadão fictício, e
   acrescente um JSON e um PDF da QA01. O despachante consulta um evento
   pendente por vez em `GET /api/v1/workflows/eventos`. Para disparar
   manualmente, envie `{"evento_id": 123}` ao webhook
   `/webhook/eduorienta-atendimento`, usando o ID retornado pela API. Uma
   credencial de máquina consegue processar somente eventos já persistidos.
4. Compare as versões pelo resultado do workflow e por
   `GET /api/v1/revisoes/individual/{protocolo}/{artefato_id}/{versao}` com
   uma sessão de revisor. Cada complemento aproveita as extrações existentes,
   mantém os originais e gera uma nova minuta pendente no mesmo protocolo.
   Aprovação e liberação continuam operações humanas da API07.
5. No **Dashboard gerencial**, entre como gestor autenticado. Clique em
   **Solicitar minuta gerencial**, confira a prévia e acione **Enviar para gerar
   minuta**. Pela API, consulte `GET /api/v1/indicadores` com a sessão de gestor.
   Copie o recorte completo e a versão retornada para
   `POST /api/v1/workflows/gerencial/solicitacoes`, com `recorte`,
   `versao_dados` e `chave_idempotencia`. O retorno 202 contém o evento e o
   ID do relatório. O despachante ou o webhook `/webhook/eduorienta-gerencial`
   processa esse evento. Confira a versão pendente em
   `GET /api/v1/revisoes/gerencial/{artefato_id}/1`. Reenvie a mesma
   solicitação para conferir a preservação do recorte e da versão.
6. Registre uma decisão pela API07. O evento humano é conferido pelo
   despachante ou por `/webhook/eduorienta-retomada`. Confira o estado e a
   versão retornados. A liberação ou publicação permanece na rota humana.

## Garantias exercitadas

| Entrega | Comportamento |
|---|---|
| #18 Atendimento | Seleção por formato persistido. DAT01 para texto, JSON, CSV e XLSX. IA02 para PDF e OCR. A extração e suas origens ficam no banco operacional. A máquina devolve somente a referência da minuta. |
| #24 Recuperação | ID de execução `WF-<evento>`. O checkpoint API08 confirma a extração ou a minuta na mesma transação do efeito. Reenvio após perda da resposta ou reinício converge para o resultado persistido. Decisões são eventos novos. A retomada consulta a revisão já registrada. |
| #27 Minuta gerencial | A API confere recorte, horário, fuso e versão usando o motor API09 e confirma o snapshot junto da solicitação. O relatório usa os agregados copiados, incluindo taxas não calculáveis e medianas em minutos. A fila gerencial é independente. |
| #30 Regressão | Casos QA01 com banco real, falhas controladas, regras de fontes, original privado e aprovação humana. Inclui execução com os três webhooks do n8n, reinício e despachante. |

`EDUORIENTA_WORKFLOW_CHAMADAS`, `EDUORIENTA_WORKFLOW_DURACAO_S`,
`EDUORIENTA_WORKFLOW_TIMEOUT_S` e `EDUORIENTA_WORKFLOW_TENTATIVAS` controlam
o orçamento da API. As tentativas extras cobrem timeout e indisponibilidade
transitória da ferramenta de leitura. As falhas definitivas e o orçamento
esgotado interrompem os disparos automáticos para aquele evento. Depois de
tratar a causa, reenvie o mesmo ID pelo webhook. As etapas concluídas são
reconhecidas pelo checkpoint. A auditoria guarda o identificador, ferramenta,
tempo, tentativas, código de falha e referências técnicas. A trilha de fontes
da minuta guarda somente IDs da curadoria. Campos de modelo, prompt e consumo
ficam vazios nas operações determinísticas.

## Verificação

Com o n8n 2.42.5 instalado, aponte `EDUORIENTA_N8N_BIN` para seu executável.
Em PowerShell, por exemplo:

```powershell
$env:EDUORIENTA_N8N_BIN = (Get-Command n8n.cmd).Source
python -B scripts/regressao_ia10.py --saida resultado-ia10.json
python -B -m unittest discover -s tests
python -B scripts/check_repository.py
python -B scripts/export_contracts.py --check
python -B tests/qa01/validar_offline.py
```

O teste n8n usa portas, credenciais e bancos temporários. Sem o executável, o
caso n8n fica explicitamente ignorado. O roteiro de RAG da IA10 recebe
`--conector-rag modulo:funcao` quando a IA05 estiver disponível. A função
recebe `pergunta`, `ano_letivo` e as `fontes` sintéticas do cenário.
Deve indexar o conjunto recebido e devolver `(RespostaRAGV1, versao_dados)`.
Os resultados guardam esperados, obtidos, IDs, versão e duração. Sem o
conector, os casos de RAG ficam pendentes e os testes do catálogo local
continuam executáveis.

## Pendências para o aceite

- #11, #12 e #17 continuam como dependências da #18. A leitura DOCX fica
  disponível quando o adaptador da IA03 estiver integrado. Áudio aguarda uma
  extração autorizada persistida. O workflow não envia originais a serviços
  externos.
- `EDUORIENTA_WORKFLOW_ORIENTACOES` é opcional e aponta para um JSON sob
  controle da curadoria com `{"itens": [{"categoria": "...", "fonte": FonteV1,
  "texto": "..."}]}`. A seleção considera serviço, ciclo e estado aprovado.
  Sem fonte aplicável ou diante de conflito, a minuta fica pendente para
  conferência. O formulário da API07 exige fontes válidas para aprovar.
- #23 precisa de aceite integrado da auditoria. #17 ainda depende da
  integração das ferramentas tipadas. #16 precisa fornecer o RAG real e
  passar a bateria de perguntas, reindexação e retirada do acervo. A
  validação local do catálogo é evidência separada da avaliação IA05.
- A tela de revisão gerencial da #28 ainda usa dados de demonstração. A API07
  permite consultar e revisar a versão real. A homologação na VPS depende do
  ambiente da #32.
