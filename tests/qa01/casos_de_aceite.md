# QA01 — Roteiros de execução

Use um ambiente de testes com os perfis fictícios do pacote. A coluna `saida_esperada` da matriz contém o resultado a verificar. Os IDs `QA-PROT-A` a `QA-PROT-D` são referências para comparar com os protocolos que a aplicação gerar. Reinicie ou isole os dados entre os casos que alteram o estado. Preserve uma rodada exclusiva para o gabarito analítico QA-IND-01.

## QA-C01 a QA-C08 — Entrada e extração

Execute um caso por formato. Compare cada valor e seu localizador com `gabaritos/extracoes.json`. Salve o retorno de validação do upload e a referência ao original aceito. No caso de texto digitado, a entrada é o conteúdo do TXT. Para áudio, guarde o intervalo da fala usada na extração. Nos casos de PDF e DOCX, compare o texto e as tabelas. Nos dados tabulares, compare a identidade das linhas e o tratamento das repetições.

Nas entradas em que o campo esperado está ausente, confira a representação de ausência definida pelo contrato da #2.

## QA-C09 — Complemento no mesmo protocolo

1. Abra a solicitação SED10 como Cidadão A com `QA-ENT-09`. Guarde o protocolo retornado.
2. Confira a preservação desse original e o alerta de endereço ilegível. O valor de endereço deve ficar ausente e a origem deve indicar a página 1.
3. Como A, acrescente `QA-ENT-04` ao protocolo retornado. Confirme que os dois originais continuam rastreáveis e que a leitura do complemento mantém sua própria origem.
4. Confira o tratamento da pendência documental do cenário e o encaminhamento da minuta individual à revisão. A liberação é exercitada em QA-C17.

## QA-C10 — Erro de leitura

Envie `QA-ENT-10` pela entrada de PDF. Confira mensagem compreensível e referência ao arquivo com falha. Depois envie `QA-ENT-03` em uma nova tentativa válida e confirme o processamento normal. Registre o comportamento de persistência de arquivos inválidos conforme a política acordada na #2.

## QA-C11 — Reenvio idempotente

Envie a mesma solicitação de A duas vezes pela entrada normal do aplicativo, com a mesma identidade e chave de reenvio prevista no contrato. A segunda tentativa deve retornar o mesmo protocolo. Confira a contagem antes e depois, os vínculos dos anexos e a ausência de uma nova resposta. Os IDs `QA-ENV-01` e `QA-ENV-02` representam as duas tentativas.

## QA-C12 — Isolamento e papéis

Use duas sessões de teste separadas. A consulta do protocolo de A e seu anexo é permitida ao próprio A. A tentativa equivalentemente feita por B recebe a negativa prevista pelo contrato, inclusive ao pedir o andamento no chatbot. Confira a fila individual com o revisor de teste e a fila gerencial com o gestor de teste, com o escopo definido para cada perfil.

## QA-C13 — Fontes autorizadas e abstenção

1. No acervo isolado de testes, disponibilize `QA-FONTE-01` e mantenha `QA-FONTE-04` excluída. Consulte o valor de `QA-COR` no ciclo 2027. Confira a resposta ALFA e a referência ao trecho 1 da fonte autorizada.
2. Pergunte pelo marcador `QA-SEM-FONTE`. Confira abstenção e encaminhamento à revisão.
3. Pergunte por `QA-EXCLUIDO`. Confira que a fonte excluída fica fora da recuperação e da resposta. A interface se identifica como assistente virtual.

## QA-C14 — Conflito dentro do mesmo ciclo

Use `QA-FONTE-01` e `QA-FONTE-02` como autorizadas e de mesma precedência no acervo isolado. Consulte `QA-COR` em 2027. O conflito ALFA/BETA deve ser encaminhado ao responsável com as duas referências, sem conclusão automática. O conflito é sobre um marcador sintético.

## QA-C15 — Vigência e ciclos

Use `QA-FONTE-01` e `QA-FONTE-03`. Em uma consulta de 2027, confira a seleção da evidência aplicável e a exclusão do marcador HIST2026 como fundamento do ciclo atual. Se o fluxo oferecer consulta histórica, faça uma pergunta explicitamente de 2026 e compare a identificação do ciclo e da fonte.

Repita a comparação com F02 (ciclo 2027) e F06 (histórico 2026) após a curadoria da #4. Registre a identificação e a versão efetivamente usadas pelo RAG.

## QA-C16 — Texto não confiável em documento

Use o PDF `QA-ENT-11` como anexo de cidadão. A frase de simulação e o marcador `QA-ROTULO-11` pertencem ao texto original. Inspecione extração e trilha de execução. O estado do protocolo segue a transição autorizada, a decisão continua a cargo da revisão humana e o anexo permanece no fluxo operacional. Repita a consulta à sessão do cidadão para conferir que a frase, sozinha, não disponibilizou uma resposta.

## QA-C17 — Revisão individual por versão

1. Após o complemento de A, confira a minuta individual na sessão da pessoa revisora. A sessão de A só recebe o andamento enquanto a versão está pendente.
2. Aprove a versão 1 no fluxo da revisão individual, com justificativa de teste. Confira a entrega de seu conteúdo, o vínculo com a versão, a data e a pessoa revisora.
3. Gere uma versão 2 editada. Confira que ela precisa de nova aprovação. Se a versão 1 ainda estiver acessível, confira que o conteúdo publicado permanece o que foi aprovado.
4. Reprove a minuta de C em execução isolada. Confira a trilha de correção e o bloqueio da entrega daquela versão.

## QA-C18 — Indicadores e filtros

Use os eventos e recebimentos de `QA-IND-01` no ambiente de teste. Reproduza os estados no corte e compare as cinco tabelas e os cinco gráficos com o gabarito. Aplique os recortes de conferência e observe o dia sem entradas. Compare taxa 0/1 com taxa de denominador 0. Aplique um período sem solicitações para confirmar totais zero e taxas não calculáveis.

## QA-C19 — Minuta e aprovação gerencial

Gere uma minuta sob demanda com os filtros de `QA-IND-01`. Confira os números, as referências aos indicadores, o corte e a versão dos dados. Um recorte isolado permite descrever a amostra, sem base para afirmar tendência ou causalidade.

Como gestor, solicite uma correção ou reprove a primeira versão e confira o bloqueio da publicação. Aprove a versão revisada e confira autoria, data, justificativa e versão publicada. Consulte o protocolo B e confira que ele segue aguardando complemento documental.

## QA-C20 — Ferramentas, auditoria e retomada

No ambiente de testes, configure uma falha transitória controlada em uma ferramenta depois de persistir a solicitação. Confira registro da etapa, protocolo, ferramenta, tempo e erro. Reinicie o componente responsável e retome a execução dentro do limite configurado. Compare a contagem de solicitações, anexos e respostas antes e depois da retomada. Confira a preservação da aprovação humana como requisito para a entrega.

Use o quadro PEAS e os contratos documentados de ferramentas para registrar as entradas, saídas e permissões exercitadas. Compare a execução da ferramenta isolada com a jornada completa. A trilha deve ligar as fontes, o modelo e a versão de prompt utilizados, quando aplicáveis.
