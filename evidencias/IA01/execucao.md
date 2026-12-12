# IA01 · Verificação final de 12/12/2026

WSL Ubuntu, Python 3.12.3, biblioteca padrão. HEAD da IA01 atualizado de `15f99e4` para `7ef91b9` por fast-forward, após conferir ancestralidade, ausência de alterações rastreadas e ausência de colisões. Os SHA-256 dos dez arquivos conferiram no backup externo e depois da atualização. A IA01 está alinhada com `origin/release`. A CTX01 entrou pelo PR #35 e a API01 segue aberta, com contratos ainda pendentes na release.

## Correções e evidências

- **NC-07.** IA01:C08 registra a diferença de recorte etário da vacinação em F02 p. 2, F07 pp. 12, 17 e 30 e CTX01 RN-SED10-07. As cópias citam 10.736/2018 para vacinação. A Carta cita 10.739/2018 para avaliação oftalmológica. A abrangência para 2027 aguarda revisão. IA01:C09 registra os hashes distintos da reimpressão local de F06 e do PDF obtido do portal pela auditoria, ambos recalculados. F06 segue histórica. F07 e F11 coincidem byte a byte com os respectivos PDFs obtidos dos canais institucionais pela auditoria.
- **NC-09.** Antes da correção, as fixtures com data futura, autorização anterior à coleta, data de coleta textual, responsável igual ao nome de um script ou vigência revogada passaram a ser elegíveis na simulação. A fonte pendente com campos de decisão preenchidos passou sem erro. Depois, todos esses casos foram rejeitados. Datas impossíveis de autorização continuam rejeitadas. A aprovação coerente foi elegível no modo integral com serviço e ciclo compatíveis. No modo estrutural, ficou bloqueada. A simulação da F11 usou uma cópia temporária com a vigência explicitada e as ressalvas resolvidas apenas na fixture.
- **Cobertura das referências.** A inspeção independente confirmou 98 URLs distintas nas pesquisas. Cinco coincidem com o inventário e as 93 restantes têm 231 localizadores na tabela. A validação integral passou a detectar URLs sem cobertura, inclusive na simulação de retirada de R001. A revisão do diff ainda cobre perdas de registros sem vínculo ou citação e mudanças nos conflitos. O script de regressão do auditor foi reexecutado com ajustes em memória para o novo ID de conflito, a nova expectativa de cobertura, a comparação de URLs com o mesmo esquema e a vigência explicitada no cenário sintético.

## Execuções

~~~bash
python3 -B -m unittest -v
PYTHONUTF8=0 LC_ALL=C python3 -B -m unittest discover -s tests
(cd tests && python3 -B -m unittest)
python3 -B scripts/validar_acervo.py --estrutural
python3 -B scripts/validar_acervo.py "../materiais/Pesquisa sobre o Orgão-20261212T190153Z-1-001.zip" --servico SED10 --ciclo 2027
~~~

- **Suíte.** Os 37 testes anteriores passaram no backup. Os 16 casos adicionais elevaram o total a 53 aprovados, zero reprovados e zero ignorados em cada uma das três execuções.
- **Acervo em modo estrutural.** Saída 0, 15 entradas de manifesto, 15 fontes, 93 referências, zero erros e nenhuma fonte elegível. O modo estrutural deixa as contagens de arquivos verificados e duplicatas como nulas.
- **Acervo em modo integral.** Saída 0, SHA-256 `c8c7438b3bf13cca5ead202cc2e4b6b1180110deb068b4b392c72f0d91420ae6`, 15 arquivos verificados, 15 fontes, seis disponíveis em arquivo e nove só por link, 93 referências adicionais, 231 localizadores, seis vínculos preliminares, zero duplicatas e zero erros. Os seis arquivos de fontes são três capturas de HTML, dois PDFs idênticos aos obtidos dos canais institucionais e uma reimpressão. As 15 fontes seguem pendentes, com zero autorizações e zero elegíveis. Duas execuções integrais produziram o mesmo JSON.
- **Conflitos.** 12 ocorrências, dez abertas e duas resolvidas. IA01:C02, IA01:C03, IA01:C06 e a nova ocorrência IA01:C08 continuam abertas e impeditivas para F02.

## Limites e decisões pendentes

A validação do identificador do responsável é estrutural. A confirmação da identidade e qualquer aprovação são humanas. O alcance de vigência em texto livre exige revisão quando houver ambiguidade. A ferramenta verifica a consistência atual dos conflitos e a preservação do histórico depende da revisão dos dados. Faltam nove originais, o dataset estruturado, o manifesto do pacote organizado e comprovação de procedimentos locais. A equipe ainda precisa definir a guarda e o acesso à cópia controlada do ZIP. Os vínculos preliminares e a vigência documental seguem sujeitos a conferência. Dev 1 e Dev 3 devem alinhar o formato de intercâmbio e a execução de testes com API01 e QA01.
