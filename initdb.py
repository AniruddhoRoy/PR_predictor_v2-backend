"""Reset the MySQL database, run the schema, and add an admin and dummy plans."""

import os
from pathlib import Path
from uuid import uuid4

import pymysql
from argon2 import PasswordHasher
from dotenv import load_dotenv
from pymysql.constants import CLIENT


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
            cursor.execute(
                "INSERT INTO users (id, full_name, email, password_hash, is_admin) "
                "VALUES (%s, %s, %s, %s, TRUE)",
                (
                    str(uuid4()),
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

    print("Database reset, admin user created, and dummy plans added.")


if __name__ == "__main__":
    main()
