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

The script reads the MySQL connection details from `.env`, recreates the
configured database, runs `corrected_project_schema.sql`, and inserts the admin.
The SQL file contains the table definitions; database creation is handled by
Python. Six foreign keys in `messages` and `tasks` use `ON UPDATE RESTRICT` to
comply with [MySQL's CHECK constraint restrictions](https://dev.mysql.com/worklog/task/?id=929).

### Development admin account

Every reset creates this account in `users` with `is_admin = TRUE`:

- Name: `Aniruddho Roy`
- Email: `aniruddho71@gmail.com`
- Password: `LocalAdmin!9q2V7m4R`

Only an [Argon2id password hash](https://argon2-cffi.readthedocs.io/en/stable/howto.html)
is stored in MySQL. To change the admin credentials, edit the admin insert in
`initdb.py` and update this README.
