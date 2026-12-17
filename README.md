# Platform Services

The common backend services most products need (users, notifications, payments, orders and search), built in Python and grown one release at a time. Each release adds one system design concept, puts it under load until it breaks, and measures the fix.

> **Status:** Phase 0, project setup. The local stack runs with a placeholder app; no services yet.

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
infra/       Docker Compose, Prometheus and Grafana configuration
loadtests/   k6 scripts for each release
docs/        Design notes and baseline numbers
```

## Getting started

Prerequisites: [uv](https://docs.astral.sh/uv/), Docker (Docker Desktop, OrbStack, or Colima), and [k6](https://k6.io/) for load tests.

```bash
git clone https://github.com/SaiPraneeth2509/platform-services.git
cd platform-services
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
| `monitoring` | Prometheus | http://localhost:9090 |
| `monitoring` | Grafana | http://localhost:3000 (`admin` / `admin`) |

These are local development logins, and every port is bound to `127.0.0.1`.

Stop the stack and keep its data (add `-v` to delete the data too):

```bash
docker compose -f infra/docker-compose.yml --profile "*" down
```

## Development

```bash
make check     # lint, types, module boundaries and tests; needs Docker running
make format    # fix formatting and simple lint errors
make migrate   # apply database migrations to the local Postgres
```
