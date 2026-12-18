"""Erros preservam o protocolo HTTP sem expor detalhes internos."""

import asyncio
import json
import unittest
from uuid import UUID

from starlette.exceptions import HTTPException
from starlette.requests import Request

from app.contracts.v1 import ErroV1
from app.core.errors import http_error_handler, unexpected_error_handler


class ErrorTests(unittest.TestCase):
    def request(self):
        return Request({"type": "http", "method": "GET", "path": "/teste"})

    def test_erro_inesperado_nao_expoe_excecao(self):
        response = asyncio.run(unexpected_error_handler(self.request(), RuntimeError("TOKEN-FICTICIO-INTERNO")))
        payload = json.loads(response.body)
        ErroV1.model_validate(payload)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(payload["codigo"], "ERRO_INTERNO")
        self.assertNotIn("TOKEN-FICTICIO-INTERNO", response.body.decode())
        self.assertNotIn("RuntimeError", response.body.decode())
        self.assertEqual(str(UUID(payload["correlacao_id"])), response.headers["X-Correlation-ID"])

    def test_cabecalho_do_protocolo_http_e_preservado(self):
        response = asyncio.run(http_error_handler(
            self.request(), HTTPException(405, headers={"Allow": "GET"})
        ))
        self.assertEqual(response.headers["Allow"], "GET")
        self.assertEqual(response.status_code, 405)
