# DOC01 · Roteiro de demonstração e reprodução

Use este roteiro com uma cópia limpa. A rodada local usa padrões de entrada, fontes e indicadores fictícios da QA01. A validação da API operacional e o aceite da jornada implantada têm evidências próprias. [Relatório técnico](doc01-relatorio-tecnico.md)

## 1. Fixar a versão e iniciar os serviços

Mantenha o [README](../README.md) e este roteiro do [PR #61](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/61) abertos no GitHub ao selecionar o commit de referência. A documentação DOC01 foi escrita depois desse commit. No PowerShell ou no Linux, clone a branch `release` em uma pasta nova e selecione a versão reproduzida.

~~~text
git clone --branch release --single-branch https://github.com/YLFranco/DESAFIO-FINAL-FIC.git eduorienta-doc01
cd eduorienta-doc01
git switch --detach 9130de3d5d130e7554d526b0ea1a5859a35c27ea
git rev-parse HEAD
~~~

Siga a [instalação local](../README.md#instalação-e-execução-local) desta documentação para instalar `requirements-ui.txt`, migrar a base de teste e abrir API e Streamlit em terminais separados. Para as jornadas com fixtures, entre por **Modo de desenvolvimento** com os perfis fictícios. Para conferir o login real em um ensaio separado, siga a [UI01](ui01.md#demonstração-do-login-no-powershell), com banco temporário e a conta fictícia `QA-LOGIN-R`. Confira a Área do revisor, o foco visível e o retorno a **Entrar** após **Sair**. [Evidências do PR #58](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/58#issuecomment-7747549340)

1. Acesse [`/health`](http://127.0.0.1:8000/health). Compare `commit` com `git rev-parse HEAD`. Confira `ambiente: local` e `versao_contratos: 1.0.0`. Se houver erro de conexão, confira se o terminal da API continua aberto e se a porta coincide com `EDUORIENTA_API_URL`.
2. Abra [o Streamlit](http://127.0.0.1:8501). Na tela **Entrar**, confirme **API disponível** e a lista de perfis fictícios. Se a lista estiver ausente, confira as variáveis `EDUORIENTA_APP_ENV=local` e `EDUORIENTA_UI_PERFIS_DEMO=true` no terminal que iniciou o Streamlit.
3. Rode os [testes do README](../README.md#testes-e-verificações) em um terceiro terminal. A referência Linux com OCR em português é `Ran 566 tests` e `OK`, mais 6 testes offline da QA01, 13 contratos conferidos e validação estrutural do acervo.

Guarde a versão do checkout, do Python, do Tesseract e do Streamlit no registro de reprodução. Use apenas arquivos de [originais QA01](../tests/qa01/originais), com os nomes e hashes do [catálogo](../tests/qa01/dados/catalogo_originais.csv).

No Windows, use caminhos curtos para a cópia do projeto e para a pasta temporária. Para reproduzir todos os 566 testes, use Linux com o idioma `por` do Tesseract e suporte a links simbólicos. Os resultados da reprodução independente no Windows e no Linux estão no [relatório técnico](doc01-relatorio-tecnico.md#reprodução-independente).

## 2. Cidadão · Pedido, complemento, fontes e isolamento

1. Entre como **Cidadão A (fictício)**. Em **Nova solicitação**, selecione **SED10 · Documentação para matrícula**, ano letivo **2027** e vínculo com o estudante. Use `EST-TESTE-001` e escreva um pedido fictício de conferência. Anexe `QA-ENT-09_pdf_digitalizado_ilegivel.pdf` como **PDF digitalizado**. Clique em **Registrar solicitação** e confira **Prévia · teste local**. Na rodada integrada, use o protocolo efetivamente retornado.
2. Em **Minhas solicitações**, abra `LAB-EDU-0001 (QA-PROT-A)`, que já está carregado para o experimento. Anexe `QA-ENT-04_pdf_digitalizado_legivel.pdf` em **Documentos do complemento**, selecione **PDF digitalizado** e envie. Confira os dois originais no mesmo protocolo e **Complemento enviado · aguardando conferência**.
3. Na mesma sessão, abra **Assistente virtual**. Pergunte “Qual o andamento do protocolo LAB-EDU-0001?” e confira o complemento. No acervo **QA-C13**, pergunte “Qual é o valor de QA-COR em 2027?” e confira ALFA e a fonte `QA-FONTE-01`, trecho 1. Use “Qual é o valor de QA-SEM-FONTE em 2027?” para observar a abstenção.
4. Em outra sessão de navegador, entre como **Cidadão B (fictício)**. Confira o protocolo `LAB-EDU-0002` e repita a pergunta sobre `LAB-EDU-0001`. O assistente deve indicar que o pedido está fora das solicitações daquele usuário.

Casos QA-C09, QA-C12 e QA-C13, RF01–RF06. As etapas usam a sessão fictícia de A/B. A conferência por formato e a consulta real de anexos ficam no roteiro da API e na matriz da homologação. [Entradas por formato](manual-uso.md#preparar-uma-nova-solicitação) · [Casos QA01](../tests/qa01/casos_de_aceite.md) · [Evidência do complemento](evidencias/issue-31-ui08/qa-c09-complemento.png)

## 3. Revisor · Anexo, origem e versão da resposta

1. Após **Sair**, entre pelo perfil **Revisor de teste (fictício)**. Abra **Fila de revisão individual** e selecione `LAB-EDU-0001 (QA-PROT-A)`. Em **Anexos e campos extraídos**, baixe o original com **Abrir anexo** e compare seu SHA-256. O endereço ilegível de `QA-ENT-09` fica sem valor, com a origem na página 1.
2. Em **Versão em exame**, selecione a versão 1, confira texto, fontes e pendências. Aprove com justificativa fictícia e compare a prévia **O que o titular poderia receber** com o texto examinado.
3. Acrescente uma frase em **Texto para conferência e ajuste** e clique em **Salvar como nova versão**. A versão 2 aguarda revisão. Confira que a projeção pública conserva o texto da versão 1 enquanto a versão 2 está pendente. Tente registrar decisão para a versão antiga e confira o conflito e o histórico preservado.

Caso QA-C17, RF04, RF09, RF10 e RF12. A projeção aparece para conferência na própria fila. A entrega na sessão autenticada do titular e o caso da minuta de C devem ser registrados na homologação. [UI05](ui05.md) · [Prévia da versão aprovada](evidencias/issue-22-ui05/qa-c17-versao-1-aprovada-previa.png)

## 4. Gestor · Cinco visões, recorte e publicação simulada

1. Entre como **Gestor de teste (fictício)**. Abra **Dashboard gerencial** e aplique `QA-IND-01` em **Recortes simulados**. Confira 4 protocolos distintos, 2 entregues e os cinco pares gráfico/tabela. Em cada visão, use **Ver tabela de dados**. A mediana até a entrega é 180 min e a de tempo ativo é 22,5 min no recorte geral.
2. Compare `QA-RECORTE-02` (SED10 respondida, taxa documental 0/1) com `QA-PERIODO-VAZIO` (taxa com denominador 0, não calculável). Confira o recorte e a unidade em cada visão.
3. Volte a `QA-IND-01` e clique em **Solicitar minuta gerencial**. Altere o filtro e verifique que a prévia preservou o recorte inicial, o corte exclusivo em 13/12/2026 às 00h (America/Cuiaba) e a versão `QA-IND-01/0.1`. Na mesma sessão, abra **Revisão do relatório**, selecione a prévia e clique em **Carregar minuta de teste**.
4. Registre **Pedir correção** na versão 1 com justificativa fictícia e confira o bloqueio da publicação. Edite a minuta com motivo, salve a versão 2, aprove com justificativa e clique em **Publicar relatório em simulação**. Confira versão, autoria, data e decisão na **Trilha de revisão**. Consulte B em outra sessão de cidadão. A publicação gerencial mantém sua pendência individual.

Casos QA-C18 e QA-C19, RF07–RF10. Confira gráficos, corte, taxas e tempos com [gabarito QA01](../tests/qa01/gabaritos/indicadores.json). [UI06](ui06.md) · [UI07](ui07.md) · [Trilha gerencial](evidencias/issue-31-ui08/qa-c19-trilha-gerencial.png)

## 5. Teclado, encerramento e evidências

Use **Tab**, **Shift+Tab** e **Enter** para abrir as telas dos três perfis. Registre se o foco aparece no menu, no formulário e em **Sair**, e se as mensagens de erro indicam qual ação corrigir. Depois de reiniciar o Streamlit e entrar novamente, confira o estado inicial da simulação. Para conferir persistência real, use os testes da API e o procedimento da VPS. [Validação UI08](ui08.md) · [CI](ci.md)

Preencha uma linha por caso, usando a [matriz QA01](../tests/qa01/matriz_aceite.csv) para o vínculo com o requisito. Registre **aprovado**, **falhou**, **não executado** ou **limitação** para a rodada identificada.

| Caso / RF | SHA, ambiente e versão dos dados | Entrada e esperado | Resultado observado e situação | Tempo e evidência sanitizada |
| --- | --- | --- | --- | --- |
| Preencher após a execução | Commit, sistema e dependências | IDs QA e resultado esperado | Resultado e motivo quando aplicável | Duração e caminho da captura ou log |

O integrante que reproduzir a versão registra no PR da #33 seu resultado, SHA e o ponto do roteiro que exigiu esclarecimento, se houver. Use apenas identificadores sintéticos no registro. Antes de anexar evidência, confira formulário, abas, terminal e cabeçalhos da captura para retirar dados pessoais, tokens e detalhes privados do ambiente.

## 6. Homologação e conclusão da #33

A [#32](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/32) deve identificar a versão publicada e registrar acesso HTTPS de outra rede, login, oito formatos, fontes, isolamento, cinco visões, entrega individual e publicação gerencial. A evidência também cobre retomada de falha, reinício, implantação, rollback e restauração com dados preservados. Use o [guia de deploy](deploy.md), os [casos QA01](../tests/qa01/casos_de_aceite.md) e a ficha acima para vincular o resultado ao SHA implantado.

Em seguida, acrescente ao [relatório](doc01-relatorio-tecnico.md) as evidências da #32 e as medições integradas disponíveis. A revisão por outro integrante e a reprodução documentada fazem parte do aceite antes do fechamento da #33.

## Repetir a verificação na homologação

1. Confira `/health` pela rede usada no ensaio. Registre o ambiente e o SHA completos. Registre a versão do n8n e a quantidade de workflows ativos pelo host de homologação. Na rodada de 17/12/2026, observamos `homologacao`, `462137c52778e1212d8c52f80cc5a02b31e9b897`, n8n `3.6.4` e quatro workflows ativos. [Evidência](evidencias/issue-32-api11/homologacao-2026-12-17.md).
2. Use os perfis de teste e um original fictício. Como cidadão, registre e consulte seu protocolo. Como revisor, confira o original, o histórico e a decisão. Como gestor, confira indicadores e fila gerencial. Registre cada operação e mantenha os identificadores do cenário. A rodada publicada verificou login e saída com AppTest e usou a API autenticada para o JSON, a decisão de complemento e a consulta gerencial.
3. Na demonstração, use o [print de Tab e Enter da UI08](evidencias/issue-31-ui08/qa-c12-foco-teclado.png) como referência. Na homologação, percorra a tela com Tab e Shift+Tab. Use Enter nos atalhos **Minhas solicitações**, **Fila de revisão individual** e **Dashboard gerencial** nas respectivas contas. Registre o foco visível antes do Enter, o destino e as mensagens. Na rodada publicada, só o foco no formulário de entrada foi observado no navegador.
4. Com janela combinada para o reinício da homologação, consulte o mesmo protocolo antes e depois. Compare o ID e o SHA-256 do original baixado, a trilha, a versão e a decisão. Confira os três serviços e os workflows. O caso `LAB-EDU-0001` preservou todos os itens comparados. [Comparação](evidencias/issue-32-api11/homologacao-2026-12-17.md#persistência-do-protocolo-fictício).
5. Quando o [#78](https://github.com/YLFranco/DESAFIO-FINAL-FIC/pull/78) fizer parte do SHA publicado, pergunte **“Até quando posso pedir uma vaga para 2027?”**. Registre a identificação do serviço, a resposta e a URL e o localizador da F03 se a fonte estiver indexada e sustentar a orientação. Em seguida, pergunte **“Até quando posso pedir uma vaga para 2027 e como tiro meu histórico escolar?”** e registre o pedido de esclarecimento. Em `c107c2f`, a seleção automática e o pedido de esclarecimento foram verificados. A citação da F03 permanece pendente. [Resultado na #32](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/32#issuecomment-7807586071).
6. Atualize a [matriz da #32](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/32#issuecomment-7807022691) com ambiente, SHA, resultado e link da evidência. Distinga aprovação, falha, limitação e cenário não executado. A revisão final da #33 depende da evidência restante e da reprodução por outro integrante.
