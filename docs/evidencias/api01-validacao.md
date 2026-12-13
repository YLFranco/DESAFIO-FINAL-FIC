# API01 — Evidência de validação

Data de referência: **13/12/2026**. Ambiente: Windows, Python **3.12.14**, FastAPI **0.168.0**, Pydantic **2.14.4**.

## Resultado

| Verificação | Resultado |
| --- | --- |
| python -m unittest discover -s tests -v | **59 testes aprovados**, incluindo rotas HTTP reais em processo Uvicorn temporário |
| python scripts/export_contracts.py --check | **13 contratos v1.0.0 conferidos**, com JSON Schema e OpenAPI exportados |
| python -m pip check | Nenhuma dependência incompatível |
| python -m pip wheel --no-deps --no-build-isolation --wheel-dir dist . | Wheel 0.1.0 construído |
| Importação a partir do wheel e validação dos exemplos via importlib.resources | **13 exemplos incluídos e válidos**, sem carregar a árvore de fontes |

Os testes HTTP verificam o health check, configuração externa, catálogo, exemplos, JSON Schemas, OpenAPI e os erros 404/405/422. O servidor temporário é encerrado ao final da suíte.

Os testes de contrato cobrem campos ilegíveis/ausentes com null, origem dos oito formatos, fontes e ciclo, distinção entre revisão individual e gerencial, vínculo da aprovação ao artefato/protocolo/versão e projeção pública. As regressões verificam o bloqueio de fontes não aprovadas, preservação de cabeçalhos HTTP e coerência interna de taxas, contagens e amostras.

As fixtures preservam o significado da QA01: quatro protocolos distintos, um reenvio, taxas 1/2 e 2/3 e durações de 180 e 22,5 minutos. Metadados sintéticos são identificados; nenhuma credencial ou dado pessoal real foi utilizado.

## Limites desta evidência

Não comprova jornadas de persistência, login, isolamento de anexos em produção, OCR, RAG, workflows n8n, publicação ou restauração na VPS. Essas funcionalidades permanecem nas tarefas correspondentes. A revisão e o aceite das três frentes sobre os contratos devem ser registrados no PR da #2.

## Reprodução

Seguir a instalação do README e executar os comandos acima com o Python da .venv. As dependências de execução estão fixadas em requirements.txt e o backend de empacotamento em pyproject.toml.
