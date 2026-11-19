import os
import ssl
import unittest
from unittest.mock import patch

from database import connection_settings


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


if __name__ == "__main__":
    unittest.main()
