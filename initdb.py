"""Reset the database and add the admin, dummy plans, and configured Gemini model."""

import os
from pathlib import Path
from uuid import uuid4

import pymysql
from argon2 import PasswordHasher
from dotenv import load_dotenv
from pymysql.constants import CLIENT

from llm_api import GEMINI_SERVER_URL


def main():
    folder = Path(__file__).resolve().parent
    load_dotenv(folder / ".env")
    database = os.environ["MYSQL_DATABASE"].replace("`", "``")
    sql = (folder / "corrected_project_schema.sql").read_text(encoding="utf-8-sig")

    with pymysql.connect(
        host=os.environ["MYSQL_HOST"],
        port=int(os.environ["MYSQL_PORT"]),
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        charset="utf8mb4",  #! dont remove it
        autocommit=True,
        client_flag=CLIENT.MULTI_STATEMENTS,
    ) as connection:
        with connection.cursor() as cursor:
            # 1. Delete and recreate the database.
            cursor.execute(f"DROP DATABASE IF EXISTS `{database}`")
            cursor.execute(
                f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4"
            )
            cursor.execute(f"USE `{database}`")

            # 2. Run the SQL file.
            cursor.execute(sql)

            # 3. Create the admin user.
            admin_id = str(uuid4())
            cursor.execute(
                "INSERT INTO users (id, full_name, email, password_hash, is_admin) "
                "VALUES (%s, %s, %s, %s, TRUE)",
                (
                    admin_id,
                    "Aniruddho Roy",
                    "aniruddho71@gmail.com",
                    PasswordHasher().hash("LocalAdmin!9q2V7m4R"),
                ),
            )

            # 4. Add dummy plans.
            for name, added_limits, cost in [
                ("Hello", 10, "1.50"),
                ("Basic", 100, "9.99"),
                ("Pro", 1000, "29.99"),
            ]:
                cursor.execute(
                    "INSERT INTO plans (id, name, added_limits, cost, currency, status) "
                    "VALUES (%s, %s, %s, %s, 'USD', 'active')",
                    (str(uuid4()), name, added_limits, cost),
                )

            # 5. Add the admin's shared Gemini model when configured in .env.
            if os.environ.get("GEMINI_TOKEN") and os.environ.get("GEMINI_MODEL"):
                cursor.execute(
                    "INSERT INTO llms (id, owner_id, model, server_url, api_key) VALUES (%s, %s, %s, %s, %s)",
                    (str(uuid4()), admin_id, os.environ["GEMINI_MODEL"], GEMINI_SERVER_URL, os.environ["GEMINI_TOKEN"]),
                )

    print("Database reset, admin and plans added, and Gemini configured when available.")


if __name__ == "__main__":
    main()
