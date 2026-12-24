// Shared by the Users load tests: where the app is, and how to log in.
import http from 'k6/http';
import { check } from 'k6';

export const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';

// Must match loadtests/users_seed.py.
export const SEEDED_USERS = 1000;
const PASSWORD = 'load test password';

// The rate in requests/s, from -e RATE=..., required like in baseline.js.
export function requiredRate(name = 'RATE') {
  const rate = Number(__ENV[name]);
  if (!__ENV[name] || !Number.isInteger(rate) || rate <= 0) {
    throw new Error(`${name} env var is required (positive integer, requests/s)`);
  }
  return rate;
}

// Logs in as seeded user n (1 to 1000) and returns the token, or null.
export function logIn(n) {
  const email = `loadtest-${String(n).padStart(4, '0')}@example.com`;
  const response = http.post(
    `${BASE_URL}/v1/auth/login`,
    JSON.stringify({ email, password: PASSWORD }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'login' } },
  );
  check(response, { 'login 200': (r) => r.status === 200 });
  return response.status === 200 ? response.json('access_token') : null;
}

// A random seeded user, so logins don't all hit the same row.
export function randomUser() {
  return Math.floor(Math.random() * SEEDED_USERS) + 1;
}

// Logs in seeded users 1 to count and returns their tokens. For setup().
export function mintTokens(count) {
  const tokens = [];
  for (let n = 1; n <= count; n++) {
    const token = logIn(n);
    if (!token) throw new Error(`login failed for seeded user ${n}: seed first`);
    tokens.push(token);
  }
  return tokens;
}

// Reads the profile with one of the tokens, picked at random.
export function readProfile(tokens) {
  const token = tokens[Math.floor(Math.random() * tokens.length)];
  const response = http.get(`${BASE_URL}/v1/users/me`, {
    headers: { Authorization: `Bearer ${token}` },
    tags: { name: 'profile' },
  });
  check(response, { 'profile 200': (r) => r.status === 200 });
}