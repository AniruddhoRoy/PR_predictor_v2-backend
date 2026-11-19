import os
import ssl
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pymysql
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))


def connection_settings():
    url = os.environ.get("DATABASE_URL")
    if url:
        parsed = urlsplit(url)
        if parsed.scheme != "mysql" or not parsed.hostname or not parsed.username or not parsed.path.strip("/"):
            raise ValueError("DATABASE_URL must be a mysql://user:password@host:port/database URL")
        settings = {
            "host": parsed.hostname,
            "port": parsed.port or 3306,
            "user": unquote(parsed.username),
            "password": unquote(parsed.password or ""),
            "database": unquote(parsed.path.lstrip("/")),
        }
        ssl_mode = parse_qs(parsed.query).get("ssl-mode", ["REQUIRED"])[0].upper()
    else:
        settings = {
            "host": os.environ["MYSQL_HOST"],
            "port": int(os.environ["MYSQL_PORT"]),
            "user": os.environ["MYSQL_USER"],
            "password": os.environ["MYSQL_PASSWORD"],
            "database": os.environ["MYSQL_DATABASE"],
        }
        ssl_mode = os.environ.get("MYSQL_SSL_MODE", "DISABLED").upper()

    if ssl_mode == "REQUIRED":
        # Match MySQL's REQUIRED mode: encrypt the connection without a CA file.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        settings["ssl"] = context
    elif ssl_mode == "VERIFY_IDENTITY":
        settings["ssl"] = ssl.create_default_context(cafile=os.environ.get("MYSQL_SSL_CA"))
    elif ssl_mode == "DISABLED":
        settings["ssl_disabled"] = True
    else:
        raise ValueError("Use ssl-mode=REQUIRED, VERIFY_IDENTITY, or DISABLED")

    return {**settings, "charset": "utf8mb4", "autocommit": True, "connect_timeout": 10}


def get_db():
    with pymysql.connect(**connection_settings(), cursorclass=pymysql.cursors.DictCursor) as connection:
        yield connection
