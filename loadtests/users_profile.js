// Open-model load test for GET /v1/users/me.
// Seed first: uv run --env-file .env python loadtests/users_seed.py
// Usage: k6 run -e RATE=500 loadtests/users_profile.js
import { SEEDED_USERS, mintTokens, readProfile, requiredRate } from './lib/users.js';

const RATE = requiredRate();
// Every seeded user, so a cache has to warm up for 1,000 users, not 50.
// Users v0's numbers were measured with 50.
const TOKENS = SEEDED_USERS;

export const options = {
  scenarios: {
    profile: {
      executor: 'constant-arrival-rate',
      rate: RATE,
      timeUnit: '1s',
      duration: '60s',
      preAllocatedVUs: 500,
      maxVUs: 500,
    },
  },
  // 1,000 logins before the test starts, one at a time: about 60 s.
  setupTimeout: '180s',
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(50)', 'p(95)', 'p(99)'],
  // The design's pass criteria, for 500/s. The {name:profile} filter leaves
  // out setup()'s logins, so they can't skew the profile numbers.
  thresholds: {
    'http_req_duration{name:profile}': ['p(95)<25'],
    'http_req_failed{name:profile}': ['rate<0.0001'],
    dropped_iterations: [`count<=${Math.floor(RATE * 60 * 0.001)}`],
  },
};

// Runs once, before the load starts. What it returns is passed to every
// iteration as `data`.
export function setup() {
  return { tokens: mintTokens(TOKENS) };
}

export default function (data) {
  readProfile(data.tokens);
}
