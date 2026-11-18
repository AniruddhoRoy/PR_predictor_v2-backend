# PR Predictor API

A minimal FastAPI server with a health check.

## Run

```sh
python -m pip install -r requirements.txt
python run.py
```

The server listens at http://127.0.0.1:8000.

If that port is in use, choose another port using `PORT`. In PowerShell:

```powershell
$env:PORT = "8001"
python run.py
```

Use the chosen port in the URLs below.

## Health check

`GET /health` returns HTTP 200 with:

```json
{"status": "ok"}
```

Try it with `curl http://127.0.0.1:8000/health`.

Interactive API documentation is available at http://127.0.0.1:8000/docs.

## MySQL database

Docker Compose pins the official MySQL image to `mysql:8.4.13`. Connection
settings and generated passwords are in `.env`, directly below
`# things used in delete branch`.

```sh
docker compose up -d --wait mysql
```

- Host: `127.0.0.1`
- Port: `3308` (configured by `MYSQL_PORT` in `.env`)
- Database: `pr_predictor`
- User: `pr_predictor`
- Password: `MYSQL_PASSWORD` in `.env`

The `pr-predictor-delete` Compose project stores data in its own `mysql_data`
volume. Its health check runs `SELECT 1` using the database user.

Stop the database with `docker compose down`; the data volume is retained.
The database name, user, and passwords initialize an empty volume only.
The API health endpoint is independent of the database.

## Reset and initialize the database

**This deletes the entire database named by `MYSQL_DATABASE`, including all
existing tables and data.** It then loads all 20 tables from
`corrected_project_schema.sql` and creates the admin account below.

```sh
python -m pip install -r requirements.txt
docker compose up -d --wait mysql
python initdb.py
```

The script reads `.env` next to `initdb.py` and uses `MYSQL_HOST`, `MYSQL_PORT`,
`MYSQL_DATABASE`, `MYSQL_USER`, and `MYSQL_PASSWORD`. Shell environment variables
take precedence. The supplied SQL file is included unchanged; its
`project_workspace` database declarations are redirected to `MYSQL_DATABASE`
when executed (currently `pr_predictor`). The database user created by Compose
has the permissions required to drop and recreate that database.

The supplied schema has six foreign keys in `messages` and `tasks` whose
`ON UPDATE CASCADE` rules conflict with
[MySQL's CHECK constraint restrictions](https://dev.mysql.com/worklog/task/?id=929).
During import, the script changes those six rules to `ON UPDATE RESTRICT`.
All foreign keys and checks remain enforced, but referenced IDs cannot change
while those relationships exist. The original SQL file is not modified.

To select another copy of the supplied schema:

```sh
python initdb.py --sql "C:/Users/MADHOB/Downloads/corrected_project_schema.sql"
```

### Development admin account

Every reset creates this account in `users` with `is_admin = TRUE`:

- Name: `Aniruddho Roy`
- Email: `aniruddho71@gmail.com`
- Password: `LocalAdmin!9q2V7m4R`

Only an [Argon2id password hash](https://argon2-cffi.readthedocs.io/en/stable/howto.html)
is stored in MySQL. To override the account, set `ADMIN_NAME`, `ADMIN_EMAIL`,
and/or `ADMIN_PASSWORD` in `.env` before running the script. The current API
exposes the health check; an authentication endpoint has not been added yet.
