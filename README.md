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
