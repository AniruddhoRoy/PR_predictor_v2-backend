"""Drop the configured MySQL database, reload the supplied schema, and seed an admin."""

import argparse
import os
import re
from pathlib import Path
from uuid import uuid4

from argon2 import PasswordHasher
from dotenv import load_dotenv
import pymysql
from pymysql.constants import CLIENT


PROJECT_DIR = Path(__file__).resolve().parent
SCHEMA_FILE = PROJECT_DIR / "corrected_project_schema.sql"
DEFAULT_ADMIN_NAME = "Aniruddho Roy"
DEFAULT_ADMIN_EMAIL = "aniruddho71@gmail.com"
DEFAULT_ADMIN_PASSWORD = "LocalAdmin!9q2V7m4R"
SYSTEM_DATABASES = {"mysql", "sys", "information_schema", "performance_schema"}
CHECKED_FOREIGN_KEYS = (
    "fk_messages_receiver",
    "fk_messages_project",
    "fk_tasks_assignee",
    "fk_tasks_project",
    "fk_tasks_repo_project",
    "fk_tasks_project_member",
)


def required_setting(name: str, default: str | None = None) -> str:
    value = os.getenv(name, default)
    if not value:
        raise ValueError(f"Set {name} in .env or the environment.")
    return value


def prepare_schema(schema_path: Path, database: str) -> str:
    """Retarget the supplied schema and make its checked foreign keys compatible."""
    if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", database):
        raise ValueError("MYSQL_DATABASE must contain 1-64 letters, digits, or underscores.")
    if database.lower() in SYSTEM_DATABASES:
        raise ValueError("Refusing to reset a MySQL system database.")

    schema = schema_path.read_text(encoding="utf-8-sig")
    schema, create_count = re.subn(
        r"(?im)^CREATE DATABASE IF NOT EXISTS project_workspace\b",
        f"CREATE DATABASE IF NOT EXISTS `{database}`",
        schema,
    )
    schema, use_count = re.subn(
        r"(?im)^USE project_workspace;",
        f"USE `{database}`;",
        schema,
    )
    if create_count != 1 or use_count != 1:
        raise ValueError("The SQL file must contain the supplied project_workspace database declarations.")

    # MySQL rejects cascading updates on columns used by CHECK constraints.
    # Keep those checks and foreign keys, but restrict changes to referenced IDs.
    for constraint in CHECKED_FOREIGN_KEYS:
        schema = re.sub(
            rf"(\bCONSTRAINT {constraint} FOREIGN KEY \([^)]+\)"
            r"\s+REFERENCES \w+ \([^)]+\) ON DELETE RESTRICT ON UPDATE )CASCADE\b",
            r"\g<1>RESTRICT",
            schema,
        )
    return schema


def initialize_database(schema_path: Path = SCHEMA_FILE) -> None:
    load_dotenv(PROJECT_DIR / ".env")
    database = required_setting("MYSQL_DATABASE")
    schema = prepare_schema(schema_path, database)
    host = required_setting("MYSQL_HOST", "127.0.0.1")
    port = int(required_setting("MYSQL_PORT", "3308"))
    if not 1 <= port <= 65535:
        raise ValueError("MYSQL_PORT must be between 1 and 65535.")
    user = required_setting("MYSQL_USER")
    password = required_setting("MYSQL_PASSWORD")
    admin_name = required_setting("ADMIN_NAME", DEFAULT_ADMIN_NAME).strip()
    admin_email = required_setting("ADMIN_EMAIL", DEFAULT_ADMIN_EMAIL).strip()
    admin_password = required_setting("ADMIN_PASSWORD", DEFAULT_ADMIN_PASSWORD)
    if not admin_name or len(admin_name) > 150:
        raise ValueError("ADMIN_NAME must contain 1-150 characters.")
    if not admin_email or len(admin_email) > 254 or "@" not in admin_email:
        raise ValueError("ADMIN_EMAIL must be an email address of at most 254 characters.")
    password_hash = PasswordHasher().hash(admin_password)

    with pymysql.connect(
        host=host,
        port=port,
        user=user,
        password=password,
        charset="utf8mb4",
        autocommit=True,
        client_flag=CLIENT.MULTI_STATEMENTS,
        init_command="SET time_zone = '+00:00'",
        connect_timeout=10,
        read_timeout=60,
        write_timeout=60,
    ) as connection:
        with connection.cursor() as cursor:
            print(f"Resetting database {database} at {host}:{port}...", flush=True)
            cursor.execute(f"DROP DATABASE IF EXISTS `{database}`")
            cursor.execute(schema)
            while cursor.nextset():
                pass
            cursor.execute(
                "INSERT INTO users (id, full_name, email, password_hash, is_admin) "
                "VALUES (%s, %s, %s, %s, TRUE)",
                (str(uuid4()), admin_name, admin_email, password_hash),
            )

    print(f"Database {database} initialized. Admin email: {admin_email}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sql", type=Path, default=SCHEMA_FILE, help="Path to the supplied SQL schema.")
    args = parser.parse_args()
    try:
        initialize_database(args.sql)
    except (OSError, ValueError, pymysql.MySQLError) as error:
        parser.exit(1, f"Database initialization failed: {error}\n")


if __name__ == "__main__":
    main()
