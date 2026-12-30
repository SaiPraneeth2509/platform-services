# Baseline: GET /health

The reference point for every later release. Each release reruns this test and compares against it.

## Setup

| | |
| --- | --- |
| Date | 2026-12-18 |
| Machine | Mac mini M6, 24 GB; containers in OrbStack; k6 runs natively on macOS |
| Commit | `ba71874` |
| App | 1 Uvicorn worker, container limited to 1 CPU and 512 MB |
| Endpoint | `GET /health` (no database) |
| Tool | k6, `constant-arrival-rate` (open model), 60 s per rate, 500 VUs |

## Method

Requests arrive at a fixed rate whatever the response time, as real traffic does. Rates go up step by step, one run each, with a 30 s pause between runs. Only one k6 run at a time.

A rate passes when all of these hold:

- 0% errors
- at most 0.1% of requests dropped (k6 had no free VU to send them)
- p99 under 5 ms

## Results

| Target/s | Achieved/s | p50 | p95 | p99 | Dropped | Errors | Run |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | 100 | 1.62 ms | 2.27 ms | 2.79 ms | 0 | 0 | 1 |
| 1,000 | 1,000 | 0.69 ms | 0.85 ms | 1.55 ms | 0 | 0 | 1 |
| 2,000 | 2,000 | 0.32 ms | 0.39 ms | 2.66 ms | 0 | 0 | 2 |
| 3,000 | 3,000 | 0.30 ms | 0.36 ms | 5.67 ms | 0 | 0 | 2 |
| 4,000 | 3,997 | 0.31 ms | 2.19 ms | 36.0 ms | 0 | 0 | 2 |
| 5,000 | 4,965 | 1.88 ms | 56.4 ms | 112 ms | 0.7% | 0 | 2 |
| 5,500 | 5,444 | 2.38 ms | 79.5 ms | 100 ms | 1.0% | 0 | 1 |
| 6,000 | 5,921 | 2.49 ms | 62.5 ms | 105 ms | 1.3% | 0 | 1 |
| 7,000 | 5,704 | 78.9 ms | 101 ms | 137 ms | 18% | 0 | 1 |

Run 1 started k6 with 50 VUs and added more during the test, which caused some drops on k6's side. Run 2 starts all 500 VUs up front. Run 1 also measured p99 at 3.28 ms for 3,000/s and 18.6 ms for 4,000/s, so p99 varies a lot between runs at these rates.

TODO: add App CPU from Grafana for each rate.

## Baseline

**2,000 requests/s with p99 2.7 ms.** 3,000/s is borderline: p99 was 3.3 ms in one run and 5.7 ms in another. Maximum throughput is about 5,900 requests/s.

## What happened past the baseline

- **3,000–4,000/s:** p50 unchanged, p99 rising to 36 ms at 4,000/s. Brief pauses create a backlog that clears slowly once the app is more than half busy.
- **5,000–6,000/s:** p95 above 50 ms and p99 above 100 ms; requests in progress spike to 400–500 about every 10 seconds.
- **7,000/s:** the app is saturated at about 5,700/s. All 500 VUs are busy, 18% of requests are dropped, and p50 is 79 ms.

## Bottleneck

The app's single CPU: it peaked near 1 core in Grafana, and throughput stopped rising while load kept increasing. Postgres and Redis are not involved, because `/health` doesn't use them.

## Conclusions

- Tail latency degrades well before throughput maxes out, so plan capacity well below the measured maximum.
- p99 at moderate load depends on rare pauses of about 50 ms, so it varies between runs. Repeat a run before trusting a borderline result.
- Low-rate latency is higher than mid-rate latency, because the idle machine is slow to respond. Compare releases at the same rates.
- Open question: what causes the pauses about every 10 seconds? Suspects are the Docker health check and Python garbage collection.

## Rerun with the app pinned (`cpuset`)

2026-12-24, 15:02–15:15, commit `372f541`. The fix in PR #12 replaced the app's 1-CPU quota (`cpus: "1.0"`) with pinning to one core (`cpuset`). This rerun checks whether that changed `/health`. Same machine, script and rates, 30 s between runs. It ran in a separate copy of the stack on other ports, with the app pinned to core 5 instead of core 2, while the main stack sat idle.

| Target/s | Achieved/s | p50 | p95 | p99 | Dropped | Errors | p99 before |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | 100 | 1.58 ms | 2.13 ms | 2.83 ms | 0 | 0 | 2.79 ms |
| 1,000 | 1,000 | 0.68 ms | 0.82 ms | 2.07 ms | 0 | 0 | 1.55 ms |
| 2,000 | 2,000 | 0.34 ms | 0.39 ms | 0.92 ms | 0 | 0 | 2.66 ms |
| 3,000 | 3,000 | 0.31 ms | 0.49 ms | 5.97 ms | 0 | 0 | 5.67 ms |
| 4,000 | 4,000 | 0.33 ms | 0.91 ms | 52.6 ms | 0 | 0 | 36.0 ms |
| 5,000 | 4,991 | 0.33 ms | 13.7 ms | 87.3 ms | 0.2% | 0 | 112 ms |
| 5,500 | 5,474 | 1.39 ms | 29.4 ms | 91.5 ms | 0.5% | 0 | 100 ms |
| 6,000 | 5,812 | 58.0 ms | 88.8 ms | 112 ms | 3.1% | 0 | 105 ms |
| 7,000 | 5,590 | 78.4 ms | 103 ms | 138 ms | 20% | 0 | 137 ms |

- **The baseline is unchanged: 2,000 requests/s**, p99 0.9 ms. 3,000/s is still borderline (p99 6.0 ms, just over 5 ms).
- **Maximum throughput is about the same:** about 5,800/s, against about 5,900/s before.
- **6,000/s is now past the limit, not just near it:** p50 58 ms against 2.5 ms before, and 3.1% dropped against 1.3%. One run each, so this may be run-to-run variation. If not, a likely reason is that the app's helper threads now share its one core instead of using spare cores.
- As expected: `/health` runs on one thread, so the quota's cuts to multi-threaded work, which slowed argon2, barely affect it. Later releases can compare with either table.

## How to rerun

```bash
docker compose -f infra/docker-compose.yml --profile core --profile monitoring up -d --build --wait
for r in 1000 2000 3000 4000 5000 5500 6000 7000; do
  k6 run -e RATE=$r loadtests/baseline.js | tee /tmp/baseline-$r.txt
  sleep 30
done
```

## Fault injection check (Toxiproxy)

2026-12-18. `psql` connecting to Postgres through Toxiproxy (`localhost:15432`) and running `select 1`, with and without a 500 ms latency toxic on Postgres's replies.

| | Query (`\timing`) | Whole command (`time`) |
| --- | --- | --- |
| No toxic | 1.2 ms | 0.03 s (0.16 s on the first, cold run) |
| 500 ms toxic | 508 ms | 2.62 s |

- The query paid the delay once, because it is one round trip.
- The whole command paid it about 5 times: about 4 round trips to connect (session start, encryption, password exchange), then the query.
- Connecting cost about four times as much as the query. This is the reason for a connection pool: reused connections pay only the query's round trip. Rerun after Users v0 added a pool: see the Users v0 section below.

Redis through the proxy (`localhost:16379`, no toxic): about 0.8 ms average with `redis-cli --latency`.

# Baseline: Users v0

The starting point for Users v1. Same machine and method as above: open model, 60 s per rate, 30 s between runs, one k6 run at a time.

| | |
| --- | --- |
| Date | 2026-12-24 |
| Commit | `a12348c` |
| App | 1 Uvicorn worker, 512 MB; pool 5 + 10. Before the fix: `cpus: "1.0"` (a CPU-time quota). After: pinned with `cpuset: "2"` |
| Data | 1,000 seeded users (`loadtests/users_seed.py`) |
| Scripts | `loadtests/users_login.js`, `users_profile.js`, `users_mixed.js` |

## Login (`POST /v1/auth/login`)

| Target/s | Succeeded | p50 | p95 | Failed | App |
| --- | --- | --- | --- | --- | --- |
| 2 | 120 of 120 | 227 ms | 238 ms | 0% | running |
| 3 | 180 of 180 | 178 ms | 228 ms | 0% | running |
| 4 | 56 of 185 | 47.8 s | 60 s (k6 timeout) | 70% | OOM-killed |
| 6 | 17 of 360 | — | 16.5 s | 95% | OOM-killed |
| 8 | 25 of 478 | — | 22.3 s | 95% | OOM-killed |

At 4/s the app was killed a few seconds after the run ended (k6 stops waiting after 60 s, but the app keeps working through its backlog), so the first 6/s run hit a dead app and was rerun.

## Get profile (`GET /v1/users/me`)

| Target/s | Served/s | p50 | p95 | p99 | Failed | Dropped |
| --- | --- | --- | --- | --- | --- | --- |
| 500 | 500 | 1.4 ms | 2.79 ms | 19.2 ms | 0 | 0 |
| 1,000 | 1,000 | 0.8 ms | 0.9 ms | 52.4 ms | 0 | 0 |
| 2,000 | ~1,546 | 313 ms | 961 ms | 1.55 s | 0 | 27,218 |

## Mixed: get profile at 500/s plus logins

| Logins/s | Profile p95 | Login p95 | Profile failed | App |
| --- | --- | --- | --- | --- |
| 4 | 61.5 ms | 102 ms | 0% | running |
| 16 | — | 33.5 s | 94% | OOM-killed |

At 16 logins/s, k6's profile p95 (372 ms) is left out: requests that failed at once count as 0 s and pull it down.

## Bottleneck

- **Login: memory, then CPU.** Each argon2 check allocates 64 MiB. Login holds its pooled connection while checking, so up to 15 run at once: 960 MiB against a 512 MiB limit. The kernel kills the app, and with no `restart:` policy it stays down.
- **CPU throttling.** `cpus: "1.0"` is a quota, not a core. argon2's 4 lanes spend it across several cores, then the whole container waits for the next 100 ms period. One check: 208 ms quota-limited, 59 ms pinned to one core. Even at 2–3 logins/s, p95 misses the 200 ms target.
- **Reads share the CPU with logins.** Threads keep argon2 off the event loop but add no CPU, so 4 logins/s raise profile p95 from 2.79 ms to 61.5 ms.

## After the login fix

2026-12-24, 12:02–12:25. The app was changed in three ways: at most one argon2 check runs at a time (an anyio `CapacityLimiter`), the app is pinned to one core (`cpuset`) instead of a CPU-time quota, and `restart: unless-stopped` is set. Same machine and scripts. The app was never restarted during these runs.

Unloaded login: about 60 ms, steady (before: medians of 104–194 ms).

| Login target/s | Served/s | p50 | p95 | p99 | Failed |
| --- | --- | --- | --- | --- | --- |
| 2 | 2 | 113 ms | 117 ms | 120 ms | 0% |
| 3 | 3 | 113 ms | 117 ms | 122 ms | 0% |
| 4 | 4 | 90 ms | 99 ms | 104 ms | 0% |
| 6 | 6 | 68 ms | 71 ms | 76 ms | 0% |
| 8 | 8 | 63 ms | 65 ms | 69 ms | 0% |
| 12 | 12 | 60 ms | 63 ms | 71 ms | 0% |
| 16 | 16 | 59 ms | 111 ms | 124 ms | 0% |
| 20 | ~16.4 | 6.8 s | 12.0 s | 12.1 s | 0% (23 dropped) |

| Profile target/s | Served/s | p50 | p95 | p99 | Dropped |
| --- | --- | --- | --- | --- | --- |
| 500 | 500 | 1.3 ms | 2.3 ms | 13.9 ms | 0 |
| 1,000 | 1,000 | 0.7 ms | 1.05 ms | 59 ms | 0 |
| 2,000 | ~1,629 | 296 ms | 927 ms | 1.49 s | 22,259 |

| Mixed: logins/s with 500 reads/s | Profile p95 | Login p95 | Failed | Profile dropped |
| --- | --- | --- | --- | --- |
| 4 | 75 ms | 87 ms | 0% | 0 |
| 8 | 79 ms | 86 ms | 0% | 0 |
| 16 | 8.3 s | 8.7 s | 0% | 68% |

- **Login now meets its target:** p95 65 ms at 8/s (before: 22.3 s, 95% failed). It tops out at about 16/s, as the design predicted, and past that it slows down instead of crashing.
- **Low rates are slower than middle ones** (113 ms at 2/s, 60 ms at 12/s): a pinned core that is often idle takes time to wake, as with `/health` above.
- **Still open: logins slow reads down.** They share one core, so 4–8 logins/s raise profile p95 from 2.3 ms to 75–79 ms, and 16 logins/s leave no room for reads. This is the measured starting point for a later release: more cores, or argon2 moved off the app's core.
- The `/health` baseline above was first measured with the old CPU quota. Rerun with the app pinned: unchanged at 2,000/s, maximum about 5,800/s. See "Rerun with the app pinned" in the `/health` section.

## Fault injection check, with the pool

2026-12-24. A second app container connected to Postgres through Toxiproxy, `GET /v1/users/me` six times in a row, with a 100 ms latency toxic on Postgres's replies. Each 100 ms is about one round trip.

| | One GET /me | Round trips |
| --- | --- | --- |
| No toxic | ~1.7 ms | — |
| Toxic, warm pool | ~520 ms (some 620–740 ms) | ~5 |
| Toxic, first request after a restart | ~1,790 ms | ~18 (connecting) |

- The pool works: only the first request pays the ~1.3 s of connecting. The 2026-12-18 check above predicted this.
- But a pooled read makes 5 round trips, not 1. Postgres's statement log shows `BEGIN; ROLLBACK` from `pool_pre_ping`, then `BEGIN; SELECT; ROLLBACK` for the read. Only the `SELECT` is needed. This is where Users v1 starts.
- The slower 620–740 ms requests probably landed on a pooled connection that hadn't run the query yet, so asyncpg had to prepare it first. Not confirmed.

## How to rerun

```bash
uv run --env-file .env python loadtests/users_seed.py
for r in 2 3 4 6 8; do k6 run -e RATE=$r loadtests/users_login.js | tee /tmp/users-login-$r.txt; sleep 20; docker compose -f infra/docker-compose.yml --profile core up -d --wait app; sleep 10; done
for r in 500 1000 2000; do k6 run -e RATE=$r loadtests/users_profile.js | tee /tmp/users-profile-$r.txt; sleep 30; done
for lr in 4 16; do k6 run -e LOGIN_RATE=$lr loadtests/users_mixed.js | tee /tmp/users-mixed-$lr.txt; sleep 20; docker compose -f infra/docker-compose.yml --profile core up -d --wait app; sleep 10; done
```

The 20 s wait before restarting gives a dying app time to be killed, so the next run doesn't start against a dead app.

# Baseline: Users v1

Users v1 caches profile reads in Redis (cache-aside, 5-minute TTL). Same machine and method as above: open model, 60 s per rate, 30 s between runs, one k6 run at a time.

| | |
| --- | --- |
| Date | 2026-12-28 |
| Commit | `522a0d8` for the ceiling, `31f189e` for the Redis fault runs |
| App | 1 Uvicorn worker, 512 MB, pinned with `cpuset: "2"`; pool 5 + 10; Redis timeouts 100 ms |
| Redis | 128 MB, `volatile-lru` |
| Data | 1,000 seeded users, and the profile test now reads all of them (Users v0 read 50) |
| Script | `loadtests/users_profile.js` |

## Get profile (`GET /v1/users/me`)

Hits and misses are from the app's `users_profile_cache_total` counter. CPU is from `docker stats` (100% = one core), median over each run's 60 s of load.

| Target/s | Served/s | p50 | p95 | p99 | Dropped | Hit ratio | App CPU |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 500 | 500 | 1.30 ms | 1.74 ms | 3.69 ms | 0 | 96.7% (cold) | 69% |
| 1,000 | 1,000 | 0.78 ms | 0.87 ms | 1.99 ms | 0 | 100% | 71% |
| 1,500 | 1,500 | 0.51 ms | 0.72 ms | 21.3 ms | 0 | 98.9% | 69% |
| 2,000 | 2,000 | 0.50 ms | 1.12 ms | 79.8 ms | 0 | 100% | 89% |
| 2,500 | ~2,497 | 6.1 ms | 84.9 ms | 157 ms | 198 | 98.9% | 108% |
| 3,000 | ~2,652 | 178 ms | 219 ms | 284 ms | 20,910 | 100% | 108% |
| 3,500 | ~2,543 | 187 ms | 224 ms | 306 ms | 57,412 | 98.9% | 108% |

0 failed requests at every rate. Postgres stayed under 3% CPU and Redis at 1–2%.

Before the cache, with the same 1,000-user script (2026-12-26): p95 46.9 ms at 1,500/s, and a maximum of about 1,605/s.

- **The maximum moved from about 1,605/s to about 2,500–2,650/s.** The app's core is still the limit, but a hit costs it about 0.38 ms, against about 0.62 ms for a database read.
- **Hit ratio 99.4% once warm.** It dips to 98.9% in every other run because each run reads all 1,000 users within a few seconds, so their copies expire together 5 minutes later, in the middle of the run after next.
- **Past the maximum there are no errors.** k6 drops what the app can't take.

## Redis down and Redis slow

2026-12-28, 10:14–10:18. The app's `REDIS_URL` pointed at Toxiproxy (`redis://toxiproxy:16379/0`) through a Compose override file, 500/s.

| | p50 | p95 | p99 | Served | Dropped | Cache errors |
| --- | --- | --- | --- | --- | --- | --- |
| Redis down (proxy disabled) | 1.57 ms | 1.92 ms | 6.97 ms | 30,002 of 30,002 | 0 | 2 per read |
| Redis slow (500 ms latency) | 204 ms | 226 ms | 276 ms | 30,001 of 30,001 | 0 | 2 per read |

- Both had 0 failed requests: every read fell back to Postgres.
- Slow costs about 200 ms per read: the `GET` and the `SET` each wait out the 100 ms timeout.
- **Before `31f189e`, Redis slow took reads down.** A miss held its Postgres connection while its `SET` waited out the timeout, so the 15 connections served only about 150 misses/s. At 500/s that gave p95 10.5 s, with 24,222 of 30,000 reads dropped. (Measured in a scratch copy on another core; same setup.) The fix returns the connection before the cache write.

## How to rerun

```bash
for r in 500 1000 1500 2000 2500 3000 3500; do k6 run -e RATE=$r loadtests/users_profile.js | tee /tmp/v1-profile-$r.txt; sleep 30; done
```

Redis faults: point the app at the proxy, then check it took effect. `toxiproxy` depends on Postgres and Redis, which are in the `core` profile, so every command that names it needs `--profile core` too. If the app still talks to Redis directly, the runs show cache hits and test nothing.

```bash
printf 'services:\n  app:\n    environment:\n      REDIS_URL: redis://toxiproxy:16379/0\n' > /tmp/redis-via-proxy.yml
docker compose -f infra/docker-compose.yml -f /tmp/redis-via-proxy.yml --profile core --profile monitoring --profile faults up -d --wait
docker exec platform-services-app-1 printenv REDIS_URL   # must be redis://toxiproxy:16379/0
T="docker exec platform-services-toxiproxy-1 /toxiproxy-cli"
$T toggle redis; k6 run -e RATE=500 loadtests/users_profile.js; $T toggle redis
$T toxic add -n slow -t latency -a latency=500 redis; k6 run -e RATE=500 loadtests/users_profile.js; $T toxic remove -n slow redis
docker compose -f infra/docker-compose.yml --profile core --profile monitoring up -d --wait   # back to direct Redis
docker compose -f infra/docker-compose.yml --profile core --profile faults stop toxiproxy
rm /tmp/redis-via-proxy.yml
```

# Baseline: Users v2

Users v2 adds sessions, refresh tokens and logout. Every request with a token now checks a Redis sorted set (`users:v2:revoked_sessions`, one `ZSCORE`) before the profile cache, and falls back to Postgres if Redis fails. Same machine and method as above.

| | |
| --- | --- |
| Date | 2026-12-29, 23:30–23:57 EST |
| Commit | `537d5eb` |
| App | 1 Uvicorn worker, 512 MB, pinned with `cpuset: "2"`; pool 5 + 10; Redis timeouts 100 ms |
| Redis | 128 MB, `volatile-lru`, AOF on (`appendfsync everysec`) |
| Data | 1,000 seeded users; each run's setup logs all of them in, creating 1,000 sessions |
| Script | `loadtests/users_profile.js` |

## Get profile (`GET /v1/users/me`)

Hits and misses are from `users_profile_cache_total`, and checks from `users_revocation_checks_total`. CPU is from `docker stats` (100% = one core), median over the run's 60 s of load; it was recorded for the 1,500/s rerun only.

| Target/s | Served/s | p50 | p95 | p99 | Dropped | Hit ratio | App CPU |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 500 | 500 | 1.33 ms | 1.89 ms | 5.13 ms | 0 | 96.7% (cold) | — |
| 1,000 | 1,000 | 0.78 ms | 0.88 ms | 2.01 ms | 0 | 100% | — |
| 1,500 | 1,500 | 0.55 ms | 7.64 ms | 61.5 ms | 0 | 98.9% | — |
| 1,500 (rerun, cold cache) | ~1,499 | 0.56 ms | 19.96 ms | 455 ms | 75 | 98.3% | 74% |
| 2,000 | 2,000 | 0.56 ms | 16.8 ms | 109 ms | 0 | 100% | — |
| 2,500 | ~2,218 | 214 ms | 256 ms | 334 ms | 16,921 | 98.7% | — |
| 3,000 | ~2,229 | 215 ms | 256 ms | 327 ms | 46,250 | 100% | — |

0 failed requests at every rate. Every read made exactly one revocation check, and none found a revoked session. Redis used 1–2% CPU and Postgres under 7%.

- **The maximum moved from about 2,650/s (v1) to about 2,230/s, about 16% lower.** The app's core is still the limit. A hit now costs it about 0.45 ms against v1's 0.38 ms; the difference is the revocation check's round trip.
- **Below the maximum the median is unchanged** (0.55 ms at 1,500/s, against v1's 0.51 ms).
- **The 1,500/s tails are cache misses arriving together.** In the first run, the copies cached during the 500/s run expired together mid-run (1,010 misses). The rerun started with every copy expired, so 1,000 users missed in the first second and queued for 15 Postgres connections. v1 had the same pattern (p99 21.3 ms at 1,500/s).
- **6 revocation checks fell back to Postgres at 2,500/s.** Redis was fine; the overloaded app took more than 100 ms to read the reply, so the check counted it as a timeout.

## Redis down

2026-12-29, 23:55–23:57 EST. The app's `REDIS_URL` pointed at Toxiproxy with the proxy disabled, 500/s.

| | p50 | p95 | p99 | Served | Dropped | Revocation fallbacks | Cache errors |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Users v1 (no check) | 1.57 ms | 1.92 ms | 6.97 ms | 30,002 of 30,002 | 0 | — | 2 per read |
| Users v2 | 1.63 ms | 2.91 ms | 65.3 ms | 30,000 of 30,000 | 0 | 30,000 (1 per read) | 60,000 (2 per read) |

- 0 failed requests: Postgres answered every revocation check and every profile read.
- Cache hits and `ok` checks stayed at 0, so the run went through the proxy.
- About 1 ms slower at p95 than v1, because each read now takes two database sessions (the check, then the profile).

## How to rerun

The same commands as Users v1, with the rates 500 to 3,000. If a run's `max` is about 28–30 s, Docker Desktop's VM froze during it (no requests finish and `docker stats` stops); rerun that rate.

```bash
for r in 500 1000 1500 2000 2500 3000; do k6 run -e RATE=$r loadtests/users_profile.js | tee /tmp/v2-profile-$r.txt; sleep 30; done
```

For Redis down, use the Users v1 fault commands, then check the counters: `users_revocation_checks_total{result="fallback"}` should rise by one per read and `users_profile_cache_total{result="hit"}` should not move.
