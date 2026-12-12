# QA01 — Conferência com a API01

**Responsável pela primeira conferência de contrato** · Dev 3  
**Dependência** · Issue #2  
**Resultado desta etapa** · Fixtures validadas nos modelos da API e matriz com evidências de execução

As expectativas em `gabaritos/` descrevem dados e resultados observáveis. Use o contrato entregue pelo Dev 3 para criar os objetos de teste que passam pela API. Confira a versão e publique a referência no PR da #3.

| Contrato da #2 | O que conferir com a QA01 |
|---|---|
| Solicitação, categoria, situação e pessoa solicitante | Mapear os papéis e rótulos internos de QA às estruturas da API. Usar o protocolo emitido pelo aplicativo e vinculá-lo ao ID de referência |
| Anexo, extração e erro | Conferir tipo, referência ao original, página, linha, célula ou intervalo conforme o formato. Exercitar campo ausente, ilegível e arquivo inválido |
| Resposta com fontes e minuta individual | Conferir autorização, ciclo, localizadores, abstenção, pendência, evidência e versão. Tratar anexos de cidadão como dados de atendimento |
| Revisão humana | Conferir identidade, decisão, data e versão. Testar a liberação da resposta individual e a publicação gerencial em seus respectivos fluxos |
| Indicadores e relatório gerencial | Validar o recorte QA-IND-01, os denominadores, os filtros e a representação de taxa não calculável |
| Reenvio e processamento | Confirmar a forma de identificar a repetição e registrar os casos em que a regra depende de persistência e retomada nas issues seguintes |

## Sequência de conferência

1. Registre o commit da API01 e a versão publicada dos contratos. Confirme campos obrigatórios, opcionais e nulos, enumerações, estrutura de erro e identificadores gerados com o Dev 1.
2. Monte fixtures de contrato ao lado da suíte da API e valide-as pelos modelos Pydantic versionados. Comece com uma solicitação, uma extração com origem, um campo ausente, uma minuta individual e o recorte de indicadores.
3. Preserve os IDs QA na tabela de correspondência. Ajuste gabaritos semânticos em conjunto com Dev 1 se a regra de negócio mudar. Guarde payloads serializados de exemplo apenas depois de validar nos modelos da #2.
4. Anote na matriz a versão efetivamente testada, o resultado observado e a evidência sanitizada. Casos que dependam de persistência, IA, interface ou workflows continuam com execução pendente até a frente responsável implementar a funcionalidade.
5. Dev 2 confere extração e fontes. Dev 1 confere uso das fixtures na interface e complementação. Outra pessoa da equipe revisa o PR da #3.

A validação de modelos e os testes das jornadas têm resultados próprios. Se a #2 disponibilizar apenas os contratos, registre a validação do esquema e mantenha a matriz de jornadas com os casos correspondentes pendentes.

## Critérios da Issue #3

| Critério | Evidência disponível nesta parte | Conferência subsequente |
|---|---|---|
| Perfis, oito formatos e identificadores estáveis | Catálogo, perfis, arquivos e gabaritos | Validação na entrada e no esquema reais |
| Ilegível, corrompido, complemento, reenvio, fontes e ciclos | Originais negativos, fontes simuladas e roteiros QA-C09 a QA-C16 | Execução do fluxo com API, IA e interface conforme a dependência de cada caso |
| Quatro protocolos e métricas com denominadores | Recebimentos, eventos, QA-IND-01 e teste de recálculo | Comparação com a implementação de indicadores |
| Matriz com versão, resultado e evidência | Vinte casos em RF01–RF12, com colunas de execução | Preenchimento por caso após a execução e revisão de outro integrante |

Para revisão antecipada, a descrição do PR pode incluir `Refs #3` e a etapa pendente da #2. As aulas citadas na Issue #3 podem ser cruzadas com os exemplos adotados pelos responsáveis da equipe.

[Issue #2](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/2) · [Issue #3](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/3)
