import json
import os
import ssl
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from database import connection_settings
from llm_api import generate_text

with patch.dict(os.environ, {"JWT_SECRET": "unit-test-secret"}):
    from routes.llms import CreateModel, ModelResponse, SharedModelResponse, UpdateModel, public_model


class DatabaseSettingsTests(unittest.TestCase):
    def test_url_takes_priority_and_decodes_credentials(self):
        with patch.dict(os.environ, {
            "DATABASE_URL": "mysql://test%40user:p%40ss%2Fword@db.example:26458/defaultdb?ssl-mode=REQUIRED",
            "MYSQL_HOST": "wrong-local-host",
        }, clear=True):
            settings = connection_settings()
        self.assertEqual(settings["host"], "db.example")
        self.assertEqual(settings["port"], 26458)
        self.assertEqual(settings["user"], "test@user")
        self.assertEqual(settings["password"], "p@ss/word")
        self.assertEqual(settings["database"], "defaultdb")
        self.assertIsInstance(settings["ssl"], ssl.SSLContext)
        self.assertEqual(settings["ssl"].verify_mode, ssl.CERT_NONE)

    def test_local_compose_can_disable_the_url(self):
        with patch.dict(os.environ, {
            "DATABASE_URL": "", "MYSQL_HOST": "mysql", "MYSQL_PORT": "3306",
            "MYSQL_USER": "local", "MYSQL_PASSWORD": "test", "MYSQL_DATABASE": "localdb",
        }, clear=True):
            settings = connection_settings()
        self.assertEqual(settings["host"], "mysql")
        self.assertEqual(settings["database"], "localdb")
        self.assertTrue(settings["ssl_disabled"])

    def test_cloud_url_defaults_to_tls(self):
        with patch.dict(os.environ, {"DATABASE_URL": "mysql://user:pass@db.example/app"}, clear=True):
            settings = connection_settings()
        self.assertEqual(settings["port"], 3306)
        self.assertIsInstance(settings["ssl"], ssl.SSLContext)

    def test_certificate_verification_can_be_enabled(self):
        with patch.dict(os.environ, {
            "DATABASE_URL": "mysql://user:pass@db.example/app?ssl-mode=VERIFY_IDENTITY",
        }, clear=True):
            settings = connection_settings()
        self.assertTrue(settings["ssl"].check_hostname)
        self.assertEqual(settings["ssl"].verify_mode, ssl.CERT_REQUIRED)

    def test_bad_urls_and_ssl_modes_fail_without_exposing_the_password(self):
        for url in (
            "postgres://user:private-password@db.example/app",
            "mysql://user:private-password@db.example",
            "mysql://user:private-password@db.example/app?ssl-mode=typo",
        ):
            with self.subTest(url=url), patch.dict(os.environ, {"DATABASE_URL": url}, clear=True):
                with self.assertRaises(ValueError) as error:
                    connection_settings()
                self.assertNotIn("private-password", str(error.exception))


class ModelConfigurationTests(unittest.TestCase):
    settings = {"model": "provider-model-id", "server_url": "https://provider.example/v1"}

    def test_configured_gemini_tokens_preserve_legacy_and_unique_extra_keys(self):
        from initdb import configured_gemini_tokens

        cases = [
            ({}, []),
            ({"GEMINI_TOKEN": " legacy-key "}, ["legacy-key"]),
            ({"GEMINI_TOKENS": " key-a, key-b, key-a, , key-c "}, ["key-a", "key-b", "key-c"]),
            ({"GEMINI_TOKEN": " legacy-key ",
              "GEMINI_TOKENS": "key-a,key-b, key-c, key-d,key-e,legacy-key,key-a, ,"},
             ["legacy-key", "key-a", "key-b", "key-c", "key-d", "key-e"]),
            ({"GEMINI_TOKEN": " ", "GEMINI_TOKENS": " , , "}, []),
        ]
        for index, (environment, expected) in enumerate(cases):
            with self.subTest(case=index), patch.dict(os.environ, environment, clear=True):
                self.assertEqual(configured_gemini_tokens(), expected)

    def test_display_name_does_not_replace_provider_model_in_request(self):
        llm = {**self.settings, "name": "My SQL assistant", "api_key": "test-api-key"}
        with patch("llm_api.http.client.HTTPSConnection") as connect:
            connection = connect.return_value
            response = connection.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps({"choices": [{"message": {"content": "SELECT 1"}}]}).encode()
            self.assertEqual(generate_text(llm, "List products", "Return SQL"), "SELECT 1")
            request = connection.request.call_args
            payload = json.loads(request.kwargs["body"])
            self.assertEqual(payload["model"], "provider-model-id")
            self.assertNotIn("name", payload)
            self.assertNotIn("My SQL assistant", request.kwargs["body"].decode())
            self.assertEqual(payload["messages"], [
                {"role": "system", "content": "Return SQL"},
                {"role": "user", "content": "List products"},
            ])
            connection.close.assert_called_once()

    def test_input_name_is_optional_for_older_clients_and_independent_of_model(self):
        for model_type in (CreateModel, UpdateModel):
            with self.subTest(model_type=model_type.__name__):
                legacy = model_type(**self.settings)
                self.assertIsNone(legacy.name)
                self.assertEqual(legacy.model, "provider-model-id")
                named = model_type(**self.settings, name="My SQL assistant")
                self.assertEqual(named.name, "My SQL assistant")
                self.assertEqual(named.model, "provider-model-id")

    def test_own_and_shared_responses_include_names_without_leaking_keys(self):
        row = {**self.settings, "id": "model-1", "owner_id": "owner-1", "name": "My SQL assistant",
               "api_key": "private-api-key", "is_active": True, "is_shared": True,
               "created_at": "2026-11-26T12:00:00", "updated_at": "2026-11-26T12:00:00"}
        own = public_model(row, {"id": "owner-1"}).model_dump(mode="json")
        shared = public_model(row, {"id": "another-user"}).model_dump(mode="json")
        for result in (own, shared):
            self.assertEqual(result["name"], "My SQL assistant")
            self.assertEqual(result["model"], "provider-model-id")
            self.assertNotIn("api_key", result)
            self.assertNotIn("private-api-key", json.dumps(result))
        self.assertIn("server_url", own)
        self.assertNotIn("server_url", shared)
        self.assertNotIn("owner_id", shared)
        self.assertNotIn("created_at", shared)

    def test_response_name_is_required(self):
        row = {**self.settings, "id": "model-1", "owner_id": "owner-1", "is_active": True,
               "is_shared": True, "created_at": "2026-11-26T12:00:00", "updated_at": "2026-11-26T12:00:00"}
        for model_type in (ModelResponse, SharedModelResponse):
            with self.subTest(model_type=model_type.__name__), self.assertRaises(ValidationError):
                model_type.model_validate(row)


if __name__ == "__main__":
    unittest.main()
