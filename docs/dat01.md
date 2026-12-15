# DAT01 — Texto, JSON, CSV e XLSX

Entrega da [Issue #10](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/10). Os quatro adaptadores produzem `ExtracaoV1` dos contratos existentes. São funções Python internas; não há nova rota HTTP. A integração de upload depende da autenticação e do isolamento da API06 (#8), e a gravação transacional da extração pertence ao chamador.

```python
from pathlib import Path
from app.services.estruturados import extrair_entrada, extrair_lote, extrair_texto_digitado

# O chamador já autenticou o usuário, autorizou o protocolo/anexo e resolveu
# o caminho interno de armazenamento. `anexo` é um AnexoV1 validado.
extracao = extrair_entrada(Path(caminho_interno_autorizado), anexo)
resultados = extrair_lote([(Path(caminho_interno_autorizado), anexo)])

# Texto digitado exige AnexoV1 de formato texto; hash/tamanho são dos bytes
# exatos de texto.encode("utf-8"), inclusive espaços e quebras de linha.
extracao_texto = extrair_texto_digitado(texto, anexo_texto)
```

O serviço abre o arquivo somente para leitura e verifica tamanho e SHA-256 contra o anexo antes de interpretá-lo. `nome_original`, extensão e MIME informados pelo cliente não escolhem o caminho nem o parser. O parser é selecionado pelo formato do anexo autorizado e confere sua estrutura. O chamador mantém os bytes originais em seu armazenamento e aplica sua política de retenção; o serviço não cria cópias ou altera o original. Divergência de integridade recusa a leitura.

O anexo e a extração permanecem dados particulares. O serviço não chama rede, LLM, subprocesso, repositório institucional ou indexador; não aprova pedidos nem muda a situação de protocolos. As instruções encontradas no texto são conservadas como conteúdo. O chamador deve manter a mesma autorização ao persistir, consultar ou apresentar a extração e ao reabrir suas origens. Não utilizar esses dados como fontes do acervo/RAG.

## Formatos e origens

| Entrada | Estrutura aceita | Origem produzida |
| --- | --- | --- |
| Texto UTF-8 | Texto livre, rótulos explícitos `nome: valor` | Cada linha não vazia em `texto_lNNNNNN`, com trecho integral; campos reconhecidos guardam linha e intervalo quando aplicável |
| JSON UTF-8 | Objeto de campos, `{"registro": {...}}`, `{"registros": [{...}]}` ou lista de objetos | Caminho real `$["registro"]["campo"]` ou `$["registros"][0]["campo"]`; chaves escapadas com JSON |
| CSV UTF-8 | Cabeçalho na primeira linha; delimitador vírgula, ponto e vírgula ou tabulação | Linha física inicial, intervalo físico completo de registros com aspas e coluna/cabeçalho no localizador |
| XLSX | Cada aba é uma tabela; primeira linha como cabeçalho | Nome real da aba, linha e coordenada da célula. Todas as abas são inspecionadas, inclusive ocultas |

UTF-8 admite BOM. Não se adivinha outra codificação nem se substituem caracteres inválidos. CSV tem leitura estrita de aspas e suporte a campos multilinha. Cabeçalhos vazios, repetidos após normalização ou que usam dois aliases do mesmo campo invalidam a tabela. Linhas CSV/XLSX com células extras geram diagnóstico e são ignoradas; registros seguintes continuam. Na ausência de células finais em XLSX, são preenchidos campos `null` com a coordenada da célula esperada.

XLSX usa `openpyxl` em modo `read_only=True`, `data_only=False`, `keep_links=False`; livro e arquivo são fechados. Fórmulas são conservadas como texto, marcadas `a_confirmar`, e diagnosticadas como `formula_nao_avaliada`. Valores de cache não substituem fórmulas. Células de erro são conservadas e marcadas para conferência. Fórmulas/erros no cabeçalho invalidam a aba. Não se executam macros, fórmulas, vínculos ou aplicações de planilha. Datas/horários nativos em campos extras viram strings ISO 8601; não é atribuído fuso inexistente.

## Normalização explícita

Cada registro válido estruturalmente recebe prefixo `r000001_`, `r000002_` etc. O prefixo é sequencial dentro da extração, e a origem identifica o índice/linha original mesmo quando registros anteriores foram recusados. Os nomes abaixo são campos técnicos comuns, sem decisão institucional:

| Nome de saída | Aliases aceitos |
| --- | --- |
| `referencia` | `referencia` |
| `categoria` | `categoria`, `servico`, `servico_solicitado`, `servico_de_teste`, `categoria_de_teste` |
| `ano_letivo` | `ano_letivo`, `ciclo`, `ciclo_letivo` |
| `estudante_id` | `estudante_id`, `estudante`, `estudante_de_teste`, `identificador_de_teste` |
| `endereco` | `endereco`, `endereco_simulado` |

Rótulos/cabeçalhos ignoram caixa, acentos e separadores. Strings de valores removem somente espaços nas extremidades; o original continua disponível. Categoria explícita é convertida a maiúsculas e validada contra `SED01`–`SED10`/`NAO_CLASSIFICADA`. Ano aceita inteiro de 1 a 9999 ou string com 1–4 dígitos ASCII; booleano, decimal, data e texto livre são inválidos, sem coerção. Identificadores e endereço exigem string: zeros à esquerda de strings são preservados e números não são convertidos em identificadores. Nenhuma regra usa o ano atual ou identifica um estudante por nome.

Campos conhecidos não localizados, `null` e strings vazias tornam-se `valor=null`/`ausente_no_material`; a origem aponta para o registro, texto ou faixa de cabeçalho que foi inspecionada. Ausência por si só não significa falha técnica ou pendência institucional: a extração pode estar concluída com campos ausentes. A exigência documental pertence à regra posterior. Não se acrescenta um endereço ou referência presumida. Tipos inválidos conservam o valor lido e usam `a_confirmar` com diagnóstico. Campos desconhecidos aparecem como `extra_NNN` na ordem de entrada, com o nome original no localizador; metadados externos ao wrapper JSON aparecem como `documento_extra_NNN`. Valores JSON compostos conservam seus tipos.

Aliases repetidos dentro de um objeto JSON conservam todas as ocorrências em campos distintos e marcam ambas para conferência; o serviço não escolhe um vencedor. Chaves JSON literalmente repetidas são recusadas em todo o documento antes de produzir campos. JSON não finito (`NaN`, infinito, overflow), escapes Unicode com surrogate isolado, raiz escalar ou wrappers ambíguos são recusados. Item inválido/vazio em lista gera diagnóstico e não impede interpretar objetos posteriores.

No XLSX, um número que o parser converta em infinito, como o literal XML `1e309`, vira `valor=null`/`a_confirmar`, com diagnóstico `numero_nao_finito` e origem da célula. Isso não representa ausência no material nem uma decisão humana. O parser já não fornece o literal numérico exato; ele permanece nos bytes originais do anexo, que não são alterados. As outras células da linha e os registros seguintes da mesma aba continuam sendo lidos. Não se substitui infinito por um valor finito presumido.

Durações nativas de XLSX, como `25:00:00` com formato `[h]:mm:ss`, são conservadas como strings de duração ISO 8601 em segundos (`PT90000S`). A representação preserva dias, sinal e fração disponíveis no valor lido, sem inferir data ou horário. Se usada como referência, identificador de estudante ou endereço, a duração permanece disponível com `a_confirmar`/`tipo_invalido`. A célula mantém sua origem e os registros seguintes continuam sendo lidos.

Texto livre mantém as linhas. Além dos rótulos da tabela, o adaptador reconhece somente os padrões literais `matrícula de NNNN` e `Estudante de teste IDENTIFICADOR`, usados na QA01. Não há inferência de serviço a partir da palavra matrícula. Outros estilos de escrita continuam disponíveis nas linhas para o processamento posterior.

Repetições de registro normalizado mantêm todas as linhas, apontam o número do primeiro registro e marcam os valores apresentados em ambos como `a_confirmar`. A mesma referência com conteúdo diferente gera `referencia_conflitante`, também sem eleger um vencedor. Ausências continuam `ausente_no_material`. Essa detecção é interna a uma extração; não implementa idempotência de envio ou deduplicação entre anexos/protocolos.

## Diagnósticos e limites

Falhas retornam `ExtracaoV1` com `ErroV1`, correlação UUID, tipo de diagnóstico e local autorizado. Os diagnósticos não incluem o valor particular, caminho absoluto nem mensagem original de exceção. A extração é `parcial` quando há campos conservados junto de erros e `falha` quando não há campos. Uma aba inválida permite seguir às próximas abas. Erro CSV com aspas malformadas interrompe a tabela, pois o próximo limite de registro é ambíguo; os registros já lidos são conservados e `extrair_lote` segue para o próximo arquivo. Não se removem erros para declarar sucesso.

`LimitesLeitura` é imutável e aceita somente inteiros positivos, com estes padrões por anexo:

| Recurso | Limite |
| --- | --- |
| Bytes do arquivo/texto | 5 MiB, leitura limitada a limite + 1 |
| Registros / colunas por tabela | 10.000 / 128 |
| Campos produzidos | 50.000 |
| JSON: profundidade / nós | 20 / 100.000 |
| XLSX: membros ZIP / bytes declarados expandidos | 512 / 32 MiB |
| XLSX: razão máxima expandido/comprimido por membro | 200 |
| Detalhes de erro | 200; alerta informa truncamento |

Antes de abrir o workbook, a inspeção ZIP recusa pacotes corrompidos, criptografados, membros repetidos, limites excedidos e XML com DTD/entidades ou codificação com bytes nulos. Os XML são lidos dentro do orçamento expandido; nunca são extraídos para disco. Dimensões XLSX declaradas não ocultam dados: a iteração inspeciona células reais e limita linhas físicas. O chamador pode passar limites menores/maiores explicitamente e deve limitar quantidade total de anexos, concorrência e tempo do lote no seu ambiente. Limites esgotados retornam erro controlado e mantêm os campos já lidos, quando houver.

## Dependências e referência das aulas

`openpyxl==3.1.5` é dependência direta em `pyproject.toml` e `requirements.txt`; `et-xmlfile==2.0.0` está fixada em `requirements.txt`. `requirements-ui.txt` já inclui `-r requirements.txt`, evitando uma segunda versão na UI. DAT01 usa biblioteca padrão para texto/regex, JSON e CSV, sem adicionar pandas ao backend.

Base didática em `C:/desafio-final/Aulas`: Python 3 (estruturas/JSON), Python 6 (arquivos/regex) e Python 9 (leitura tabular/normalização). O exemplo `4 - Agentes Autônomos/Aula10/exemplos/sessao-gravada/scripts/consolidar_frequencia.py` demonstra biblioteca padrão, aliases de cabeçalho e `openpyxl.load_workbook(..., read_only=True)` para XLSX. DAT01 explicita codificação, limites, erros e evita usar resultados em cache de fórmulas.

## Evidência QA01

Os testes abrem os originais e comparam os valores com `tests/qa01/gabaritos/extracoes.json`, sem usar gabaritos dentro do serviço. SHA/bytes dos originais são conferidos antes/depois; a serialização volta a ser validada por `ExtracaoV1`.

| Entrada | Resultado observado |
| --- | --- |
| QA-ENT-01 | Ciclo 2027 e estudante EST-TESTE-001 nas linhas 2/3, texto original preservado |
| QA-ENT-06 | Referência, SED10, ciclo e estudante do objeto registro; endereço ausente null |
| QA-ENT-07 | Duas referências QA-REG-002/003; aba Entradas, células A2/D3 e ano inteiro |
| QA-ENT-08 | Três registros preservados; duas referências distintas e uma duplicidade nas linhas 2/3 |

**Divergência semântica documentada:** QA-EXP-01 espera SED10, mas `QA-ENT-01_texto_digitado.txt` não contém esse código. DAT01 retorna categoria ausente; a classificação de texto e o mapeamento institucional pertencem à etapa posterior. Original e gabarito não foram alterados para esconder essa diferença. Os testes não representam aceite da jornada HTTP nem conclusão da integração dependente da #8.

```text
python -m unittest discover -s tests -p test_dat01.py -v
python scripts/check_repository.py
python -m unittest discover -s tests -v
```

Além dos quatro originais, a suíte cobre tipos inválidos, campos vazios, duplicidades/conflitos, codificação e JSON inválidos, surrogate isolado, CSV multilinha/linhas malformadas, XLSX com várias abas/células de erro, números não finitos e durações, integridade divergente, limites, entidades XML e um pequeno pacote ZIP sintético de compressão excessiva. Os testes recusam o pacote antes de chamar openpyxl; nenhuma fórmula ou payload é executado. Validação local com Python 3.12.14: 25 testes DAT01 aprovados; descoberta completa com 336 testes, sem falhas e 44 skips por Streamlit ausente ou symlinks indisponíveis. Conferência de estilo: 61 arquivos Python, sem erros; `git diff --check` sem erros.
