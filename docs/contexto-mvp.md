# EduOrienta MT — Ficha de contexto, recorte do MVP e regras de negócio

> **Issue:** #1 — [F1][Dev 1] CTX01 — Definir ficha de contexto, recorte do MVP e regras de negócio
> **Fase:** 1 — Planejamento, contratos e gabaritos
> **Versão do documento:** 1.0 (rascunho para revisão)
> **Data de referência das fontes:** 09/12/2026 (data de consulta registrada na pesquisa e no inventário)
> **Data de elaboração:** 11/12/2026
> **Natureza:** protótipo acadêmico do curso FIC_DEV. Este documento **não** é ato da SEDUC-MT, não descreve um canal oficial e não substitui as fontes normativas citadas.

## Sumário

1. [Como ler este documento](#1-como-ler-este-documento)
2. [Ficha de contexto](#2-ficha-de-contexto)
3. [Cobertura dos dez serviços do catálogo](#3-cobertura-dos-dez-serviços-do-catálogo)
4. [Quatro naturezas de atendimento](#4-quatro-naturezas-de-atendimento)
5. [Recorte da primeira demonstração: SED10, matrícula 2027](#5-recorte-da-primeira-demonstração-sed10-matrícula-2027)
6. [Regras de negócio com fontes](#6-regras-de-negócio-com-fontes)
7. [Mapa RF01–RF12](#7-mapa-rf01rf12)
8. [Tecnologias, aulas e escolhas da equipe](#8-tecnologias-aulas-e-escolhas-da-equipe)
9. [Decisões de contexto para os contratos da #2](#9-decisões-de-contexto-para-os-contratos-da-2)
10. [Lacunas, divergências e pendências de confirmação](#10-lacunas-divergências-e-pendências-de-confirmação)
11. [Fontes](#11-fontes)
12. [Conferência dos critérios de aceite](#12-conferência-dos-critérios-de-aceite)

---

## 1. Como ler este documento

### 1.1 Classes de evidência

Cada regra e afirmação sobre o domínio recebe uma classe. A classificação segue a pesquisa 06, seção 2.

| Classe | Significado | Uso no protótipo |
|---|---|---|
| **O** — Oficial verificada | Texto localizado em ato ou página oficial do pacote de fontes | Pode fundamentar orientação, respeitados o ano letivo e o alcance da fonte |
| **C** — Condicional | Oficial, mas depende do caso, da edição, da unidade ou de confirmação de vigência | Orientar e encaminhar à revisão; nunca bloquear automaticamente |
| **P** — Pendente | Informação não confirmada nas fontes disponíveis | Registrar a lacuna; não codificar como regra de decisão |
| **A** — Acadêmica | Requisito dos enunciados do curso | Implementar como requisito do projeto |
| **T** — Técnica (decisão da equipe) | Proposta da equipe para viabilizar o protótipo | Validar na equipe; nunca apresentar como procedimento oficial |

### 1.2 Identificadores de fontes

Os identificadores **F01–F15** são os da planilha `Inventario_SEDUC_MT.xlsx` e da proposta `projeto_final_seduc_mt.pdf`, seção 9. Os PDFs em `03-pesquisa-seduc/01_fontes_publicas/` usam os mesmos números (F02, F04, F06, F07, F10, F11). As pesquisas 01–07 usam numerações **locais** próprias: quando cito uma delas, indico o arquivo (por exemplo, “pesquisa 06, F10” = Edital ECEJA 2026). A lista completa está na [seção 11](#11-fontes).

### 1.3 Origem da descrição da issue

A descrição e os critérios de aceite da #1 foram lidos em `04-issues/issue-01-ctx01.md` e conferidos com `04-issues/issues_dev1_referencia.txt`; o texto dos dois arquivos é igual. Os vínculos entre RF e issues das três frentes foram conferidos em `04-issues/issues_todas.json`, a exportação do backlog com as 33 tarefas (#1–#33) e o roteiro #34 (“Ordem de desenvolvimento e distribuição das 33 tarefas”, tabela “Cobertura dos requisitos”).

---

## 2. Ficha de contexto

A ficha segue os oito elementos exigidos em `projeto_final.pdf`, seção 3 (p. 3). Ela incorpora a proposta da equipe (`projeto_final_seduc_mt.pdf`, seção 1) e a corrige com o texto integral da Portaria 663/2026 (F02), que a pesquisa 06 ainda não tinha conseguido ler.

| Elemento | Definição para o EduOrienta MT | Classe | Fonte |
|---|---|---|---|
| **Secretaria / órgão** | Secretaria de Estado de Educação de Mato Grosso (SEDUC-MT), órgão da administração direta do Poder Executivo estadual, responsável pela educação básica na rede estadual. | O | Pesquisa 01, §2; F01 |
| **Setor de referência** | Para matrícula e conferência documental: **Secretaria Escolar** da unidade (Secretário Escolar), sob supervisão do Diretor Escolar. Encaminhamentos regionais: **COGER** das DRE/DME. Coordenação da rede: **Núcleo de Matrículas (NMAT)** da SGESC. No protótipo, essas atribuições são apenas **referência de encaminhamento**; nenhuma é exercida pela aplicação. | O (competências) / T (uso no protótipo) | F02, arts. 7º–10, pp. 2–3 |
| **Situação-problema** | Famílias e estudantes precisam distinguir regras por ano letivo, canal (Matrícula Web ou presencial) e perfil (novo estudante, rematrícula, PAEDE, EJA). Fontes oficiais convivem com orientações de ciclos diferentes, como a Portaria 755/2025 (2026), avisos antigos no Matrícula Web e a Carta de Serviços sem edição identificada. A finalidade da aplicação é orientar com fonte citada, receber e pré-conferir documentos fictícios, pedir complemento e entregar somente a resposta aprovada por pessoa revisora. **Não há medição** de volume de erros, tempo de espera ou carga de trabalho real da SEDUC. | O (fragmentação verificável) / P (medidas) | Proposta, seção 1; pesquisa 04, §6.1; pesquisa 06, §5 |
| **Público** | **Externo:** estudantes atuais e potenciais da rede estadual; pessoas que retomam os estudos; ex-estudantes e concluintes; pais e responsáveis legais; representantes autorizados, quando o serviço admite; interessados na EJA; Público-Alvo da Educação Especial (PAEDE); cidadãos em busca de informação pública. **Interno simulado:** revisor individual, gestor/revisor gerencial e curador do acervo. A lista de público do 2º parágrafo de `seduc_situacao_problema.pdf` (servidores, aposentados, pensionistas, contribuintes) **não foi adotada**; ver lacuna L01. | O / síntese (externo); A/T (interno) | Pesquisa 02, §§4 e 8; proposta, seção 1 |
| **Serviços atendidos** | Os dez itens SED01–SED10 são cobertos por **orientação geral fundamentada**. A **primeira demonstração ponta a ponta** é **SED10 — conferência documental para matrícula 2027**. Os limites de cada serviço estão na [seção 3](#3-cobertura-dos-dez-serviços-do-catálogo). A aplicação **não** emite atos escolares, **não** confirma vaga e **não** opera sistemas oficiais. | A (catálogo) / T (recorte) | `seduc_situacao_problema.pdf`, p. 1; plano da equipe, p. 1 |
| **Responsáveis humanos** | **Revisor individual (simulado):** confere evidências e minuta, edita, aprova, reprova ou pede correção da resposta individual. **Gestor (simulado):** revisa a minuta do relatório gerencial. **Curador (simulado):** habilita e retira fontes do acervo. A aprovação no protótipo é **acadêmica** e não equivale a ato da SEDUC. A **efetivação oficial** da matrícula cabe à Secretaria Escolar. | A (revisão humana) / T (perfis) / O (efetivação) | `projeto_final.pdf`, RF09–RF10; F02, arts. 10 e 28 |
| **Canais** | **Oficiais (referência, sem integração):** Portal Matrícula Web; secretaria da unidade escolar (atendimento presencial); DRE/DME; telefone 0800 065 1717 para dúvidas de matrícula; Ouvidoria/Fale Cidadão para manifestações. **Do protótipo:** página privada “Minhas solicitações”, vinculada ao protocolo, para o titular; chat com orientação geral e consulta de andamento; painel gerencial restrito ao gestor. | O (canais) / T (canais do protótipo) | F02, arts. 20, 23, 30; F04, p. 2; pesquisa 07, §4 |
| **Dados e documentos** | **Solicitação:** mensagem, titular fictício, solicitante e vínculo de representação, protocolo, categoria, datas, situação. **Contexto pedido conforme a pergunta:** ano letivo, etapa/ano, município, escola, condição do solicitante. **Anexos:** somente os pertinentes, nos oito formatos do RF02, sempre fictícios e marcados “DADO FICTÍCIO — SEM VALIDADE”. **Acervo:** fontes oficiais autorizadas pelo curador, separadas dos anexos dos cidadãos. | A / T | `projeto_final.pdf`, RF01–RF04; `LEIA_ME.md`, §04 |
| **Regras de negócio** | Identificar ciclo, rede e serviço; verificar aplicabilidade; conferir presença e legibilidade; citar fonte; encaminhar dúvidas à revisão; preservar versões. **Ausência de evidência nunca comprova irregularidade.** As regras estão detalhadas na [seção 6](#6-regras-de-negócio-com-fontes). | O / C / T | F02; pesquisa 06; proposta, seção 1 |
| **Indicadores específicos** | Protocolos únicos, situação, decisões, duração e motivos de pendência documental. Indicador de domínio: **taxa de pendência documental SED10** = protocolos SED10 com pendência documental aberta ÷ total de protocolos SED10 no recorte. Fórmulas na [seção 7.2](#72-cinco-tabelas-e-cinco-gráficos-rf07). | A / T | `projeto_final.pdf`, RF07; proposta, seção 7 |
| **Resposta esperada** | Texto da **versão aprovada**, com motivo, próximos passos, fonte citada e data, entregue na página privada do protocolo. A resposta informa que a **conferência final e a efetivação são feitas pela Secretaria Escolar**. O relatório agregado vai apenas para o gestor autorizado. | A / T | Proposta, seções 1 e 3; F02, art. 28 |
| **Limites** | Ver [seção 2.1](#21-limites-do-protótipo). | — | — |

### 2.1 Limites do protótipo

| ID | Limite | Classe | Fundamento |
|---|---|---|---|
| LIM-01 | **Sem integração** com SigEduca/GED, Matrícula Web, Sigadoc, Portal do Governo MT, Ouvidoria ou qualquer sistema da SEDUC. Nenhuma integração foi autorizada ou testada. | T | Pesquisa 03, §9; pesquisa 07, §8 |
| LIM-02 | **Nenhuma API pública** de escolas, vagas, estudantes ou solicitações foi confirmada. O catálogo CKAN estadual não respondeu na consulta. | O (constatação) | Pesquisa 05, §5 |
| LIM-03 | Não confirma vaga, não reserva vaga, não efetiva matrícula, não emite comprovante, histórico, certificado ou atestado. | O (competência da escola) / T | F02, arts. 10 e 28 |
| LIM-04 | Não atesta autenticidade de documentos. OCR legível não comprova autenticidade; CPF válido não comprova identidade. | T | Pesquisa 06, §4.10 |
| LIM-05 | Não indefere nem cancela pedidos. As hipóteses de cancelamento do art. 29 são executadas pelo Secretário Escolar, não pela aplicação. | O / T | F02, art. 29, p. 6 |
| LIM-06 | Não faz diagnóstico nem decide elegibilidade para AEE ou escola especializada; não solicita CID ou laudo por padrão. | O / T | F02, art. 20, §4º; pesquisa 06, §4.9 |
| LIM-07 | Usa **somente dados pessoais fictícios**. Não usa cópias de RG, CPF, históricos, laudos, comprovantes ou gravações reais. | A | `projeto_final.pdf`, seção 10; `LEIA_ME.md`, §04 |
| LIM-08 | Anexos de cidadãos **nunca** entram no acervo do RAG. | A / T | `projeto_final.pdf`, RF04; proposta, seção 6 |
| LIM-09 | Não se apresenta como canal oficial da SEDUC. Exibe o aviso “Protótipo acadêmico com dados fictícios”. | T | `proposta_e_roteiro.pdf`, p. 1 |
| LIM-10 | Não responde sobre benefícios previdenciários; apenas indica o canal do MTPrev, sem análise de direitos. | T | Proposta, seção 1; F15 |

---

## 3. Cobertura dos dez serviços do catálogo

Os códigos vêm de `seduc_situacao_problema.pdf`, p. 1. Todos os serviços recebem **orientação geral** pelo chat e pelo RAG. Somente **SED10** tem fluxo individual completo na primeira demonstração. A proposta indica que a mesma estrutura poderá ser estendida depois a outros serviços (`proposta_e_roteiro.pdf`, p. 1).

| Código | Serviço | Correspondência oficial (pesquisa 03, §4) | Cobertura no MVP | Fonte principal | Limite de competência |
|---|---|---|---|---|---|
| SED01 | Matrícula escolar | Confirmado nominalmente | Orientação; reutiliza calendário de SED10 | F02, arts. 15–16, 20, 23, 30–31 | Não confirmar vaga nem efetivar matrícula |
| SED02 | Transferência escolar | Confirmado nominalmente | Orientação | F02, art. 14 | Não alterar vínculo; transferência é providenciada pela escola de origem no SigEduca |
| SED03 | Renovação de matrícula | Confirmado nominalmente | Orientação | F02, arts. 2º e 13 (rematrícula automática) | Não instruir família a pedir nova vaga sem necessidade; alocação depende do resultado final |
| SED04 | Histórico escolar | Confirmado nominalmente | Orientação | F07, item 8.1, p. 48; F08 | Não emitir histórico; confirmar a guarda atual do acervo de escolas extintas |
| SED05 | Certificado de conclusão | Confirmado nominalmente | Orientação | F08; F13 | Não inferir conclusão; distinguir curso regular de certificação por exame |
| SED06 | Declaração escolar | Correspondência funcional (atestados) | Orientação | F13, art. 24, VII | Não emitir atestado; perguntar se é matrícula, frequência ou conclusão |
| SED07 | Localização de escolas | Correspondência funcional | Orientação; consulta estruturada só após obter base validada | F10; Matrícula Web (F05) | Oferta cadastrada não garante vaga; resultado vazio não prova inexistência |
| SED08 | EJA | Confirmado nominalmente | Orientação | F11, art. 16, p. 6; F07, item 7.3, p. 17 | Não declarar elegibilidade definitiva; curso EJA ≠ exame certificador |
| SED09 | Educação Especial | Correspondência funcional | Orientação e encaminhamento | F02, art. 20, §§3º–4º; F12 | Não diagnosticar; PAEDE não justifica recusa de matrícula |
| **SED10** | **Documentação para matrícula** | **Etapa de serviço** (não é serviço autônomo no catálogo oficial) | **Fluxo individual completo — 1ª demonstração** | **F02, arts. 5º, 12, 23–25, 27–29** | **Pré-conferência simulada; conferência, validação e efetivação são da Secretaria Escolar** |

> **Observação (O):** SED10 não aparece como serviço independente no catálogo da SEDUC. É uma etapa do processo de matrícula (pesquisa 03, §5.10). O protótipo **simula uma pré-conferência** antes da confirmação oficial. Por isso, a resposta precisa dizer que a conferência final é da escola.

---

## 4. Quatro naturezas de atendimento

O critério de aceite exige distinguir quatro coisas que o código, a interface e as mensagens **não podem confundir**. A tabela abaixo é a referência para contratos (#2), interface (UI01–UI07) e testes (QA01).

| Natureza | O que é | Quem produz / decide | Exige protocolo e identificação? | Pode chegar ao cidadão? | Efeito oficial | Classe |
|---|---|---|---|---|---|---|
| **1. Orientação geral** | Resposta a pergunta sobre regras, prazos, canais e documentos, fundamentada em trecho do acervo autorizado (RAG), com fonte e data | Assistente virtual (chat + RAG); o código filtra fontes por ciclo e status | Não. Não pede dado pessoal desnecessário | Sim, imediatamente, **identificada como orientação geral** e com a fonte | Nenhum | A (RF05–RF06) / T |
| **2. Solicitação individual** | Pedido registrado por um titular autenticado, com anexos, que gera protocolo, dicionário de resposta e minuta individual | Cidadão abre; aplicação registra; agente coordena extração, verificações e minuta | Sim: protocolo único, vínculo titular/solicitante | Só a **situação pública** e as **pendências** enquanto não houver aprovação | Nenhum | A (RF01, RF10) |
| **3. Decisão sobre a minuta** | Decisão humana sobre a **versão** da resposta proposta: editar, aprovar, reprovar ou pedir correção, com identidade, data, justificativa e versão. A revisão gerencial é independente e decide **somente** sobre o relatório agregado | Revisor individual (resposta) ou gestor (relatório), ambos **simulados** | Sim (vinculada a protocolo/versão ou a recorte/versão do relatório) | Somente a versão individual **aprovada**, na projeção de campos autorizados | **Nenhum.** Aprovar a minuta não é matrícula, deferimento ou ato da SEDUC. Reprovar a minuta não é indeferimento | A (RF09–RF10) / T |
| **4. Efetivação oficial da matrícula** | Ato da instituição competente: a Secretaria Escolar confere, valida e arquiva a documentação, atualiza o SigEduca/GED, efetiva a matrícula e emite o comprovante. O cancelamento de solicitações após o prazo também é ato da escola | **Secretaria Escolar / Secretário Escolar** da unidade, fora do protótipo | — | O protótipo apenas **indica o canal** e informa que essa etapa ocorre na escola | **Sim**, e só nos sistemas oficiais | O — F02, arts. 2º (def. de matrícula), 10, 28 e 29, pp. 1, 3 e 6 |

**Regras de separação (T, derivadas de RF06, RF09 e RF10):**

- O chat **nunca** comunica decisão ainda não aprovada nem expõe minuta interna (RF06).
- Aprovar o relatório gerencial **não** libera, aprova nem altera a situação de nenhuma solicitação individual (RF09; teste exigido em UI07 #28).
- Editar uma minuta já aprovada gera **nova versão pendente** (RF10).
- Toda mensagem ao cidadão sobre SED10 informa que a efetivação é feita pela Secretaria Escolar no período oficial (F02, arts. 23 e 28).
- “Aguardando complementação” é um **pedido de complemento ao protótipo**. Não é a exigência oficial da escola prevista no art. 27, embora o conteúdo seja análogo.

---

## 5. Recorte da primeira demonstração: SED10, matrícula 2027

### 5.1 Cenário (dados inteiramente fictícios)

> Uma responsável fictícia (**cidadã A**) pede a conferência dos documentos para **confirmar a matrícula de 2027** do filho, que é menor de idade, novo estudante do Ensino Fundamental. Ela anexa um **comprovante de endereço fictício ilegível**. O sistema gera o protocolo, identifica a ilegibilidade e pede complemento. A responsável **substitui o arquivo no mesmo protocolo**. O agente reprocessa, monta o dicionário de resposta e a minuta, e encaminha à revisão. A pessoa revisora **aprova a versão individual**. Só então a cidadã A lê a resposta. O **cidadão B** não acessa nada do pedido de A.

Fontes do cenário: plano da equipe, pp. 1 e 5; `LEIA_ME.md`, §04; proposta, seções 3 e 8.

### 5.2 Base temporal do ciclo 2027

| Evento | Período | Classe | Fonte |
|---|---|---|---|
| Rematrícula automática (remanejamento pelo secretário) | 08/09/2026 a 11/09/2026 | O | F02, art. 13 e Anexo I, pp. 3 e 9 |
| Atualização de cadastro de usuário no Matrícula Web | 21/09/2026 a 16/10/2026 | O | F02, art. 20, §1º, I, p. 5 |
| Solicitação PAEDE / Cuiabá / demais municípios | 01/10, 05/10 e 06/10 a **16/10/2026** (texto da portaria) | O | F02, art. 20, §1º, II–IV, p. 5 |
| Prorrogação da solicitação on-line | Até **23/10/2026** | C — só em comunicado; ato formal não localizado (lacuna L04) | F03; F04, p. 1 |
| **Apresentação ou envio (upload) da documentação e confirmação** | **18/12/2026 a 08/01/2027** | O | F02, arts. 20, §1º, V, 23 e 31, §2º; Anexo I |
| Início do ano letivo | 01/02/2027 | O | F02, Anexo I, p. 9 |

**Situação na data de referência (09/12/2026) e na elaboração (11/12/2026):** a janela ordinária de solicitação on-line já terminou e a fase de confirmação e envio de documentos ainda não começou. Quem perdeu o prazo continua com direito a vaga na rede, mas não necessariamente na escola escolhida, e deve procurar uma escola presencialmente (F04, pp. 1–2; F02, art. 30, p. 6). As datas devem ser revalidadas antes da demonstração (proposta, seção 6).

### 5.3 Jornada da demonstração e estados

Os estados mínimos vêm de `projeto_final.pdf`, seção 9.

| Passo | Ação | Ator | Estado resultante | Evidência esperada |
|---|---|---|---|---|
| 1 | Cidadã A entra, escolhe “Conferir documentos para matrícula”, informa ano letivo 2027 e etapa, escreve a dúvida e anexa o comprovante **ilegível** | Cidadã A | Recebida | Protocolo único gerado **após** persistência |
| 2 | Agente aciona extração/OCR; o campo de endereço fica **nulo** e a verificação fica marcada como ilegível | Agente + ferramentas | Em processamento → **Aguardando complementação** | Verificação “ilegível” com origem `arquivo, página`; original preservado |
| 3 | Cidadã A vê qual arquivo substituir e envia cópia **legível** **no mesmo protocolo** | Cidadã A | Aguardando complementação → Em processamento | Mesmo protocolo; arquivo anterior e histórico preservados |
| 4 | Agente reprocessa, consulta F02 (ciclo 2027, art. 5º) e gera o dicionário e a minuta v1 | Agente | **Aguardando revisão** | Dicionário validado por esquema; fontes com localizador |
| 5 | Enquanto aguarda revisão, cidadã A **não vê** a minuta | Aplicação | — | Teste de bloqueio de rascunho |
| 6 | Revisor compara anexo, campos extraídos, trecho oficial e minuta. *(Roteiro de apresentação: reprovar a v1 com justificativa, corrigir e gerar a v2)* | Revisor | Reprovada/Em correção → Em processamento → Aguardando revisão | Identidade, data, justificativa, versão |
| 7 | Revisor **aprova a versão individual** | Revisor | **Aprovada** | Decisão vinculada à versão exata |
| 8 | Aplicação libera ao titular a projeção autorizada da versão aprovada | Aplicação | **Respondida** | Texto exibido = versão aprovada |
| 9 | Cidadão B tenta acessar o protocolo de A | Cidadão B | — | Acesso negado (pedido, anexo e rascunho) |
| 10 | Reinício da aplicação | — | Estado preservado | Protocolo, anexo e decisão continuam disponíveis |

```mermaid
flowchart TD
    A[Recebida] --> B[Em processamento]
    B --> C[Aguardando complementação]
    C -->|complemento no mesmo protocolo| B
    B --> D[Aguardando revisão]
    B --> E[Erro de processamento]
    E -->|retomada controlada| B
    D --> F[Aprovada]
    D --> G[Reprovada ou Em correção]
    G --> B
    F --> H[Respondida]
```

### 5.4 Resultado esperado: exemplo de resposta aprovada

O texto abaixo é fictício e serve de gabarito de forma, não de conteúdo real (proposta, seção 3). A redação final depende da revisão:

> “Para confirmar o pedido de vaga de 2027, o período divulgado é de 18 de dezembro de 2026 a 8 de janeiro de 2027. O comprovante de endereço enviado agora está legível. Leve os documentos originais à secretaria da escola ou envie-os pelo Portal Matrícula Web dentro desse período. A secretaria escolar fará a conferência final e a efetivação da matrícula.
> Fonte: Portaria nº 663/2026/GS/SEDUC/MT, arts. 5º, 23 e 28.”

### 5.5 Dentro e fora do recorte

| Dentro | Fora (nesta demonstração) |
|---|---|
| Novo estudante, menor, Ensino Fundamental, ciclo 2027, via confirmação | Processo seletivo (arts. 33–35), escolas militares (Anexo II), escolas do campo/quilombolas/indígenas/especiais com matrícula só presencial (art. 32) |
| Verificar presença e legibilidade dos documentos do art. 5º, §1º | Avaliar autenticidade, idade × etapa, histórico × série (art. 29, II–IV) |
| Pedido de complemento e reenvio no mesmo protocolo | Lista de espera, redimensionamento, transferência no meio do ano |
| Aprovação da versão individual pelo revisor | Efetivação, cancelamento ou emissão de comprovante |
| Indicadores sobre os pedidos fictícios gravados | Indicadores reais da rede (por exemplo, os números de vagas de F04) |

---

## 6. Regras de negócio com fontes

### 6.1 SED10 — Documentação para matrícula 2027

Base principal: **F02 — Portaria nº 663/2026/GS/SEDUC/MT**, assinada em 11/08/2026, publicada no DO nº 29.294 de 13/08/2026. É a referência do ano letivo 2027 e revoga a Portaria 755/2025 (art. 55, p. 9).

#### Documentos do art. 5º, §1º (F02, pp. 1–2)

| ID | Documento | Aplicabilidade | Classe | Tratamento no protótipo (T) |
|---|---|---|---|---|
| RN-SED10-01 | Histórico Escolar **ou** Atestado de Transferência | Todo estudante; alternativas entre si | O | Aceitar qualquer das alternativas; não exigir de quem nunca estudou sem confirmação (marcar “a confirmar”) |
| RN-SED10-02 | RG e CPF do estudante | Todo estudante | O | Registrar presença e legibilidade; CPF válido não comprova identidade |
| RN-SED10-03 | Certidão de Nascimento **ou** Casamento | Todo estudante; alternativas | O | Não exigir as duas (CT19 da pesquisa 06) |
| RN-SED10-04 | RG e CPF do pai, da mãe ou do responsável legal | Estudante **menor de 18 anos** | O | “Não aplicável” para maior de idade |
| RN-SED10-05 | Comprovante de endereço **atualizado** | Todo estudante | O (exigência) / P (critério de “atualizado”) | Extrair endereço e data se legíveis; **não inventar prazo de validade** |
| RN-SED10-06 | Tipo sanguíneo e fator Rh | Todo estudante | O | Registrar só a presença; não enviar o valor ao modelo (dado de saúde) |
| RN-SED10-07 | Carteira de vacinação atualizada ou comprovante (Lei Estadual 10.736/2018, arts. 1º e 2º) | Crianças em idade escolar no ensino infantil, fundamental e médio, nos termos da lei | O no recorte legal / P para adultos e EJA | Registrar a presença do documento e encaminhar dúvidas sobre adultos, EJA e regularização à unidade escolar |
| RN-SED10-08 | Atestado médico oftalmológico ou avaliação técnica de optometria (Lei nº 11.851, de 27/07/2022) | **Somente Ensino Fundamental** | O | “Não aplicável” no Ensino Médio (CT22 da pesquisa 06). Ver L06 sobre a lei citada pela Carta |
| RN-SED10-09 | Documento comprobatório PAEDE | “Caso seja aplicável” | C | Pedir só se o solicitante indicar PAEDE; aceitar **qualquer um** dos documentos do art. 21 (PAEE, avaliação biopsicossocial, avaliação psicopedagógica ou laudo médico, PEI); não exigir laudo |
| RN-SED10-10 | Documento comprobatório da guarda ou da representação legal do estudante | “Quando necessário” (art. 5º, §1º, p. 2), combinado com o art. 3º (p. 1): o estudante maior solicita a própria matrícula; o menor é representado pelo responsável legal | C | **Estudante maior solicitando em nome próprio:** “não aplicável”. **Solicitação feita em nome de estudante menor:** o item é aplicável e pede a comprovação de guarda ou representação **quando necessária**. A portaria não define o que torna a comprovação necessária: o protótipo não presume a hipótese, marca “a confirmar” e encaminha à revisão |
| RN-SED10-11 | Termo de Ciência sobre Tratamento de Dados Pessoais | Listado no §1º; formalizado conforme §§2º–4º | O | Registrar presença. O termo é disponibilizado pela SEDUC; o protótipo não gera termo oficial |
| RN-SED10-12 | Termo de Ciência do Uso de Imagem e Voz | Listado no §1º | O (listado) / P (consequência da ausência) | Registrar presença; nunca tratar ausência como recusa |
| RN-SED10-13 | CPF obrigatório na efetivação da matrícula **EJA**, exceto educação prisional e/ou imigrantes | EJA | O | Fora do recorte da demonstração; registrar para SED08 |
| RN-SED10-14 | Comprovante de inscrição no CadÚnico | “Dependendo da situação” | C — **só em comunicado** (F04, p. 2); não consta do art. 5º | Não exigir; mencionar só como possível complemento indicado pela escola (L05) |

#### Regras de processo (F02)

| ID | Regra | Classe | Fonte | Tratamento no protótipo |
|---|---|---|---|---|
| RN-SED10-20 | A solicitação de matrícula é feita pelo estudante maior de idade ou pelo responsável legal, se menor | O | Art. 3º, p. 1; art. 22 | Separar titular (estudante) de solicitante; registrar o vínculo |
| RN-SED10-21 | A documentação é obrigatória no ato da matrícula, pelo Matrícula Web ou presencialmente, com **originais para conferência** e entrega de cópias | O | Art. 5º, caput, p. 1 | A resposta orienta levar os originais; o protótipo trabalha só com cópias fictícias |
| RN-SED10-22 | Cabe ao estudante ou responsável apresentar documentação **completa, autêntica e legível** e atender às solicitações de complementação | O | Art. 12, II e IV, p. 3 | Fundamenta a pendência “ilegível” e o pedido de complemento |
| RN-SED10-23 | Confirmação de 18/12/2026 a 08/01/2027, presencial na Secretaria Escolar ou on-line pelo Matrícula Web | O | Art. 23, p. 5 | Calendário versionado por ano letivo |
| RN-SED10-24 | A falta de confirmação no prazo implica **perda da reserva da vaga** | O | Art. 24, §3º, p. 5 | Informar o prazo; o protótipo não executa a perda |
| RN-SED10-25 | Na fase de upload, a Secretaria Escolar analisa os documentos e, se estiverem ilegíveis, incompletos ou inconsistentes, pede substituição ou complementação **durante o período de confirmação** | O | Art. 27, p. 6 | Análogo oficial do fluxo “Aguardando complementação”; o pedido do protótipo **não substitui** o da escola |
| RN-SED10-26 | Antes da efetivação, a Secretaria Escolar confere a documentação, atualiza o SigEduca/GED, efetiva a matrícula e emite o comprovante | O | Art. 28, p. 6; art. 10, p. 3 | Natureza 4 (efetivação oficial), fora do protótipo |
| RN-SED10-27 | Após o prazo, o Secretário Escolar cancela solicitações sem documentação, com idade incompatível com a etapa, com modalidade inconsistente ou com série incompatível com o histórico | O | Art. 29, I–IV, p. 6 | **Não automatizar**; nunca comunicar cancelamento |
| RN-SED10-28 | Quem não solicitou no Matrícula Web pode requerer matrícula diretamente na escola, com documentação e vaga; se não houver vaga, pode entrar na lista de espera e procurar a DRE/DME | O | Art. 30, p. 6; F04 | Encaminhar, nunca indeferir |
| RN-SED10-29 | A condição PAEDE não justifica recusa de matrícula, negativa de vaga ou direcionamento compulsório | O | Art. 20, §4º, p. 5 | Nenhuma verificação pode usar PAEDE como critério negativo |
| RN-SED10-30 | Casos omissos vão ao NMAT/CGREDE via Sigadoc | O | Art. 54, p. 9 | Exceções vão ao revisor humano, que indica o canal oficial |

#### Classificação de cada item verificado (T)

A classificação vem da proposta, seção 3. O nome dos valores no contrato é decisão da #2.

| Situação do item | Significado | Gera pendência? |
|---|---|---|
| Apresentado e legível | Anexo existe e os campos necessários foram lidos | Não |
| Ausente no material | Não há anexo correspondente **no protótipo**; não significa que o documento não exista | Sim, como complemento solicitado |
| Ilegível | Anexo existe, mas o campo necessário não foi lido; campo fica **nulo** | Sim |
| Não aplicável | Condição não se aplica (por exemplo, optometria no Ensino Médio, RG do responsável para maior de idade) | Não; com justificativa |
| A confirmar | Regra condicional ou pendente; depende da escola ou de informação não disponível | Encaminhar à revisão |

> **Regra-guia (T, pesquisa 06, RN-G-13):** nenhuma verificação gera decisão negativa só com base em lacuna de informação. Na pesquisa 06, `NAO_ATENDIDO` não equivale a indeferimento.

### 6.2 Regras resumidas dos demais serviços (orientação geral)

| ID | Serviço | Regra | Classe | Fonte |
|---|---|---|---|---|
| RN-SED03-01 | SED03 | A rematrícula é **automática**: o secretário remaneja o estudante com vínculo ativo; a alocação definitiva depende do resultado final de 2026. Reprovados voltam à mesma série; casos de abandono ou desistência entram no processo de novos estudantes | O | F02, arts. 2º e 13, pp. 1 e 3 |
| RN-SED02-01 | SED02 | A transferência é pedida pelo responsável ou pelo estudante maior **na escola de origem**, com vaga no destino e compatibilidade de etapa, série e modalidade; a origem a providencia no SigEduca | O | F02, art. 14, p. 4 |
| RN-SED01-01 | SED01 | Novos estudantes: sem matrícula ativa para 2027 (de outras redes, transferidos de outros estados ou países, afastados por abandono ou desistência). Matrícula pelo Matrícula Web ou presencial, conforme a unidade | O | F02, arts. 15–16, p. 4 |
| RN-SED01-02 | SED01 | Lista de espera com ordem de prioridade legal; validade no ano letivo; convocação com prazo de 2 dias úteis para comparecer | O | F02, arts. 48–51, pp. 8–9 |
| RN-SED08-01 | SED08 | Idade mínima para ingresso em curso EJA: **15 anos completos** (Fundamental) e **18 anos completos** (Médio) | O | F11, art. 16, p. 6; F07, item 7.3, p. 17 (C — edição não confirmada) |
| RN-SED08-02 | SED08 | Ingresso em curso EJA ≠ exame certificador (ECEJA/ENCCEJA) | O | F11, art. 3º, IV, e art. 16, §§1º–2º; pesquisa 06, §4.8 |
| RN-SED09-01 | SED09 | Vedação de exigir documento de saúde para garantir AEE | O (citado na proposta) / P (original fora do pacote) | F12, art. 11, §7º — conferir texto (L07) |
| RN-SED04-01 | SED04 | Histórico: pedir na escola em que o estudante esteve matriculado; escola extinta tem rota própria; terceiros precisam de procuração | C (Carta sem edição) | F07, item 8.1, p. 48 |
| RN-SED06-01 | SED06 | Perguntar se a declaração é de matrícula, frequência ou conclusão antes de orientar | T | Pesquisa 06, RN-SED06-01; F13, art. 24, VII |
| RN-SED07-01 | SED07 | Escola localizada ≠ oferta ≠ vaga disponível; sempre informar a edição do dado | T | F10; pesquisa 05, §8.2 |

### 6.3 Regras transversais do projeto (acadêmicas e técnicas)

Origem: pesquisa 06, §6, e `projeto_final.pdf`.

| ID | Regra | Classe | Referência |
|---|---|---|---|
| RN-G-01 | Protocolo único vinculado ao solicitante; complemento mantém o protocolo | A | RF01 |
| RN-G-02 | Validar anexos, preservar originais, registrar erro sem derrubar o serviço | A | RF02 |
| RN-G-03 | Não inventar dados ausentes; preservar arquivo, página, linha ou trecho de origem | A | RF03 |
| RN-G-04 | Persistência e isolamento entre usuários; operação separada do acervo | A | RF04 |
| RN-G-05 | RAG só com fontes autorizadas e versionadas; fonte revogada (F06) fora das respostas correntes de 2027; conflito ou ausência vai à revisão | A | RF05; F02, art. 55 |
| RN-G-06 | Chat não comunica decisão não aprovada | A | RF06 |
| RN-G-07 | Indicadores calculados por código/SQL, nunca pelo modelo | A | RF07–RF08 |
| RN-G-08 | Revisão gerencial independente da individual | A | RF09–RF10 |
| RN-G-09 | Permissões, cálculos, transições de estado e liberação são controlados pela aplicação; o agente não recebe ferramenta de aprovação | A / T | RF11; proposta, seção 5 |
| RN-G-10 | Auditoria e retomada sem duplicar solicitações ou respostas | A | RF12 |
| RN-G-11 | Dados fictícios; minimizar envio a modelos externos; anexos são conteúdo não confiável (prompt injection) | A | `projeto_final.pdf`, seção 10 |
| RN-G-12 | Separar titular, solicitante e representação; verificar vínculo no backend | T | RF01/RF04 |
| RN-G-13 | Lacuna de informação nunca fundamenta decisão negativa | T | RF03/RF05 |

---

## 7. Mapa RF01–RF12

### 7.1 Requisitos, entregas e evidências

Os vínculos foram conferidos em `issues_todas.json`. “Principais” são as issues da tabela “Cobertura dos requisitos” do roteiro #34. “Relacionadas” são as demais issues que declaram o RF no campo **Requisitos** do próprio corpo ou que entregam parte da evidência. Transversais a todos os RF: QA01 #3 (gabaritos e matriz de aceite), UI08 #31 (jornadas completas), API11 #32 (aceite de produção na VPS) e DOC01 #33 (documentação). A infraestrutura (API02 #5, API03 #6, API04 #14) sustenta a reprodução, sem RF próprio.

| RF | Requisito (`projeto_final.pdf`) | Entrega planejada | Issues principais (#34) | Issues relacionadas | Evidência esperada |
|---|---|---|---|---|---|
| **RF01** | Recepção de solicitações em linguagem natural, anexos, protocolo único, data, categoria, situação, vínculo; complemento e consulta com controle de acesso (p. 4) | Login por perfil; formulário “Abrir solicitação”; “Minhas solicitações”; complemento no mesmo protocolo | API06 #8, UI02 #19, UI03 #20 | API01 #2, API05 #7, UI01 #9, IA07 #18 | Protocolo gerado só após persistência; duplo clique gera um único pedido; titular vê só os próprios protocolos; complemento mantém protocolo e histórico |
| **RF02** | Entrada nos **oito formatos**, com validação de formato, tamanho e integridade, preservação de originais e erro sem interromper o serviço (p. 4) | Upload com limites visíveis; leitores por formato (ver [7.3](#73-oito-formatos-de-entrada-rf02)) | API01 #2, API06 #8, DAT01 #10, IA02 #11, IA03 #12, UI02 #19 | — | Oito entradas fictícias processadas; arquivo corrompido seguido de arquivo válido sem derrubar a aplicação |
| **RF03** | Extração, OCR, transcrição, normalização, duplicidades, inconsistências e ausências, validação por esquema, origem preservada, sem inventar dados (p. 4) | Extratores com localizador (página, linha, célula, intervalo de áudio); campo ilegível fica nulo | API01 #2, API06 #8, DAT01 #10, IA02 #11, IA03 #12, UI02 #19 | IA07 #18, QA01 #3 | Comparação campo a campo com o gabarito; comprovante ilegível mantém endereço nulo |
| **RF04** | Persistência de solicitações, extrações, documentos, estados, decisões e histórico; operação separada do acervo; isolamento; recuperação após reinício (p. 4) | SQLAlchemy/SQLite e anexos privados por titular/protocolo; operação separada do acervo; volumes persistentes na VPS | API03 #6, API05 #7, IA04 #15, API10 #29 | API06 #8, UI03 #20 | Reinício e recriação de contêiner preservam protocolo, anexo e decisão; cidadão B não acessa A; backup restaurado em ambiente separado |
| **RF05** | RAG: fontes autorizadas, chunks, embeddings, índice vetorial com origem e versão, recuperação e geração fundamentada, atualização sem duplicação, bloqueio de fontes excluídas, revisão em conflito ou ausência (p. 4) | Ver [7.1.1](#711-detalhamento-de-rf05-rf11-e-rf12) | IA01 #4, IA04 #15, IA05 #16, IA10 #30 | UI04 #21 | Ver 7.1.1 |
| **RF06** | Chatbot que se identifica como assistente virtual, usa RAG e ferramentas autorizadas, não comunica decisão não aprovada (p. 5) | Chat com orientação geral e consulta de andamento por ferramenta restrita | IA07 #18, UI04 #21 | IA05 #16, IA10 #30 | Chat não revela minuta pendente; consulta de andamento não mostra dados de outro titular; orientação geral distinguida de resultado individual |
| **RF07** | Dashboard com **5 tabelas e 5 gráficos**, filtros (período, categoria, situação), indicadores mínimos e de domínio, cálculo por código/SQL com denominadores (p. 5) | Painel do gestor com cinco pares tabela/gráfico (ver [7.2](#72-cinco-tabelas-e-cinco-gráficos-rf07)) | API09 #25, UI06 #26 | — | Totais conferem com o gabarito analítico (QA01); distinção entre zero, ausência e falha |
| **RF08** | Minuta do relatório a partir dos indicadores calculados, com período, filtros, versão dos dados, sem números inventados nem causalidade, gerada sob demanda (p. 5) | Botão “Gerar minuta do relatório” sobre o recorte filtrado; workflow n8n da minuta | API09 #25, IA09 #27 | UI06 #26, UI07 #28 | Todo número da minuta tem correspondência no recorte congelado; recorte e versão salvos |
| **RF09** | Revisão humana da minuta gerencial: visualizar, editar, aprovar, reprovar, pedir correção, com identidade, data, justificativa e versão; reprovação bloqueia; **aprovação gerencial ≠ individual** (p. 5) | Fila de revisão gerencial **independente** | API07 #13, UI07 #28 | IA09 #27, UI05 #22 | Teste prova que aprovar o relatório não altera estados nem libera respostas individuais |
| **RF10** | Dicionário de resposta por solicitação, validado por esquema; revisão da versão individual; entrega só após aprovação; alteração posterior exige nova aprovação (p. 5) | Fila do revisor individual com anexo, campos, origem, fontes, pendências e minuta lado a lado; liberação por versão | API01 #2, API07 #13, IA07 #18, UI05 #22 | UI03 #20 | Titular recebe exatamente a versão aprovada e só os campos autorizados; versão desatualizada ou concorrente não sobrescreve decisão |
| **RF11** | Agente que coordena por ferramentas e fluxos, com PEAS, contratos, testes independentes; controles na aplicação (p. 6) | Ver [7.1.1](#711-detalhamento-de-rf05-rf11-e-rf12) | IA06 #17, IA07 #18, IA10 #30 | API01 #2 | Ver 7.1.1 |
| **RF12** | Auditoria (protocolo, etapas, ferramentas, fontes, modelos, versões de prompt, tempos, erros, decisões), limites de chamadas, timeout e tentativas, retomada sem duplicação (p. 6) | Ver [7.1.1](#711-detalhamento-de-rf05-rf11-e-rf12) | API05 #7, API08 #23, IA08 #24, API10 #29, IA10 #30 | API01 #2 | Ver 7.1.1 |

#### 7.1.1 Detalhamento de RF05, RF11 e RF12

Cada linha resume o que a issue entrega para o requisito, segundo os critérios de aceite em `issues_todas.json`.

| RF | Issue | Contribuição | Evidência prevista nos critérios de aceite |
|---|---|---|---|
| RF05 | IA01 #4 (Dev 2, F1) — catalogar e autorizar o acervo | Inventário reconciliado (ID, órgão, serviço, origem, datas, ano letivo, versão, vigência, hash, autorização); separa 2026/2027, histórico, pesquisas e anexos particulares; depende desta #1 | Curadoria permite revisar a autorização **antes** da indexação; lacunas (dataset de escolas, procedimentos pouco documentados) registradas |
| RF05 | IA04 #15 (Dev 2, F3) — índice ChromaDB | Chunks e embeddings com documento, versão, serviço, ciclo, página/seção e IDs estáveis; tamanho e sobreposição justificados | Reindexação idêntica não duplica; retirada de autorização exclui a fonte de novas buscas e caches, preservando o histórico; índice sobrevive a reinício e é reconstruível |
| RF05 | IA05 #16 (Dev 2, F3) — RAG com fontes e abstenção | Recuperação por serviço e ano; geração só sobre evidências; documento, versão e página/trecho na resposta | Ausência ou conflito gera limitação explícita e encaminhamento; sem navegação livre; testes de prompt injection e de fonte excluída |
| RF05 | IA10 #30 (Dev 2, F5) — avaliação e regressão | Bateria de perguntas respondíveis, ausentes, fora de escopo, ambíguas, com conflito e com ciclo incorreto | Comprova que anexos privados não alimentam o acervo comum; registra esperado × obtido, fontes, versão e custo medido ou “não medido” |
| RF11 | IA06 #17 (Dev 2, F3) — PEAS e ferramentas Python | Agente coordenador **no n8n** acionando ferramentas Python expostas pela API; PEAS com medidas verificáveis | Ferramentas tipadas, documentadas, com permissão, erro padronizado e testes independentes; **sem ferramenta de aprovação, liberação, alteração de permissões ou busca livre**; cálculos e estados ficam no código |
| RF11 | IA07 #18 (Dev 2, F3) — workflow n8n do atendimento | Webhook autenticado de pedido já registrado; seleção das ferramentas permitidas; orientação com fontes ou dicionário/minuta encaminhados à fila | Complementação conserva protocolo e cria nova versão; workflow exportado sem credenciais; teste com **dois caminhos de ferramentas** acionados por entradas distintas |
| RF11 | IA10 #30 (Dev 2, F5) | Regressão do agente e dos workflows | Comprova que o agente não aprova nem libera versões |
| RF11 | API01 #2 (Dev 3, F1) | Contratos versionados da API usados pelas ferramentas | Ver [seção 9](#9-decisões-de-contexto-para-os-contratos-da-2) |
| RF12 | API05 #7 (Dev 3, F2) — persistência e idempotência | Protocolo único; chave de reenvio por titular/operação; transações | Reenvio não duplica pedido nem entrega; mesmo arquivo em pedidos distintos não elimina pedidos legítimos |
| RF12 | API08 #23 (Dev 3, F4) — auditoria e retomada | Eventos com protocolo/relatório, execução, etapa, ferramenta, fonte, modelo, versão de prompt, duração, resultado/erro e decisões humanas; identificador comum entre API e n8n | Usuários não alteram a auditoria; falha preserva o último estado válido; retomada não repete efeitos, minutas ou entregas; logs sem segredos |
| RF12 | IA08 #24 (Dev 2, F4) — limites dos workflows n8n | Limites **configuráveis** de chamadas, duração e tentativas; repetição só em falhas transitórias definidas; registro de tokens/consumo disponível | Reenvio, timeout e falha após gravação não duplicam; retomada consulta decisão e versão persistidas, sem depender de execução n8n aberta |
| RF12 | API10 #29 (Dev 3, F5) — backup e restauração | Backup de banco, anexos, acervo autorizado e dados do n8n; segredos à parte | Restauração em ambiente separado abre protocolo com anexo, histórico e decisão corretos; fonte removida não reaparece pelo backup |
| RF12 | IA10 #30 (Dev 2, F5) | Testes de reinício, timeout, reenvio e complementação | Protocolo e versões mantidos; duração e custo registrados |

Valores iniciais sugeridos para os limites do RF12 (T, proposta, seção 6): até 6 chamadas de modelo por tarefa, timeout de 45 s por chamada e 1 nova tentativa só em falha transitória. Na IA08 #24, esses valores são **configuráveis** e funcionam como critério de parada do agente (ver Agentes 1, p. 6, na seção 8.1).

### 7.2 Cinco tabelas e cinco gráficos (RF07)

Convenções propostas (T, proposta, seção 7): fuso America/Cuiaba; período com início inclusivo e fim exclusivo; os três filtros aplicados a todas as visões; contagem de **protocolos distintos**, excluídos reenvios idempotentes; categoria não identificada em grupo próprio; denominador zero = “não calculável”.

| # | Tabela | Gráfico | Cálculo | Indicador mínimo coberto |
|---|---|---|---|---|
| 1 | Volume por dia | Linha | Protocolos distintos por dia de entrada, incluindo dias com zero | Quantidade de solicitações |
| 2 | Serviço × situação | Barras empilhadas | Contagem por categoria e situação na data de corte; percentual sobre o total da categoria | Distribuição por categoria e situação |
| 3 | Pendências por motivo | Barras horizontais | Protocolos com pendência aberta, por motivo; **taxa de pendência documental SED10** = SED10 com pendência documental aberta ÷ total SED10. Não somar motivos para obter pessoas | Pendências; **indicador de domínio** |
| 4 | Revisões individuais por decisão | Barras | Última decisão por protocolo no corte; taxa de aprovação = aprovados ÷ (aprovados + reprovados); correções e sem decisão em separado; **revisões gerenciais não entram** | Aprovações e reprovações |
| 5 | Tempo por serviço | Colunas de medianas | Duração total até a entrega (primeira entrega aprovada − entrada) e tempo ativo (soma dos intervalos “em processamento”), em horas: mediana, número de válidos e exclusões | Tempo de processamento |

Gabarito fictício para conferir as consultas (proposta, seção 7): quatro protocolos (A e B SED10, C SED04, D SED07); 1/2 SED10 com pendência; 2/3 de aprovação entre decisões binárias; mediana de 3 h até a entrega; mediana ativa de 0,375 h. Esses valores testam as consultas e **não descrevem a rede estadual**.

### 7.3 Oito formatos de entrada (RF02)

A responsabilidade segue o backlog (`issues_todas.json`): **texto em DAT01 #10** (Dev 3) e **DOCX em IA03 #12** (Dev 2). O plano da equipe, que previa outra divisão, não prevalece (L12). A tela de envio dos oito formatos é UI02 #19.

| Formato | Processamento exigido (`projeto_final.pdf`, p. 4) | Issue | Caso fictício mínimo |
|---|---|---|---|
| Texto digitado | Interpretação, classificação e extração | DAT01 #10 | Mensagem da cidadã A pedindo conferência |
| Áudio | Transcrição e extração | IA03 #12 | Áudio sintético com a mesma dúvida |
| PDF textual | Texto, campos e tabelas | IA02 #11 | Comprovante fictício gerado como PDF com texto |
| PDF digitalizado | OCR | IA02 #11 | **Comprovante de endereço ilegível** e versão legível |
| DOCX | Texto, tabelas e campos | IA03 #12 | Declaração fictícia em DOCX |
| JSON | Leitura e validação estrutural | DAT01 #10 | Dados cadastrais fictícios estruturados |
| XLSX | Dados tabulares | DAT01 #10 | Planilha fictícia de documentos apresentados |
| CSV | Leitura, validação e registros | DAT01 #10 | Lote fictício de solicitações para o painel |

Todos os arquivos levam a marca “DADO FICTÍCIO — SEM VALIDADE” e não reproduzem assinatura ou carimbo oficial (`LEIA_ME.md`, §04). Os gabaritos ficam separados, sem indexação e sem envio ao agente.

### 7.4 Revisões independentes

| Aspecto | Revisão individual (RF10) | Revisão gerencial (RF09) |
|---|---|---|
| Objeto | Versão da resposta de **um protocolo** | Versão da minuta de **um recorte agregado** |
| Perfil | Revisor individual (simulado) | Gestor/revisor gerencial (simulado) |
| Vê | Anexo, campos extraídos, origem, fontes, pendências, minuta | Minuta, gráficos, indicadores e fontes do mesmo recorte e versão |
| Decide | Editar, aprovar, reprovar, pedir correção | Editar, aprovar, reprovar, pedir correção |
| Efeito da aprovação | Libera **somente** aquela versão ao titular | Publica **somente** aquele relatório ao gestor |
| Não pode | Afetar relatório | Alterar estado ou liberar qualquer resposta individual |
| Issues | UI05 #22 | UI07 #28 |

### 7.5 Entregáveis (`projeto_final.pdf`, seção 11)

| Entregável | Onde será produzido |
|---|---|
| Ficha do contexto e regras de negócio | **Este documento (#1)**; consolidação em DOC01 #33 |
| Dados fictícios e gabaritos | QA01 #3 |
| Esquemas de dados | API01 #2 |
| Acervo e instruções de indexação | IA01 #4 (curadoria), IA04 #15 (índice) |
| Arquitetura e agente (PEAS) | IA06 #17 (PEAS, ferramentas); consolidação em DOC01 #33 |
| Matriz de testes e evidências | QA01 #3, IA10 #30, UI08 #31, API11 #32 |
| Exemplos de dashboard, minutas, decisões e respostas | UI06 #26, UI07 #28, UI08 #31 |
| Logs e relatório técnico (limitações, custos, riscos) | API08 #23, IA08 #24 (logs); DOC01 #33 (relatório) |
| Código, README, dependências | Todas; README final em DOC01 #33 |

---

## 8. Tecnologias, aulas e escolhas da equipe

### 8.1 Tecnologias e referências às aulas

O enunciado permite outras tecnologias e **não exige** provedor, modelo, n8n ou integração com o SigEduca (proposta, seção 2). A coluna “Situação da referência” separa o que a equipe já conferiu no material da aula do que só aparece citado nas issues.

| Tecnologia / técnica | Uso previsto | Onde aparece no projeto | Referência às aulas | Situação da referência |
|---|---|---|---|---|
| Agente com quadro **PEAS** e **critério de parada** | RF11 (especificação do agente); RF12 (limites de chamadas, tempo e tentativas) | `projeto_final.pdf`, RF11–RF12; IA06 #17; IA08 #24 | **Agentes 1, pp. 3 e 6** | **Conferida** |
| **Streamlit** | Interface do cidadão, do revisor e do gestor | Proposta, seção 5; UI01 #9; API03 #6 | **IA Generativa 13, p. 3** | **Conferida** |
| **PyMuPDF** | Extração de texto de PDF textual (RF02/RF03) | IA02 #11 | **IA Generativa 13, p. 3** | **Conferida** |
| **ChromaDB** | Índice vetorial persistente do RAG (RF05) | IA04 #15; API03 #6 | **IA Generativa 13, p. 3** | **Conferida** |
| **n8n** | Agente coordenador e workflows de atendimento, complementação e minuta gerencial | Roteiro #34; IA06 #17, IA07 #18, IA08 #24, IA09 #27, UI04 #21 | **Desafio 02 de Agentes, pp. 1 e 3** | **Conferida** |
| **Engenharia de prompts** (prompt estruturado com critérios de sucesso, few-shot, delimitadores, conteúdo não confiável, temperatura) | Minutas individual e gerencial, chat, classificação e extração | `projeto_final.pdf`, RF03, RF06, RF08, RF10 e seção 10 | **IA Generativa, Aula 03 — Engenharia de Prompts, seções 1.1, 2, 3.3, 4.2, 4.5, 5, 6.1, 6.3 e 9** | **Conferida**; vínculos detalhados em 8.1.1 |
| **FastAPI** | API com as regras de estado, permissão e liberação | API03 #6 | **Python 17 — Integração Final, seção 3 e Mini-lab, Passo 4**; Desafio 02 de Python, documentação, p. 5 (RF15) | **Conferida**; ver 8.1.2 |
| **SQLite** | Banco de dados do protótipo (RF04) | API05 #7; proposta, seção 5 | **Python 11, seções 1 e 2 (2.1–2.5); `main_sqlite.py`** | **Conferida**; ver 8.1.2 |
| **SQLAlchemy** | ORM da persistência operacional (RF04) | API05 #7; proposta, seção 5 | **Python 11, seções 3 (3.1–3.6) e 4; Mini-lab `historico.py`; `main_sqlalchemy.py`** | **Conferida**; ver 8.1.2 |
| **OCR** | Leitura de imagem e PDF escaneado (RF02/RF03) | IA02 #11 | **IA Generativa 06, seções 2.5, 3 (3.1–3.5) e 5; `exemplo03.py`**. Complementar: Python 14, seções 1–4 | **Conferida**; ver 8.1.2 |
| **Transcrição de áudio** | Áudio enviado pelo cidadão (RF02/RF03) | IA03 #12 | **IA Generativa 05, seções 2 e 3 (3.1–3.4); `exemplo01.py` e `exemplo03.py`** | **Conferida**; ver 8.1.2 |
| Leitor de DOCX | RF02/RF03 | IA03 #12 | O roteiro #34 pede reconciliar a biblioteca com os materiais, sem atribuí-la às aulas | **Pendente**; a escolha cabe à IA03 |
| **Pydantic** | Validação de esquema do dicionário | Proposta, seção 5 | **IA Generativa 08, seção 5 (5.1–5.3) e Mini LAB; `exemplo03.py`–`exemplo05.py`; apresentação, slide 20**. Também em Python 17, seção 3 | **Conferida**; ver 8.1.2 |
| **Docker / Compose** | Execução reproduzível e publicação na VPS | API03 #6; plano da equipe, p. 2 | **Engenharia de Dados, Dia 9, pp. 5–6 (1.5.1–1.5.3)**; Dia 22, seção 5 e slides 35–38 | **Conferida** para Docker/Compose como ferramenta de ambiente; a publicação na VPS continua escolha da equipe (8.2) |
| **Dashboards** | RF07 | API09 #25, UI06 #26 | **Engenharia de Dados, Dia 11, pp. 2–6 (3.1–3.3)**; Dia 9, p. 5 (1.4.2) | **Conferida** para KPIs e desenho de dashboard; a aula usa Apache Superset, e o painel do projeto usa Streamlit (IA Generativa 13) |

#### 8.1.1 IA Generativa, Aula 03 — vínculos com a CTX01

**Material conferido:** `05-aulas/ia-generativa-03/Aula3/Aula-03-Engenharia-de-Prompts.docx` e `exemplos/exemplo01.py`–`exemplo04.py`.

**Título e módulo:** o cabeçalho do documento traz “FIC DEV IA – IA Generativa | Aula 03: Engenharia de Prompts”. O título no corpo é “Aula 03 - Engenharia de Prompts”. O cabeçalho dos quatro exemplos diz “Módulo: IA Generativa | Curso: Formação em IA – UNEMAT/RISC”. Os metadados internos do DOCX (propriedade *Título*) dizem “Engenharia de Dados na Prática: Do Zero ao Armazenamento Vetorial”; parecem herdados de outro arquivo e não correspondem ao conteúdo.

**Localização:** o DOCX não tem quebras de página registradas. O rodapé indica “Página X de 10”, mas a página real depende da renderização. Por isso as citações usam as **seções numeradas da apostila**.

| Conceito da aula | Seção | Aplicação na CTX01 | Onde está no documento |
|---|---|---|---|
| Contexto omitido vira lacuna ou invenção: “cada dado omitido é um convite à invenção” | 1.1 e 2.2 | Fundamenta não inventar dados ausentes: campo ilegível fica nulo; a minuta só usa dados verificados do dicionário | RN-G-03; seção 5.3, passo 2; D07 |
| Anatomia do prompt em seis blocos: persona, contexto, tarefa, formato, exemplos e **critérios de sucesso** | 2 (2.1–2.6) | Estrutura proposta para os prompts das minutas individual e gerencial. O exemplo de resposta aprovada (5.4) pode servir de exemplo; critérios como “nenhuma afirmação de fato além do contexto” | Seções 5.4 e 7.1 (RF08, RF10) |
| JSON como formato de saída para consumo por outro sistema (aprofundado na Aula 08, segundo a própria apostila) | 3.3 | Saída estruturada do dicionário de resposta validado por esquema | D06, D07 e D11 (seção 9) |
| Few-shot para classificar documentos por tipo, com exemplos de formato consistente | 4.2 | Classificação da categoria (SED01–SED10) e do tipo de documento anexado | RF03; D01 |
| Decomposição em etapas e verificação da própria saída; “a técnica não dispensa a revisão do servidor” | 4.5 | Fluxo por etapas (extração → verificações → minuta). A autoverificação do modelo **não substitui** a revisão humana | Seção 4 (natureza 3); seção 5.3 |
| Delimitadores e **conteúdo não confiável**: PDF enviado por terceiro é dado, nunca instrução; prompt injection é o risco LLM01 da OWASP | 5 | Anexos dos cidadãos são isolados e tratados como conteúdo não confiável | RN-G-11; LIM-08; RF05 (IA05 #16) |
| Temperatura por tipo de tarefa: extração e classificação 0,0–0,2; documentos oficiais e respostas factuais 0,3–0,5. Modelos de raciocínio podem recusar `temperature` | 6.1 e 6.3 | Parâmetros iniciais sugeridos (T) para extração e minutas, registrados na auditoria (modelo e configuração) | RF12 (API08 #23, IA08 #24) |
| “Se algum item não constar, escreva ‘não localizado’ em vez de estimar” | 9 (Análise de edital) | Mesmo princípio dos resultados “ausente no material” e “a confirmar” e da abstenção do RAG | Seção 6.1 (classificação dos itens); IA05 #16 |

**Fora do alcance da Aula 03:** a apostila não trata de RAG, índice vetorial, Streamlit, n8n nem PEAS. Esses vínculos continuam nas referências já conferidas: IA Generativa 13, Agentes 1 e Desafio 02 de Agentes. As seções 7.1–7.3 tratam de instruções para **agentes de codificação** (critério de verificação, AGENTS.md/CLAUDE.md). Elas servem ao fluxo de desenvolvimento da equipe e não ao produto, por isso não fundamentam o agente do RF11.

#### 8.1.2 Referências conferidas em 11/12/2026

**Material consultado:** pasta de aulas do curso, organizada por módulo (`Python/`, `IA_Generativa/`, `Engenharia de Dados/`), com um arquivo `.zip` por aula. O caminho abaixo é o do arquivo dentro do `.zip`.

**Localização:** os DOCX não têm quebras de página registradas. Por isso, como em 8.1.1, as citações usam as **seções numeradas da apostila**. Os PDFs são citados por página e as apresentações (PPTX), por slide.

| Tecnologia | Módulo e aula | Arquivo | Localizador | O que a aula comprova |
|---|---|---|---|---|
| SQLite | Python, Aula 11 — Persistência: SQLite + SQL + SQLAlchemy | `11/Aula11_Persistencia_SQLite_SQLAlchemy.docx`; `11/main_sqlite.py` | Seção 1 (“Por que SQLite?”); seção 2, 2.1–2.5 (conexão, `CREATE TABLE`, `INSERT`, `SELECT`, `UPDATE`/`DELETE` com o módulo `sqlite3`); parâmetros ligados (`?`) contra SQL Injection | Banco embutido em arquivo `.db`, CRUD em SQL puro |
| SQLAlchemy | Python, Aula 11 (mesma aula) | `11/Aula11_Persistencia_SQLite_SQLAlchemy.docx`; `11/main_sqlalchemy.py` | Seção 3, 3.1–3.6 (Engine, Base declarativa, Session, modelos e CRUD); seção 4 (`sqlite3` × SQLAlchemy); Mini-lab “Cadastrar Documentos Processados e Consultar Histórico” (`historico.py`) | ORM sobre SQLite; o mini-lab registra documentos processados com estado, perto do uso no RF04 |
| FastAPI | Python, Aula 17 — Integração Final: OpenAI API + LangChain + Streamlit + FastAPI + Git | `17/Aula17_Python_Integracao_Final.docx` | Seção 3 (“FastAPI: O Endpoint /ask”: `FastAPI`, `HTTPException`, CORS, modelos Pydantic, `uvicorn`, documentação em `/docs`); Mini-lab, Passo 4 (“Implementar o Backend FastAPI”) e Passo 5 (Streamlit consumindo a API) | Backend FastAPI com frontend Streamlit, a mesma divisão do projeto |
| FastAPI | Python, Desafio 02 | `desafio2/documentação_desafio_02_python.docx.pdf`; `desafio2/desafio_02_python.docx.pdf` | Documentação: p. 2 (item 7, “Disponibilizar a consulta por FastAPI e Streamlit”) e p. 5 (RF15 — FastAPI); enunciado: p. 3 | FastAPI exigido em atividade avaliativa do módulo |
| Transcrição de áudio | IA Generativa, Aula 05 — Modelos de Áudio e Voz Sintética | `Aula5/Aula-05-Modelos-Audio-Voz.docx`; `Aula5/exemplos/exemplo01.py` (transcrição de reunião) e `exemplo03.py` (comparação entre modelos) | Seção 2 (Speech-to-Text e medida de qualidade); seção 3, 3.1–3.4 (modelos de transcrição, primeira transcrição, `verbose_json`, comparação medida). A seção 3.2 registra o limite de 25 MB e os formatos aceitos (mp3, mp4, mpeg, mpga, m4a, wav, webm) | Transcrição por API com idioma fixo em `pt`; serve de base para o formato de áudio do RF02 |
| OCR | IA Generativa, Aula 06 — Modelos Multimodais: Visão e OCR | `Aula6/Aula-06-Modelos-Multimodais-Visao-OCR.docx`; `Aula6/exemplos/exemplo03.py` (Tesseract × modelo multimodal) e `exemplo05.py` (pipeline de digitalização com controle de custo) | Seção 2.5 (PDF enviado diretamente); seção 3, 3.1–3.5 (três rotas de OCR: clássico, especializado e multimodal; experimento e custo); seção 5, 5.1–5.5 (alucinação em campos numéricos, normalização silenciosa, prompt de transcrição fiel, amostragem e validação) | OCR de imagem e PDF escaneado e os riscos que justificam a revisão humana |
| OCR (complementar) | Python, Aula 14 — OCR + NLP clássico | `14/Aula14_Python_OCR_NLP.docx` | Seções 1–4 (OCR, instalação, pré-processamento, OCR em PDFs escaneados); Mini-lab (`ocr_engine.py`) | Rota local com Tesseract, sem depender de API |
| Pydantic | IA Generativa, Aula 08 — Extração de Informações e Saída Estruturada | `Aula8/Aula-08-Extracao-Saida-Estruturada.docx`; `Aula8/Aula 08 — Extração de Informações e Saída Estruturada.pptx`; `Aula8/exemplos/exemplo03.py`–`exemplo05.py` | Seção 5, 5.1–5.3 (esquema como contrato, chamada com `parse`, regras do esquema estrito); seção 7 (validação de negócio: “o esquema garante a forma, não a verdade”); Mini LAB (classe Pydantic com `Literal`, `Optional` e lista de subobjetos); slide 20 (“Pydantic · o mesmo contrato para as duas APIs”) | Esquema Pydantic para a saída do modelo e regras de negócio em código; base do dicionário validado (D06, D07, D11) |
| Pydantic | Python, Aula 17 | `17/Aula17_Python_Integracao_Final.docx` | Seção 3 (modelos de dados do endpoint com `BaseModel` e `Field`) | Validação da entrada e saída da API |
| Docker / Compose | Engenharia de Dados, Dia 9 — Conceitos e Técnicas de Visualização de Dados | `Dia 9/Conceitos e Técnicas de Visualização de Dados.pdf` e a apresentação `FIC_DEV_IA_–_Engenharia_de_Dados_Aula_16_(Visualização_de_Dados).pptx` | PDF pp. 5–6: 1.5.1 (pré-requisitos: Docker e Docker Compose), 1.5.2 (`docker-compose-db.yml` com PostgreSQL), 1.5.3 (Superset via `docker-compose-non-dev.yml`); slides 10–12 | Subir serviços com Compose e conectar contêineres |
| Docker / Compose | Engenharia de Dados, Dia 22 — Metadados e Governança | `Dia 22/Metadados_Governanca.docx` e a apresentação `…_Aula_16_(Metadados_Governanca.pptx` | DOCX seção 5 (“Instalação com Docker”); slides 35–38 (`docker compose up -d`, `logs`, `ps`) | Ambiente com vários serviços em contêineres e verificação de saúde |
| Dashboards | Engenharia de Dados, Dia 11 — KPIs, Métricas e Design de Dashboards Orientados a Decisão | `Dia 11 - Aula/KPIs, Métricas e Design de Dashboards Orientados a Decisão.pdf` | p. 2–3: 3.1 (métricas e KPIs); pp. 3–4: 3.2 (princípios de design e layout, “regra de ouro”); pp. 4–6: 3.3 (dashboard no Apache Superset com KPIs, gráficos e filtros) | Escolha de KPIs, hierarquia visual e filtros; base dos cinco pares tabela/gráfico do RF07 (7.2) |
| Dashboards | Engenharia de Dados, Dia 9 | `Dia 9/Conceitos e Técnicas de Visualização de Dados.pdf` | p. 4 (1.3, processo de visualização); p. 5 (1.4.2, Charts e Dashboards no Superset) | Processo de construção da visualização |

**Observações sobre os materiais:**

- **IA Generativa 08 não trata de OCR nem de áudio.** UI02 cita as Aulas 5, 6 e 8 juntas para essas técnicas, mas a Aula 08 fundamenta a extração estruturada e o Pydantic. OCR vem da Aula 06 e transcrição, da Aula 05.
- **Python 11 comprova SQLite e SQLAlchemy separadamente:** a seção 2 usa só o módulo `sqlite3`; a seção 3 e o mini-lab usam SQLAlchemy sobre SQLite.
- **Numeração das aulas de Engenharia de Dados:** os nomes das apresentações e os cabeçalhos dos PDFs não batem com a pasta (o PDF do Dia 9 traz “Aula 16” no cabeçalho e “Aula 9” no corpo; várias apresentações se chamam `…_Aula_16_(…)`). Por isso as citações usam o nome da pasta (“Dia N”) e o nome do arquivo.
- **Numeração das seções nos exemplos de IA Generativa 06:** o cabeçalho de alguns exemplos cita seções deslocadas em relação à apostila (por exemplo, `exemplo03.py` indica “Seção 4 – As Três Rotas do OCR”, que é a seção 3 do DOCX). As citações seguem a apostila.
- **Docker/Compose e dashboards nas aulas de Dados** sobem PostgreSQL, Apache Superset e OpenMetadata. A aula comprova a técnica, não a arquitetura do projeto: a publicação na VPS é escolha da equipe (8.2), e o painel do RF07 usa Streamlit.
- **Leitor de DOCX:** não foi atribuído a nenhuma aula. A escolha da biblioteca cabe à IA03 #12 (L12).

### 8.2 Escolhas explícitas da equipe (não exigidas pelo enunciado)

O roteiro #34 registra que “Git/CI-CD têm base no curso; GitHub Issues/Actions e VPS são escolhas explícitas da equipe”.

| Escolha | Finalidade | Classe | Issues |
|---|---|---|---|
| **GitHub Issues** | Backlog de 33 tarefas por fase (F1–F5) e frente (Dev 1/2/3), com critérios de aceite, dependências e PR vinculado por issue | T — escolha da equipe | Roteiro #34 |
| **GitHub Actions** | **CI:** testes, estilo e validação dos JSON de workflows n8n a cada PR, sem chaves de IA. **CD:** publicar só a `main` com CI aprovado, com versão rastreável e retorno à versão anterior | T — escolha da equipe | API02 #5 (CI), API04 #14 (CD) |
| **VPS** | Produção acadêmica com HTTPS, `/health`, Streamlit, FastAPI e n8n em rede interna, volumes persistentes, backup/restauração e aceite final | T — escolha da equipe | API03 #6, API10 #29, API11 #32 |

O enunciado pede “configuração reproduzível” e “README com instalação e execução” (`projeto_final.pdf`, seções 10–11), mas não exige CI/CD nem VPS. Essas três escolhas são da equipe e não devem ser apresentadas como requisito do curso.

---

## 9. Decisões de contexto para os contratos da #2

A issue API01 #2 (contratos versionados da API) depende das decisões abaixo, tiradas deste documento. **Status:** proposta para validação pela equipe na revisão do PR.

| ID | Decisão | Proposta | Base |
|---|---|---|---|
| D01 | Enumeração de `categoria` | `SED01`…`SED10` + `NAO_CLASSIFICADA` (grupo próprio no painel) | `seduc_situacao_problema.pdf`; proposta, seção 7 |
| D02 | Enumeração de `situacao` | `recebida`, `em_processamento`, `aguardando_complementacao`, `aguardando_revisao`, `aprovada`, `reprovada`, `em_correcao`, `respondida`, `erro_processamento` | `projeto_final.pdf`, seção 9 |
| D03 | Transições permitidas | Conforme o diagrama da [seção 5.3](#53-jornada-da-demonstração-e-estados); cada transição exige perfil e estado de origem válidos e gera evento imutável | Proposta, seção 5; pesquisa 07, §8.2 |
| D04 | Resultado de verificação documental | Cinco valores da [seção 6.1](#classificação-de-cada-item-verificado-t): apresentado e legível, ausente no material, ilegível, não aplicável, a confirmar. Nomes técnicos a definir na #2 | Proposta, seção 3 |
| D05 | `ano_letivo` obrigatório para SED01–SED03 e SED10 | Inteiro; regras e fontes filtradas por ano letivo; 2027 é o único ciclo ativo no MVP | F02, art. 1º; RN-G-05 |
| D06 | Estrutura de `fontes[]` | `{id, titulo, versao, localizador (artigo/página/item), url, data_acesso}`; orientação sem fonte e localizador não é liberada | Proposta, seção 5 |
| D07 | Origem dos dados extraídos | Cada valor leva `{anexo_id, pagina/linha/celula/intervalo}`; campo ilegível = `null` | RF03; proposta, seção 4 |
| D08 | Identidade e representação | Separar `titular_id`, `solicitante_id` e `vinculo` (estudante maior / responsável legal / representante com documento) | F02, art. 3º; RN-G-12 |
| D09 | Perfis | `cidadao`, `revisor_individual`, `gestor`, `curador`; o agente não tem perfil de aprovação | Proposta, seções 1 e 5 |
| D10 | Projeção pública da resposta | Só `protocolo`, situação pública, texto liberado da versão aprovada e referências públicas | `projeto_final.pdf`, seção 9; proposta, seção 5 |
| D11 | Versão e revisão | `versao` inteiro positivo por artefato; `revisao` nula até decisão; depois `{decisao, revisor_id, instante, justificativa, versao}`; aprovação e publicação consultam a mesma versão em transação | Proposta, seção 5 |
| D12 | Idempotência | Chave de reenvio por titular; mesmo arquivo em dois pedidos não torna os pedidos idênticos | Proposta, seção 5 |
| D13 | Formato do protocolo | Prefixo de laboratório (ex.: `LAB-EDU-0001`), sem semelhança com numeração oficial | Proposta, seção 5 |
| D14 | Fuso e corte temporal | America/Cuiaba; intervalos [início, fim) | Proposta, seção 7 |
| D15 | Status de fonte no acervo | `PENDENTE_VALIDACAO`, `APROVADO`, `HISTORICO`, `RESTRITO/EXCLUIDO`; F06 = `HISTORICO` | Pesquisa 04, §9.3 |

---

## 10. Lacunas, divergências e pendências de confirmação

As lacunas ficam visíveis e **não** viram requisito imposto ao cidadão. Enquanto não forem resolvidas, as regras correspondentes ficam desativadas para decisão automática (pesquisa 06, §9).

| ID | Lacuna ou divergência | Impacto | Tratamento até a confirmação | Quem confirma |
|---|---|---|---|---|
| L01 | **Conflito no enunciado:** a situação-problema fala em “serviços previdenciários” e inclui servidores, aposentados, pensionistas e contribuintes, mas os dez exemplos são escolares | Escopo e público | Adotar o catálogo educacional; indicar o MTPrev sem analisar benefícios (LIM-10) | Professor |
| L02 | **Composição da equipe:** o curso prevê quatro estudantes; o planejamento usa três frentes (Dev 1/2/3) | Distribuição de carga | Manter a divisão em três frentes, sem retirar requisitos | Professor |
| L03 | A pesquisa 06 registrou que o inteiro teor da Portaria 663/2026 estava inacessível; o PDF agora está no pacote (F02) | Resolvida em parte | Este documento usa o texto do PDF; conferir eventuais retificações posteriores a 13/08/2026 | Equipe (Dev 2, curadoria) |
| L04 | **Prorrogação da solicitação até 23/10/2026** aparece só em comunicado (F03/F04); a portaria diz 16/10 e **não foi localizado ato formal de prorrogação** | Calendário | Classe C; manter o texto original da portaria no acervo e registrar o comunicado como atualização operacional | Equipe |
| L05 | **CadÚnico** aparece como documento possível só em comunicado (F04, p. 2); não consta do art. 5º | Lista documental | Não exigir; citar só como possível complemento indicado pela escola | Equipe |
| L06 | Para a avaliação oftalmológica/optometria, F02 (art. 5º, §1º, p. 2) cita a Lei nº 11.851/2022, enquanto a Carta (F07, p. 17) cita a Lei 10.739/2018 e limita a exigência a menores de 18 anos. A extração com layout da p. 2 sai sobreposta; a extração bruta confirma o texto da portaria | Citação | Usar a portaria (ciclo 2027); tratar a Carta como histórica; na curadoria, extrair essa página sem layout | Equipe (Dev 2) |
| L07 | F08, F12, F13 e F14 (RN 018/2025, Decreto 12.686/2025, LDB, LGPD) estão no inventário, mas **não no pacote de PDFs** | Fundamentação de SED04–06, SED09 e LGPD | Obter os originais antes de indexar; até lá, regras derivadas ficam como P | Equipe (Dev 2, curadoria) |
| L08 | **URLs do inventário** de F01, F03 e F04 apontam para domínios de outros órgãos (`pm.mt.gov.br`, `detran.mt.gov.br`, `sefaz.mt.gov.br`). As pesquisas usam `www3.seduc.mt.gov.br`. O mesmo ocorre com F09 (`cee.mt.gov.br` × portal SEDUC) | Rastreabilidade | Confirmar a URL canônica antes de registrar a fonte como `APROVADO` | Equipe (curadoria) |
| L09 | **Carta de Serviços (F07)** sem edição identificada, com referências a 2021/2022 e contatos antigos (por exemplo, NAEC) | SED04, SED08 | Classe C; não usar prazos e contatos como atuais | Equipe |
| L10 | Critérios de “comprovante de endereço atualizado”, consequências da ausência de vacinação e dos termos de ciência, e exceções documentais **não estão definidos** na portaria | SED10 | Marcar “a confirmar” e encaminhar à revisão; nunca gerar pendência bloqueante | Instituição (não disponível); revisor no protótipo |
| L11 | **Referências às aulas.** Conferidas: Agentes 1 (pp. 3 e 6), IA Generativa 13 (p. 3), Desafio 02 de Agentes (pp. 1 e 3) e **IA Generativa, Aula 03 — Engenharia de Prompts** (seções 1.1, 2, 3.3, 4.2, 4.5, 5, 6.1, 6.3 e 9; ver 8.1.1). ~~IA Generativa 3 a confirmar~~ **resolvido** pela leitura do material: o título e o módulo constam do cabeçalho do DOCX e dos exemplos. **Conferidas em 11/12/2026 (ver 8.1.2):** Python 11 (SQLite, seções 1–2; SQLAlchemy, seções 3–4 e mini-lab), Python 17 (FastAPI e Pydantic, seção 3 e Mini-lab, Passo 4), Desafio 02 de Python (FastAPI, p. 5), IA Generativa 05 (transcrição, seções 2–3), IA Generativa 06 (OCR, seções 2.5, 3 e 5), IA Generativa 08 (Pydantic, seção 5 e slide 20), Engenharia de Dados Dia 9 (Docker/Compose, pp. 5–6) e Dia 11 (dashboards, pp. 2–6). A Aula 08 **não** trata de OCR nem de áudio, ao contrário do que UI02 sugere. **Continua pendente:** o leitor de DOCX, sem referência às aulas; a escolha cabe à IA03 #12 | Critério de aceite 4 | Não atribuir à Aula 03 tecnologias que ela não trata (RAG, ChromaDB, Streamlit, n8n, PEAS). Não atribuir às aulas de Dados a publicação na VPS nem a ferramenta do painel (Superset ≠ Streamlit). Escolher o leitor de DOCX em IA03 sem atribuí-lo às aulas | Equipe; leitor de DOCX: Dev 2 (IA03) |
| L12 | **Responsabilidade por formato:** o plano da equipe atribuía texto digitado e DOCX à Pessoa 1. O backlog define **texto em DAT01 #10** (Dev 3) e **DOCX em IA03 #12** (Dev 2), e esta é a divisão adotada. A biblioteca de leitura de DOCX ainda não foi escolhida (roteiro #34) | Planejamento | Seguir o backlog; escolher o leitor de DOCX em IA03 sem atribuí-lo às aulas | Equipe (Dev 2) |
| L13 | ~~Vínculos RF × issues das frentes Dev 2/3 ausentes~~ **Resolvida:** as 33 issues de `issues_todas.json` estão vinculadas na [seção 7.1](#71-requisitos-entregas-e-evidências), conforme o roteiro #34 e o campo “Requisitos” de cada issue | — | Atualizar a seção 7.1 se o backlog mudar | Equipe |
| L14 | O escopo de CI/CD está nos critérios de API02 #5 e API04 #14. Os requisitos da VPS (HTTPS, `/health`, volumes) estão em API03 #6. **Ainda não estão registrados** o provedor, os recursos da VPS nem a política de proteção de branch, que depende de permissão no repositório | Entrega | Registrar em API03 #6 e API02 #5 | Equipe (Dev 3) |
| L15 | A issue #1 foi conferida em `issue-01-ctx01.md`, `issues_dev1_referencia.txt` e `issues_todas.json`, que são exportações locais | Fonte da issue | Conferir com a issue no GitHub antes do merge | Equipe |
| L16 | Base estruturada de escolas e oferta (SED07) não adquirida; nenhuma API confirmada | SED07 | Orientar pelo canal oficial; consulta estruturada só após obter e validar a exportação do Catálogo Inep (F10) | Equipe (Dev 3) |
| L17 | A Resolução CNE/CEB 3/2025 (F11) foi alterada pela Res. 6/2025 e teve o art. 6º, III, revogado pela Res. CNE/CP 2/2026 | SED08 | Usar só o art. 16 (não afetado pelas notas); registrar as alterações nos metadados | Equipe (curadoria) |

---

## 11. Fontes

### 11.1 Fontes oficiais (identificadores do inventário)

Data de acesso registrada: **09/12/2026**. “Pacote” indica se o original está em `03-pesquisa-seduc/01_fontes_publicas/`.

| ID | Fonte | Órgão | Data / versão | Pacote | Uso neste documento |
|---|---|---|---|---|---|
| F01 | Organograma da SEDUC (Decretos 2.236/2026 e 653/2023) | SEDUC-MT | Portal: ambos vigentes em 2026 | Não | Órgão e estrutura (via pesquisa 01) |
| **F02** | **Portaria nº 663/2026/GS/SEDUC/MT** — matrícula e rematrícula 2027 | SEDUC-MT / IOMAT | Ato 11/08/2026; DO nº 29.294 de 13/08/2026 | **Sim** (`candidatas_RAG/F02_…pdf`, 10 p.) | Base principal do SED10, calendário e competências |
| F03 | Seduc estende até 23 de outubro o período de solicitação de vagas | SEDUC-MT | Comunicado 16/10/2026 | Recorte PDF | Prorrogação (C) |
| F04 | Rede estadual tem vagas para 2027; Seduc orienta famílias que perderam prazo | SEDUC-MT | Notícia 27/10/2026 | **Sim** (`candidatas_RAG/F04_…pdf`, 2 p.) | Pós-prazo, documentos, 0800 |
| F05 | Matrícula Web | SEDUC-MT | Dinâmica, interface 2027 | Não | Canal oficial |
| F06 | Portaria nº 755/2025/GS/SEDUC/MT — ano letivo 2026 | SEDUC-MT | 15/09/2025; **revogada** pelo art. 55 de F02 | **Sim** (`historico/F06_…pdf`) | Somente histórico e teste de exclusão |
| F07 | Carta de Serviços ao Usuário | SEDUC-MT | Edição não identificada | **Sim** (`candidatas_RAG/F07_…pdf`, 55 p.) | Itens 7.3 (p. 17) e 8.1 (p. 48), classe C |
| F08 | Resolução Normativa nº 018/2025/CEE-MT | CEE-MT | Data no DO a conferir | Não | SED04–SED05 |
| F09 | Legislação do CEE-MT (índice) | CEE-MT | Atualização contínua | Não | Revogação da RN 249/2007 |
| F10 | Catálogo de Escolas — Inep (apresentação) | Inep | Página atualizada em 15/07/2026 | **Sim** (`referencia_de_base/F10_…pdf`) | SED07; dados não extraídos |
| F11 | Resolução CNE/CEB nº 3/2025 — Diretrizes EJA | CNE/MEC | 08/04/2025; alterada pela Res. 6/2025 | **Sim** (`candidatas_RAG/F11_…pdf`, 7 p.) | Art. 16, p. 6 |
| F12 | Decreto nº 12.686/2025 | Presidência da República | 20/10/2025 | Não | SED09, art. 11, §7º (P) |
| F13 | Lei nº 9.394/1996 (LDB) | Presidência da República | Texto compilado | Não | SED06, art. 24, VII |
| F14 | Lei nº 13.709/2018 (LGPD) | Presidência da República | Texto compilado | Não | Minimização e menores |
| F15 | Nova Previdência de MT — MTPrev | MTPrev | Arquivo de 11/09/2024 | Não | Fora do escopo; só encaminhamento |

### 11.2 Materiais acadêmicos e de pesquisa

| Material | Caminho (pasta de materiais) | Uso |
|---|---|---|
| Requisitos gerais (`projeto_final.pdf`) | `01-enunciado/` | Ficha (seção 3), RF01–RF12, estados (seção 9), não funcionais (10), entregáveis (11) |
| Situação-problema (`seduc_situacao_problema.pdf`) | `01-enunciado/` | Catálogo SED01–SED10; conflito L01 |
| Especificação da equipe (`projeto_final_seduc_mt.pdf`) | `02-propostas/` | Ficha proposta, matriz RF, dashboard, PEAS, gabarito |
| Proposta e roteiro (`proposta_e_roteiro.pdf`) | `02-propostas/` | Jornada, telas, cinco pares do painel |
| Plano da equipe (`plano_equipe_3_pessoas.pdf`) | `02-propostas/` | Caso comum SED10, teste de aceite, frentes |
| Pesquisas 01–07 | `03-pesquisa-seduc/02_pesquisa_e_inventario/` | Órgão, público, serviços, acervo, bases, regras, processos |
| Inventário (`Inventario_SEDUC_MT.xlsx`) | `03-pesquisa-seduc/02_pesquisa_e_inventario/` | IDs F01–F15 e metadados |
| `LEIA_ME.md` e `MANIFESTO.csv` | `03-pesquisa-seduc/` | Regras de uso do acervo e da simulação; SHA-256 dos originais |
| Aula 03 de IA Generativa — Engenharia de Prompts (DOCX e `exemplo01.py`–`exemplo04.py`) | `05-aulas/ia-generativa-03/Aula3/` | Vínculos por seção em 8.1.1 |
| Python 11, 14 e 17 e Desafio 02 de Python; IA Generativa 05, 06 e 08; Engenharia de Dados, Dias 9, 11 e 22 | Pasta de aulas do curso (`Python/`, `IA_Generativa/`, `Engenharia de Dados/`, um `.zip` por aula), consultada em 11/12/2026 | Referências conferidas em 8.1.2 |
| Issue #1, referência Dev 1 e backlog completo (`issues_todas.json`, 34 itens) | `04-issues/` | Critérios de aceite, dependências e vínculos RF × issues das três frentes |

---

## 12. Conferência dos critérios de aceite

| # | Critério (issue #1) | Situação | Onde |
|---|---|---|---|
| 1 | Ficha identifica órgão, público, serviços, responsáveis, canais e limites; prioriza SED10/matrícula 2027 sem presumir integrações oficiais | **Atendido** | Seção 2 (ficha e LIM-01/LIM-02), seção 3 (SED10 em destaque), seção 5 |
| 2 | Distingue orientação geral, solicitação individual, decisão sobre minuta e efetivação oficial da matrícula | **Atendido** | Seção 4, com efetivação fundamentada em F02, arts. 2º, 10, 28 e 29 |
| 3 | Mapa RF01–RF12 cobre todos os requisitos, incluindo oito formatos, cinco tabelas/cinco gráficos e revisões independentes | **Atendido.** As 33 issues das três frentes estão vinculadas aos RF, com detalhamento de RF05, RF11 e RF12 (7.1.1); oito formatos com texto em DAT01 e DOCX em IA03 (7.3); cinco tabelas e cinco gráficos (7.2); revisões independentes (7.4) | Seções 7.1–7.4 |
| 4 | Registra tecnologias presentes nas aulas; GitHub Issues/Actions e VPS constam como escolhas explícitas da equipe; lacunas documentais ficam visíveis | **Atendido.** As referências citadas na #1 estão conferidas: **IA Generativa, Aula 03 — Engenharia de Prompts** (título e módulo confirmados no material; vínculos por seção em 8.1.1) e **Agentes 1** (pp. 3 e 6). A seção 8.1 também traz IA Generativa 13 (p. 3) e Desafio 02 de Agentes (pp. 1 e 3). As aulas citadas em outras issues também foram conferidas, com módulo, aula, arquivo e localizador (8.1.2): SQLite e SQLAlchemy (Python 11), FastAPI (Python 17), OCR (IA Generativa 06), transcrição (IA Generativa 05), Pydantic (IA Generativa 08), Docker/Compose e dashboards (Engenharia de Dados, Dias 9 e 11). Só o leitor de DOCX continua pendente, a definir em IA03 (L11, L12). GitHub Issues/Actions e VPS aparecem como escolhas explícitas da equipe e estão vinculadas às issues API02–API04, API10 e API11 (8.2). Lacunas visíveis na seção 10 | Seções 8 e 10 |

> **Entrega da issue:** PR vinculado à #1, revisado por outro integrante. Por ser uma issue só de documentação, a “evidência” é a conferência acima e a rastreabilidade de cada regra até a fonte. O documento não contém dados pessoais reais nem credenciais.
