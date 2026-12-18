# Integração QA01 e IA01

Revisão em 13/12/2026, a pedido de André, para os PRs #36 e #37.

- API01 integrada na release: `794ebf4bc6346bcb8841891fa919541450cea875`.
- QA01 integrada pelo PR #36: `204b2646857e3e97e3e18b8b2cf73a7665a9d173`.
- IA01 revisada a partir de `ab0bc776f3316df1632c989149eb3047819a9a3e`.
- Conflito em `tests/__init__.py` resolvido com descrição comum à aplicação.
- Mapeamento entre catálogo interno e contratos públicos documentado, sem aprovar fontes.

Validação local, Python 3.12: 112 testes compartilhados (59 API01 + 53 IA01), seis verificações QA01, 13 esquemas com exportação conferida e validação estrutural do acervo sem erros. Os comandos reproduzíveis são:

```bash
python -B -m unittest discover -s tests
python -B tests/qa01/validar_offline.py
python -B scripts/export_contracts.py --check
python -B scripts/validar_acervo.py --estrutural
```

O ZIP controlado de SHA `c8c7438b3bf13cca5ead202cc2e4b6b1180110deb068b4b392c72f0d91420ae6` não estava disponível neste checkout. A validação binária integral anterior permanece atribuída à evidência do autor, sem nova execução nesta revisão. Nenhuma fonte foi autorizada: quinze pendentes e zero elegíveis. As jornadas futuras continuam pendentes na matriz QA01. CI e homologação não foram alegados como executados nesta revisão local.
