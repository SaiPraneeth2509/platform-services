// Open-model load test for POST /v1/notifications/email.
// Set the fake provider's delay first (docs/baseline.md, Notifications), then:
//   k6 run -e RATE=50 loadtests/notifications_send.js
import http from 'k6/http';
import { check } from 'k6';
import { BASE_URL, requiredRate } from './lib/users.js';

const RATE = requiredRate();
// Its own user, signed up by setup() if it doesn't exist yet, so no seeding
// is needed. The access token lasts 15 minutes, far longer than the run.
const SENDER = { email: 'notifications-loadtest@example.com', password: 'load test password' };
const JSON_HEADERS = { 'Content-Type': 'application/json' };

export const options = {
  scenarios: {
    send: {
      executor: 'constant-arrival-rate',
      rate: RATE,
      timeUnit: '1s',
      duration: '60s',
      // Sends in flight = rate × time per send. At 50/s with inline sending
      // and a 3 s provider, that's 150 or more, plus those waiting for a
      // connection. Too few VUs and k6 drops requests itself, which would
      // hide the app's failures.
      preAllocatedVUs: 500,
      maxVUs: 1000,
    },
  },
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(50)', 'p(95)', 'p(99)'],
  // The design's targets for the queue (docs/design/notifications.md). With
  // inline sending and a slow provider they're expected to fail.
  thresholds: {
    'http_req_duration{name:send}': ['p(95)<50'],
    'http_req_failed{name:send}': ['rate<0.001'],
  },
};

export function setup() {
  // 201 the first time, 409 after that: either way the user exists.
  http.post(`${BASE_URL}/v1/users`, JSON.stringify({ ...SENDER, display_name: 'Load test' }), {
    headers: JSON_HEADERS,
    tags: { name: 'setup' },
  });
  const login = http.post(`${BASE_URL}/v1/auth/login`, JSON.stringify(SENDER), {
    headers: JSON_HEADERS,
    tags: { name: 'setup' },
  });
  if (login.status !== 200) throw new Error(`login failed: ${login.status}`);
  return { token: login.json('access_token') };
}

export default function (data) {
  const response = http.post(
    `${BASE_URL}/v1/notifications/email`,
    JSON.stringify({
      to: `recipient-${__VU}-${__ITER}@example.com`,
      subject: 'Load test',
      text: 'An email sent by k6.',
    }),
    {
      headers: { ...JSON_HEADERS, Authorization: `Bearer ${data.token}` },
      tags: { name: 'send' },
      // Longer than any send can take (5 s for a connection, 10 s for the
      // reply), so every response is the app's, not k6 giving up.
      timeout: '30s',
    },
  );
  check(response, { 'send 200': (r) => r.status === 200 });
}
