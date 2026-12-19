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
- Connecting cost about four times as much as the query. This is the reason for a connection pool: reused connections pay only the query's round trip. Rerun this test after Users v0 adds a pool.

Redis through the proxy (`localhost:16379`, no toxic): about 0.8 ms average with `redis-cli --latency`.
