# QA01 — Dados fictícios, gabaritos e matriz de aceite

**EduOrienta MT · Issue #3 · Gabarito 0.1**

O pacote permite que as três frentes testem as mesmas entradas. A API01 (#2) já foi integrada à `release` pelo PR #38. Os identificadores QA são referências de teste. Os nomes, estados e chaves nos arquivos em `dados/` e `gabaritos/` descrevem cenários fictícios.

## Partes da Issue #3

| Parte | Entrega | Situação |
|---|---|---|
| 1. Entradas e roteiro | Quatro perfis, oito formatos, três anexos adicionais, uma amostra de áudio complementar (candidata) e vinte casos de aceite | Disponível para as três frentes |
| 2. Gabarito independente | Quatro protocolos fictícios, entradas e eventos de referência, extrações esperadas, indicadores e filtros | Verificado localmente |
| 3. Alinhamento com a API | Mapeamento e 13 exemplos nos modelos versionados, com testes de contrato | Conferido com API01; ver `integracao_api01.md` |

[Issue #3](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/3) · [Issue #2](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/2)

## Arquivos da entrega

| Local | Uso |
|---|---|
| `originais/` e `dados/catalogo_originais.csv` | Arquivos fictícios com identificador estável, formato e referência à saída esperada |
| `dados/perfis.json` | Cidadãos A e B, revisor individual e gestor. São papéis de teste, sem credenciais |
| `dados/envios_gabarito.csv` e `dados/eventos_gabarito.csv` | Eventos de referência para calcular indicadores em um ambiente de testes |
| `dados/fontes_simuladas.json` | Marcadores para ensaios isolados de ausência, conflito, histórico e exclusão de fontes |
| `gabaritos/extracoes.json` e `gabaritos/indicadores.json` | Campos, localizadores, métricas e denominadores esperados |
| `matriz_aceite.csv` e [casos_de_aceite.md](casos_de_aceite.md) | RF01–RF12, dados de entrada, gabaritos e condição esperada por caso |
| [integracao_api01.md](integracao_api01.md) | Mapeamento e evidência da conferência com a API01 |
| `validar_offline.py` e `evidencias/` | Checagens dos arquivos, do cálculo e das referências da matriz |

Para o formato texto digitado, copie o conteúdo de `QA-ENT-01` no campo de texto. Use `originais/QA-ENT-06_entrada_estruturada.json` no upload de arquivo JSON. Os CSVs de apoio e da matriz usam ponto e vírgula e UTF-8 com BOM. O CSV que entra pelo upload usa vírgula e UTF-8.

Reserve `originais/` para as entradas dos casos. Use `gabaritos/` apenas para comparar resultados depois da execução. Os perfis e protocolos fictícios servem ao ambiente de testes. A curadoria do acervo institucional cabe à frente responsável pela #4.

## Gabarito analítico

**Recorte QA-IND-01.** Aberturas entre 11/12/2026 inclusive e 13/12/2026 exclusive, em America/Cuiaba. A fotografia dos estados usa o instante imediatamente anterior ao limite final. Datas e horários da amostra são fictícios.

| Protocolo de referência | Serviço | Situação no corte | Última decisão individual | Tempo até a entrega | Tempo ativo |
|---|---|---|---|---:|---:|
| QA-PROT-A | SED10 | Respondida | Aprovada | 240 min | 30 min |
| QA-PROT-B | SED10 | Aguarda complemento documental | Sem decisão | — | — |
| QA-PROT-C | SED04 | Em correção | Reprovada | — | — |
| QA-PROT-D | SED07 | Respondida | Aprovada | 120 min | 15 min |

- Contagem de solicitações. **4 protocolos** em 5 recebimentos, com um reenvio idempotente de A. O volume diário é 4 no dia 11 e 0 no dia 12.
- Pendência documental SED10. **1 ÷ 2 = 50%** entre as solicitações SED10, contando apenas pendências abertas no corte. O complemento de A foi recebido e a pendência correspondente foi resolvida.
- Aprovação individual. **2 ÷ 3 = 66,67%** entre as últimas decisões binárias. B segue sem decisão.
- Tempo até entrega. **Mediana de 3 h**, calculada com 4 h e 2 h, em **2 protocolos com entrega**.
- Tempo ativo. **Mediana de 22,5 min (0,375 h)**, calculada com 30 e 15 min nos mesmos 2 protocolos.

Cada um dos cinco pares tabela/gráfico compartilha os filtros de período, serviço e situação.

| Tabela | Gráfico | Conferência no recorte |
|---|---|---|
| Volume por dia | Linha | 4 e 0 |
| Serviço × situação | Barras empilhadas | 2 em SED10, 1 em SED04, 1 em SED07, distribuídos conforme o quadro acima |
| Pendências por motivo | Barras horizontais | 1 pendência documental aberta |
| Última decisão individual | Barras por decisão | 2 aprovadas, 1 reprovada, 0 pedidos de correção como decisão, 1 sem decisão |
| Tempo por serviço | Colunas de medianas | SED10 240/30 min, SED07 120/15 min, SED04 sem amostra de entrega |

No filtro SED10 + Respondida, a pendência documental é 0/1. No filtro SED04 + Respondida, a amostra é vazia e as taxas têm denominador zero, exibido como “não calculável”. As cinco visualizações e os filtros ainda serão executados na aplicação.

## Uso no Windows

O ZIP contém a pasta `tests/qa01/`. Extraia na raiz de `D:\Projetos\DESAFIO-FINAL-FIC` enquanto estiver na branch `test/3-qa01-fixtures-gabaritos`. Se a pasta já existir, confira os arquivos antes de mesclar.

Para validar a versão do pacote, use Python 3.10 ou mais recente. O verificador usa apenas a biblioteca padrão.

```powershell
Set-Location -LiteralPath 'D:\Projetos\DESAFIO-FINAL-FIC'
python .\tests\qa01\validar_offline.py
```

Na matriz, `Não executado` significa que o caso ainda não rodou no aplicativo. Na execução de cada frente, registre data, versão da aplicação, saída observada, situação e referência à evidência sanitizada. O relatório de validação do pacote contém apenas verificações locais. O WAV `QA-ENT-02` tem fala sintética com pronúncia aproximada. O `QA-ENT-12` é uma amostra complementar com a mesma frase. A QA01 avalia o registro da escuta desta rodada antes de autorizar o WAV para a validação da transcrição no teste da aplicação. [Registro da IA03](../../evidencias/IA03/execucao.md#ajuste-de-escuta-solicitado-para-esta-rodada)

## Materiais de referência

- `01-enunciado/projeto_final.pdf`, páginas 4–6, requisitos RF01–RF12 e organização do acervo.
- `02-propostas/projeto_final_seduc_mt.pdf`, seção 7, quatro protocolos e seis resultados de referência.
- A Issue #3 referencia os testes dos desafios de Python, IA Generativa 8–14 e Agentes 2–7. A revisão da equipe pode registrar os exemplos das aulas que forem usados nos testes. [Issue #3](https://github.com/YLFranco/DESAFIO-FINAL-FIC/issues/3)
