// Profile reads while logins run at the same time: do logins slow reads down?
// Seed first: uv run --env-file .env python loadtests/users_seed.py
// Usage: k6 run loadtests/users_mixed.js   (defaults: 500 reads/s, 16 logins/s)
//        k6 run -e PROFILE_RATE=500 -e LOGIN_RATE=4 loadtests/users_mixed.js
import { logIn, mintTokens, randomUser, readProfile } from './lib/users.js';

const PROFILE_RATE = Number(__ENV.PROFILE_RATE || 500);
const LOGIN_RATE = Number(__ENV.LOGIN_RATE || 16);

export const options = {
  // Two scenarios run side by side. Each calls its own function (exec), and
  // k6 tags every request with its scenario, so results can be split.
  scenarios: {
    profile: {
      executor: 'constant-arrival-rate',
      exec: 'profile',
      rate: PROFILE_RATE,
      timeUnit: '1s',
      duration: '60s',
      preAllocatedVUs: 500,
      maxVUs: 500,
    },
    login: {
      executor: 'constant-arrival-rate',
      exec: 'login',
      rate: LOGIN_RATE,
      timeUnit: '1s',
      duration: '60s',
      preAllocatedVUs: 200,
      maxVUs: 200,
    },
  },
  setupTimeout: '120s',
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(50)', 'p(95)', 'p(99)'],
  // Thresholds on each scenario, so the summary shows each one's numbers
  // separately. The profile target is the same as in users_profile.js.
  thresholds: {
    'http_req_duration{scenario:profile}': ['p(95)<25'],
    'http_req_failed{scenario:profile}': ['rate<0.0001'],
    'http_req_duration{scenario:login}': ['p(95)<200'],
    'dropped_iterations{scenario:profile}': [`count<=${Math.floor(PROFILE_RATE * 60 * 0.001)}`],
    'dropped_iterations{scenario:login}': ['count==0'],
  },
};

export function setup() {
  return { tokens: mintTokens(50) }; // As in users_profile.js.
}

export function profile(data) {
  readProfile(data.tokens);
}

export function login() {
  logIn(randomUser());
}
