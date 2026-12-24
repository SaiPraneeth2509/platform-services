// Open-model load test for POST /v1/auth/login.
// Seed first: uv run --env-file .env python loadtests/users_seed.py
// Usage: k6 run -e RATE=8 loadtests/users_login.js
import { logIn, randomUser, requiredRate } from './lib/users.js';

const RATE = requiredRate();

export const options = {
  scenarios: {
    login: {
      executor: 'constant-arrival-rate', // open model, as in baseline.js
      rate: RATE,
      timeUnit: '1s',
      duration: '60s',
      // Logins are slow, so a backlog ties up VUs fast: 200 is 10 s of
      // backlog at 20/s. Past that, k6 drops requests and reports them.
      preAllocatedVUs: 200,
      maxVUs: 200,
    },
  },
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(50)', 'p(95)', 'p(99)'],
  // The design's pass criteria, for 8/s. Higher rates are meant to fail them:
  // they look for where login stops keeping up.
  thresholds: {
    http_req_duration: ['p(95)<200'],
    http_req_failed: ['rate<0.0001'],
    dropped_iterations: [`count<=${Math.floor(RATE * 60 * 0.001)}`],
  },
};

export default function () {
  logIn(randomUser());
}
