# PR Predictor API

A minimal FastAPI server with a health check and separate route modules.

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

## Routes

`app.py` sends requests to the matching module:

| Prefix | Module |
| --- | --- |
| `/auth` | `routes/auth.py` |
| `/user` | `routes/user.py` |
| `/support` | `routes/support.py` |
| `/projects` | `routes/projects.py` |
| `/llms` | `routes/llms.py` |
| `/conversation` | `routes/conversation.py` |
| `/queries` | `routes/queries.py` |
| `/task` | `routes/task.py` |
| `/plan` | `routes/plan.py` |
| `/redeem` | `routes/redeem.py` |

The `/auth` and `/plan` endpoints are described below. The other prefixes have a simple
GET endpoint returning their name, such as
`GET /user` returning `{"route": "user"}`. Add related endpoints inside each
module; for example, `@router.get("/profile")` in `routes/user.py` serves
`/user/profile`.

## Authentication

`routes/auth.py` contains the auth handlers and request models. `database.py`
opens a MySQL connection for each request. Start MySQL and initialize a fresh
database using the instructions below before using auth.

| Method | Endpoint | JSON body | Requires login |
| --- | --- | --- | --- |
| POST | `/auth/register` | `full_name`, `email`, `password` | No |
| POST | `/auth/login` | `email`, `password` | No |
| GET | `/auth/me` | None | Yes |
| PUT | `/auth/me` | `full_name`, `email` | Yes |
| POST | `/auth/change-password` | `current_password`, `new_password` | Yes |

Registration creates a regular user. Passwords must have 8-128 characters and
are stored as Argon2id hashes. Duplicate emails return HTTP 409. Profile updates
affect only the logged-in user and require both `full_name` and `email`.

Login returns `access_token`, `token_type`, and `expires_in` (3600 seconds).
Pass the token to protected endpoints using:

```http
Authorization: Bearer <access_token>
```

In `/docs`, call `/auth/login`, then paste the token into **Authorize**.
The signing key is `JWT_SECRET` in the ignored `.env` file. A random key has
been generated for this checkout. For a new checkout, generate one with
`python -c "import secrets; print(secrets.token_urlsafe(32))"` and add it as
`JWT_SECRET=...` in `.env` before starting the server.

To log out, discard the token on the client. Existing tokens remain valid
until their one-hour expiry, including after a password change.

## Plans

`routes/plan.py` uses plain SQL for basic plan operations:

| Method | Endpoint | Action | Access |
| --- | --- | --- | --- |
| GET | `/plan` | List plans | Public; admins can see inactive plans |
| GET | `/plan/{plan_id}` | Get one plan | Public; admins can see inactive plans |
| POST | `/plan` | Create a plan | Admin |
| PUT | `/plan/{plan_id}` | Update a plan | Admin |
| DELETE | `/plan/{plan_id}` | Delete a plan | Admin |
| POST | `/plan/{plan_id}/purchase` | Buy an active plan and increase the user's AI limit | Logged-in user |
| GET | `/plan/purchases` | List the logged-in user's purchases | Logged-in user |

For create and update, send JSON like this:

```json
{
  "name": "Starter",
  "added_limits": 50,
  "cost": 4.99,
  "currency": "USD",
  "status": "active"
}
```

`status` can be `active` or `inactive` and defaults to `active`. The other fields
are required. Limits must be positive, cost must be nonnegative with at most
two decimal places, and currency must be three uppercase letters.

Log in with the admin account and send its bearer token to create, update,
or delete plans. Missing plans return HTTP 404; duplicate names return HTTP 409.
For both GET endpoints, admins sending their bearer token can see active and
inactive plans. Regular users and requests without a token can see only active
plans; inactive plan details return HTTP 404. Invalid or expired bearer tokens
return HTTP 401. Admins can create, update, or delete inactive plans.

Deleting a plan preserves its purchases and automatically sets their `plan_id`
to `NULL`. Existing databases need this one-time schema update; no reset is needed:

```sql
ALTER TABLE purchases
  DROP FOREIGN KEY fk_purchases_plan,
  MODIFY plan_id CHAR(36) NULL;
ALTER TABLE purchases
  ADD CONSTRAINT fk_purchases_plan FOREIGN KEY (plan_id)
    REFERENCES plans (id) ON DELETE SET NULL ON UPDATE CASCADE;
```

Each run of `initdb.py` adds these dummy plans:

| Name | Added limits | Cost | Currency | Status |
| --- | --- | --- | --- | --- |
| Hello | 10 | 1.50 | USD | active |
| Basic | 100 | 9.99 | USD | active |
| Pro | 1000 | 29.99 | USD | active |

### Purchase a plan

Send `POST /plan/{plan_id}/purchase` with your bearer token. No request body is
needed. The user comes from the token, and the price, currency, and added limits
come from the database. Only active plans can be purchased, including by admins.

This basic flow records the purchase immediately as `paid`; no payment gateway
is connected. Each successful request creates a new purchase and increases
`ai_use_limits.usage_limit` by the plan's `added_limits`. The first purchase
creates the user's limit row if it does not exist.

The handler uses `db.begin()`, `db.commit()`, and `db.rollback()`: the purchase
and limit increase are saved together, or neither is saved. It locks the plan
while purchasing and increments the limit in SQL so concurrent purchases add up.

The response contains the purchase record and the new total:

```json
{
  "purchase": {
    "id": "purchase-uuid",
    "plan_id": "plan-uuid",
    "user_id": "user-uuid",
    "purchased_at": "2026-11-19T10:00:00",
    "amount_paid": 9.99,
    "currency": "USD",
    "status": "paid"
  },
  "usage_limit": 100
}
```

`GET /plan/purchases` returns only your own purchase history, including for
admins. Purchases remain visible after their plan is deleted, with `plan_id`
set to `null`.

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
`corrected_project_schema.sql`, creates the admin account below, and adds the
three dummy plans listed above.

```sh
python -m pip install -r requirements.txt
docker compose up -d --wait mysql
python initdb.py
```

The script reads the MySQL connection details from `.env`, recreates the
configured database, runs `corrected_project_schema.sql`, and inserts the admin
and dummy plans.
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
