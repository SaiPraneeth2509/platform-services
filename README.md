# Platform Services

The common backend services most products need (users, notifications, payments, orders and search), built in Python and grown one release at a time. Each release adds one system design concept, puts it under load until it breaks, and measures the fix.

> **Status:** Users v2: sign-up, login, logout and profile endpoints, with profile reads cached in Redis. The other services are planned.

## What this project covers

| Service | Concepts it teaches |
| --- | --- |
| Users | Authentication, caching, rate limiting, read replicas, events |
| Notifications | Queues, retries, backoff, dead-letter handling |
| Payments | Idempotency, the outbox pattern, reconciliation, locking |
| Orders | Transactions across modules, sagas, consistency |
| Search | Indexing, full-text search, read-heavy scaling |
| Gateway | Routing, authentication at the edge, rate limits |

The system starts as a **modular monolith**: one app with one module per service. Each module owns its own Postgres schema and talks to other modules only through public interfaces or events. A module is pulled out into its own service only when a release's problem calls for it.

## How every release works

1. **Design**: write down the problem, the target numbers, and the options.
2. **Build** the smallest version that meets the target.
3. **Break it** with k6 load tests and injected faults (Toxiproxy).
4. **Measure** p50, p95 and p99 latency, throughput, and error rate in Grafana, before and after.

## Tech stack

| Area | Tools |
| --- | --- |
| Language and API | Python 3.13, FastAPI, Uvicorn |
| Data | PostgreSQL 16 (SQLAlchemy 2.0 async, asyncpg, Alembic), Redis; Kafka later |
| Quality | uv, Ruff, mypy (strict), pytest with testcontainers, import-linter |
| Observability | Prometheus, Grafana, structured JSON logs |
| Load and faults | k6, Toxiproxy |
| Runtime and CI | Docker Compose, GitHub Actions |

## Repository layout

```
app/         Modular monolith: one package per service module
gateway/     API gateway in front of every service
migrations/  Database migrations: one folder per module, one Postgres schema each
tests/       Tests, including ones that run against a real Postgres
infra/       Docker Compose, Prometheus, Grafana and Toxiproxy configuration
loadtests/   k6 scripts for each release
docs/        Design notes and baseline numbers
```

## Getting started

Prerequisites: [uv](https://docs.astral.sh/uv/), Docker (Docker Desktop, OrbStack, or Colima), and [k6](https://k6.io/) for load tests.

```bash
git clone https://github.com/SaiPraneeth2509/platform-services.git
cd platform-services
```

Create your `.env` with a random token-signing secret. Git ignores `.env`, so the secret is never committed:

```bash
cp .env.example .env
sed -i '' "s/^JWT_SECRET=.*/JWT_SECRET=$(openssl rand -hex 32)/" .env  # on Linux: sed -i "..."
```

Start the local stack and wait until every container is healthy:

```bash
docker compose -f infra/docker-compose.yml --profile core --profile monitoring up -d --build --wait
```

| Profile | Service | Address |
| --- | --- | --- |
| `core` | App | http://localhost:8000 (API docs at `/docs`) |
| `core` | PostgreSQL | `localhost:5432` (user and database `platform`, password `platform_dev`) |
| `core` | Redis | `localhost:6379` |
| `core` | RabbitMQ | `localhost:5672` (AMQP), http://localhost:15672 (management page, `platform` / `platform_dev`) |
| `core` | Fake email provider | http://localhost:8025 (`/control` and `/stats`; see `fakes/email_provider.py`) |
| `monitoring` | Prometheus | http://localhost:9090 |
| `monitoring` | Grafana | http://localhost:3000 (`admin` / `admin`) |
| `faults` | Toxiproxy | http://localhost:8474 (API), `localhost:15432` (PostgreSQL), `localhost:16379` (Redis), `localhost:35672` (RabbitMQ), http://localhost:18025 (fake email provider) |

These are local development logins, and every port is bound to `127.0.0.1`.

Grafana also loads three alert rules for the app (restarted, down, memory above 80% of its limit). They show at http://localhost:3000/alerting/list; nothing is sent by email or chat.


## Try the Users API

With the stack running, sign up, log in, and read your profile. The access token lasts 15 minutes.

```bash
curl -s -X POST localhost:8000/v1/users -H 'Content-Type: application/json' \
  -d '{"email": "ana@example.com", "password": "correct horse battery", "display_name": "Ana"}'

TOKEN=$(curl -s -X POST localhost:8000/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email": "ana@example.com", "password": "correct horse battery"}' \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])")

curl -s localhost:8000/v1/users/me -H "Authorization: Bearer $TOKEN"
```

Login also returns a `refresh_token`. Swap it for a new pair before the access token runs out, and log out when you're done:

```bash
curl -s -X POST localhost:8000/v1/auth/refresh -H 'Content-Type: application/json' \
  -d '{"refresh_token": "<the refresh_token from login>"}'

curl -s -X POST localhost:8000/v1/auth/logout -H "Authorization: Bearer $TOKEN"
```

Each refresh token works once: using one again ends its session. `POST /v1/auth/logout-all` ends every session of the user.

Change your display name with `PATCH /v1/users/me`. Every endpoint, with request and response shapes, is listed at http://localhost:8000/docs.

Stop the stack and keep its data (add `-v` to delete the data too):

```bash
docker compose -f infra/docker-compose.yml --profile "*" down
```

## Injecting faults

[Toxiproxy](https://github.com/Shopify/toxiproxy) sits in front of PostgreSQL, Redis, RabbitMQ and the fake email provider, and can slow or break their connections. Only clients that connect through ports `15432`, `16379`, `35672` and `18025` are affected. The app does not use the proxy by default.

Start it along with the core services:

```bash
docker compose -f infra/docker-compose.yml --profile core --profile faults up -d --wait
```

Add a toxic, here 500 ms of latency on Redis responses:

```bash
docker exec platform-services-toxiproxy-1 /toxiproxy-cli toxic add -n slow -t latency -a latency=500 redis
```

See the active toxics, then remove it:

```bash
docker exec platform-services-toxiproxy-1 /toxiproxy-cli inspect redis
docker exec platform-services-toxiproxy-1 /toxiproxy-cli toxic remove -n slow redis
```

## Development

```bash
make check     # lint, types, module boundaries and tests; needs Docker running
make format    # fix formatting and simple lint errors
make migrate   # apply database migrations to the local Postgres
```
