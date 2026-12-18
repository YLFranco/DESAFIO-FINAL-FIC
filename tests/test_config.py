"""Configuracao externa e erro antecipado para ambientes invalidos."""

import os
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from app.core.config import read_settings


class ConfigTests(unittest.TestCase):
    def test_commit_deploy_exige_sha_completo(self):
        with patch.dict(os.environ, {"EDUORIENTA_APP_COMMIT": "a" * 40}):
            self.assertEqual(read_settings().app_commit, "a" * 40)
        with patch.dict(os.environ, {"EDUORIENTA_APP_COMMIT": "invalido"}):
            with self.assertRaises(ValidationError):
                read_settings()

    def test_valores_do_processo_sao_lidos(self):
        with patch.dict(os.environ, {"EDUORIENTA_APP_ENV": "producao", "EDUORIENTA_APP_NAME": "API de teste"}):
            settings = read_settings()
        self.assertEqual(settings.app_env, "producao")
        self.assertEqual(settings.app_name, "API de teste")

    def test_ambiente_invalido_impede_inicio(self):
        with patch.dict(os.environ, {"EDUORIENTA_APP_ENV": "ambiente-inexistente"}):
            with self.assertRaises(ValidationError):
                read_settings()

    def test_nome_vazio_nao_e_aceito(self):
        with patch.dict(os.environ, {"EDUORIENTA_APP_NAME": "   "}):
            with self.assertRaises(ValidationError):
                read_settings()
