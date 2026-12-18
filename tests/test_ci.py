"""Regressoes da validacao de exports e estilo executada no CI."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from scripts.check_repository import check_python, check_repository, validate_workflow


def workflow():
    return {
        "name": "Fluxo sintetico de teste",
        "nodes": [
            {"id": "inicio", "name": "Inicio", "type": "n8n-nodes-base.manualTrigger",
             "typeVersion": 1, "position": [0, 0], "parameters": {}},
            {"id": "consulta", "name": "Consulta", "type": "n8n-nodes-base.httpRequest",
             "typeVersion": 4.2, "position": [200, 0], "parameters": {}},
        ],
        "connections": {"Inicio": {"main": [[{"node": "Consulta", "type": "main", "index": 0}]]}},
        "pinData": {},
    }


class WorkflowChecksTests(unittest.TestCase):
    def test_accepts_valid_structure_and_credential_references(self):
        value = workflow()
        value["nodes"][1]["credentials"] = {"httpHeaderAuth": {"id": "referencia", "name": "Nome no n8n"}}
        self.assertEqual(validate_workflow(value), [])

    def test_accepts_environment_expression_without_secret(self):
        value = workflow()
        value["nodes"][1]["parameters"] = {
            "headerParameters": {"parameters": [{"name": "Authorization", "value": "={{ $env.API_TOKEN }}"}]},
        }
        self.assertEqual(validate_workflow(value), [])

    def test_rejects_dangling_connection(self):
        value = workflow()
        value["connections"]["Inicio"]["main"][0][0]["node"] = "Ausente"
        self.assertTrue(validate_workflow(value))

    def test_rejects_wrong_connection_type_and_non_finite_version(self):
        value = workflow()
        value["connections"]["Inicio"]["main"][0][0]["node"] = []
        value["nodes"][0]["typeVersion"] = 10 ** 500
        self.assertTrue(validate_workflow(value))

    def test_rejects_duplicate_nodes_and_invalid_indexes(self):
        value = workflow()
        value["nodes"].append(deepcopy(value["nodes"][0]))
        value["connections"]["Inicio"]["main"][0][0]["index"] = True
        self.assertGreaterEqual(len(validate_workflow(value)), 3)

    def test_rejects_exported_credential_values(self):
        value = workflow()
        value["nodes"][1]["credentials"] = {"httpHeaderAuth": {"id": "ref", "data": {"value": "ficticio"}}}
        self.assertTrue(validate_workflow(value))

    def test_rejects_literal_header_without_printing_its_value(self):
        value = workflow()
        sensitive = "valor-ficticio-para-regressao"
        value["nodes"][1]["parameters"] = {"parameters": [{"name": "Authorization", "value": sensitive}]}
        errors = validate_workflow(value)
        self.assertTrue(errors)
        self.assertNotIn(sensitive, " ".join(errors))

    def test_rejects_literal_api_key_and_known_token_patterns(self):
        for parameters in ({"api_key": "ficticio"}, {"text": "Bearer ficticio123456789"}):
            with self.subTest(parameters=parameters):
                value = workflow()
                value["nodes"][1]["parameters"] = parameters
                self.assertTrue(validate_workflow(value))

    def test_rejects_url_credentials_and_secret_query(self):
        for url in ("https://usuario:senha@example.invalid/recurso", "https://example.invalid/?api_key=ficticio"):
            with self.subTest(url=url):
                value = workflow()
                value["nodes"][1]["parameters"] = {"url": url}
                self.assertTrue(validate_workflow(value))

    def test_rejects_pinned_execution_data_and_static_state(self):
        for key in ("pinData", "staticData"):
            with self.subTest(key=key):
                value = workflow()
                value[key] = {"dado": "ficticio"}
                self.assertTrue(validate_workflow(value))

    def test_rejects_credential_export_instead_of_workflow(self):
        self.assertTrue(validate_workflow([{"name": "Credencial sintetica", "data": {}}]))

    def test_rejects_missing_nodes_and_malformed_connections(self):
        for value in ({}, {"name": "x", "nodes": [], "connections": {}},
                      {"name": "x", "nodes": workflow()["nodes"], "connections": []}):
            with self.subTest(value=value):
                self.assertTrue(validate_workflow(value))


class RepositoryChecksTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_counts_exports_and_python_without_importing_or_executing_them(self):
        self.write("scripts/exemplo.py", "raise RuntimeError('nao executar')\n")
        self.write("workflows/n8n/subpasta/exemplo.json", json.dumps(workflow()))
        self.assertEqual(check_repository(self.root), ([], 1, 1))

    def test_absent_exports_are_counted_as_zero(self):
        self.write("app/exemplo.py", "valor = 1\n")
        self.assertEqual(check_repository(self.root), ([], 1, 0))

    def test_rejects_duplicate_json_keys_nan_and_invalid_json(self):
        for text in ('{"name":"A", "name":"B"}', '{"x":NaN}', '{'):
            with self.subTest(text=text):
                self.write("workflows/n8n/exemplo.json", text)
                errors, _, count = check_repository(self.root)
                self.assertTrue(errors)
                self.assertEqual(count, 1)

    def test_rejects_python_syntax_and_whitespace(self):
        for source in ("if True\n", "valor = 1 \n", "if True:\n\tpass\n", "valor = 1"):
            with self.subTest(source=source):
                path = self.write("app/exemplo.py", source)
                self.assertTrue(check_python(path))


if __name__ == "__main__":
    unittest.main()
