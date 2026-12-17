# Manual de uso do EduOrienta MT

Roteiro da UI08 (#31) para demonstração acadêmica. Use os perfis e os documentos fictícios da QA01. As solicitações, minutas e publicações de demonstração ficam na sessão e voltam ao estado inicial ao sair ou reiniciar. A interface identifica os dados fictícios e o ambiente de simulação.

## Entrar na demonstração

1. Na raiz de uma cópia de teste com as telas integradas, use o Python da `.venv`. Instale as dependências de `requirements-ui.txt` se for a primeira execução.
2. Abra o Streamlit com o modo local e os perfis fictícios. Em uma pasta de trabalho do Git que compartilha a `.venv`, use o caminho absoluto do Python do projeto principal.
3. Acesse [http://localhost:8501](http://localhost:8501). Em **Modo de desenvolvimento**, escolha o perfil e clique em **Entrar com perfil fictício**. Use **Sair** no menu lateral para trocar de perfil.

~~~powershell
$env:EDUORIENTA_APP_ENV = 'local'
$env:EDUORIENTA_UI_PERFIS_DEMO = 'true'
.\.venv\Scripts\python.exe -m streamlit run ui/streamlit_app.py
~~~

A tela **Entrar** verifica a conexão com a API automaticamente. Os perfis fictícios continuam disponíveis para a demonstração local mesmo quando a API está indisponível.

## Entrar em uma jornada autenticada

Use uma conta de teste provisionada na API06 e a opção **Login**. A instância do Streamlit precisa apontar para a API que atende a conta. A geração automática de minutas depende do agendamento do despachante no n8n. Use contas e anexos fictícios na homologação. [Configuração da composição](compatibilidade-pr70-pr73.md)

| Perfil | Jornada com a API |
| --- | --- |
| Cidadão | Em **Nova solicitação**, confira o protocolo e os arquivos confirmados pela API. Em **Minhas solicitações**, consulte o andamento e envie um complemento no mesmo protocolo. A resposta aparece depois que o revisor libera a versão aprovada. |
| Revisor individual | Abra **Fila de revisão individual** e escolha o protocolo. Confira originais, extrações e fontes. Registre a decisão da versão exibida. Depois de aprovar, use **Entregar resposta aprovada** para disponibilizar a resposta ao titular. |
| Gestor | Em **Dashboard gerencial**, confira o recorte, solicite e envie a geração da minuta. Atualize o andamento. Em **Revisão do relatório**, abra a versão persistida, registre a decisão e publique a versão vigente quando estiver aprovada. |

## Cidadão

### Preparar uma nova solicitação

1. Entre como **Cidadão A (fictício)** e abra **Nova solicitação**.
2. Para o exemplo de matrícula, escolha **SED10 · Documentação para matrícula**, **2027** e o **vínculo com o estudante**. Use `EST-TESTE-001` em **Código do estudante** e descreva o pedido em **Descreva o seu pedido**.
3. Em **Anexar documentos**, selecione os arquivos fictícios. Para cada PDF, escolha **PDF textual** ou **PDF digitalizado** conforme o original. Em caso de recusa, a tela identifica o arquivo e o motivo. Remova o arquivo indicado para continuar.
4. Clique em **Registrar solicitação**. Na demonstração, o resultado aparece em **Prévia · teste local**. Protocolos novos dependem da confirmação do registro pela API.

| Entrada | Onde preencher ou anexar |
| --- | --- |
| Texto digitado | Campo **Descreva o seu pedido** |
| Áudio | WAV, MP3 ou M4A |
| PDF textual | PDF com seleção do tipo **PDF textual** |
| PDF digitalizado | PDF com seleção do tipo **PDF digitalizado** |
| Documento | DOCX |
| Dados estruturados | JSON |
| Planilha | XLSX |
| Registros tabulares | CSV |

O limite é de 10 MB por arquivo. Os originais de teste estão em [tests/qa01/originais](../tests/qa01/originais).

### Consultar e complementar um protocolo

1. Em **Minhas solicitações**, escolha `LAB-EDU-0001 (QA-PROT-A)` em **Abrir protocolo**. Confira a pendência de endereço ilegível na página 1 do `QA-ENT-09`.
2. Em **Documentos do complemento**, anexe `QA-ENT-04_pdf_digitalizado_legivel.pdf`, escolha **PDF digitalizado** e clique em **Enviar complemento**.
3. Confira o mesmo número de protocolo, os dois arquivos em **Anexos enviados** e a pendência **Complemento enviado · aguardando conferência**. A seção **Resposta** mostra a resposta quando ela é liberada.
4. Na mesma sessão, abra **Assistente virtual** e pergunte “Qual o andamento do protocolo LAB-EDU-0001?”. O chat mostra a pendência atualizada. Para testar uma orientação com fonte, escolha o acervo **QA-C13** e pergunte “Qual é o valor de QA-COR em 2027?”.
5. Para verificar a separação entre cidadãos, abra outra sessão como **Cidadão B (fictício)**. Seu protocolo é `LAB-EDU-0002`. A consulta do protocolo de A no assistente recebe a mensagem **Não encontrei entre as suas solicitações**.

### Consultar uma orientação geral

Na sessão autenticada, abra **Assistente virtual** e escreva sua dúvida sem incluir dados pessoais. O assistente identifica o assunto pela pergunta. Se precisar de mais detalhes, pede esclarecimento no chat. Confira o documento, a versão e a página ou trecho das respostas fundamentadas. Quando faltar uma fonte ou houver divergência entre fontes, a tela indica a necessidade de análise humana. Em caso de falha de conexão, **Tentar novamente** reenvia a pergunta.

## Revisor individual

1. Entre como **Revisor de teste (fictício)** e abra **Fila de revisão individual**. Selecione `LAB-EDU-0001 (QA-PROT-A)`.
2. Na coluna **Anexos e campos extraídos**, confira os originais, os valores dos campos e a coluna **De onde veio**. **Abrir anexo** baixa o arquivo fictício. O endereço ilegível do primeiro PDF aparece sem valor na extração.
3. Selecione **Versão em exame**. Confira o texto, as fontes e as pendências. Para ajustar a minuta, preencha **Texto para conferência e ajuste** e clique em **Salvar como nova versão**.
4. Na versão que examinou, escolha **Aprovar**, **Reprovar** ou **Pedir correção**, preencha **Justificativa** e clique em **Registrar decisão**. Confira a versão, a autoria e a data na **Trilha do protocolo**.
5. Em **O que o titular poderia receber**, confira a projeção do conteúdo aprovado. Uma nova versão começa aguardando revisão. Na demonstração a projeção é exibida ao revisor. A transmissão para a sessão do titular depende das rotas de revisão e do workflow.

## Gestor

1. Entre como **Gestor de teste (fictício)** e abra **Dashboard gerencial**. Aplique um dos **Recortes simulados** ou use os filtros de período, serviço e situação. Confira os cinco gráficos e abra **Ver tabela de dados** em cada um. Os tempos aparecem em minutos.
2. Clique em **Solicitar minuta gerencial** para guardar uma prévia do recorte. Em **Revisão do relatório**, selecione essa prévia e clique em **Carregar minuta de teste**.
3. Na aba **Indicadores do recorte**, confira os filtros, a data de corte e a versão dos dados. No recorte geral `QA-IND-01/0.1`, os cartões mostram 4 protocolos distintos e 2 entregues.
4. Na aba **Minuta e decisão**, use **Editar minuta**, registre o motivo e clique em **Salvar como nova versão**. Conforme a conferência, registre aprovação, reprovação ou pedido de correção, com justificativa.
5. Na versão atual aprovada, clique em **Publicar relatório em simulação** e confira a **Trilha de revisão**. Essa ação registra a publicação do relatório agregado. O atendimento individual segue o fluxo de decisão da pessoa revisora.

## Navegar com teclado

- Use **Tab** para avançar e **Shift+Tab** para voltar. O contorno marca o controle em foco.
- Use **Enter** para abrir um link ou acionar o botão em foco. Use as setas para percorrer opções e confira a seleção antes de confirmar.
- Em caso de erro, leia o texto da mensagem. Nas telas de protocolo, revisão e indicadores, confira também os rótulos de situação e versão.

Consulte os casos de teste e as condições da validação em [UI08](ui08.md).
