// Open-model baseline for GET /health.
// Usage: k6 run -e RATE=100 loadtests/baseline.js
import http from 'k6/http';

// Fail fast: without an explicit rate the test has no meaning.
const RATE = Number(__ENV.RATE);
if (!__ENV.RATE || !Number.isInteger(RATE) || RATE <= 0) {
  throw new Error('RATE env var is required (positive integer, requests/sec), e.g. k6 run -e RATE=100 loadtests/baseline.js');
}

export const options = {
  scenarios: {
    baseline: {
      // Open model: arrivals are fixed regardless of response time, so a slow
      // server can't throttle the load (avoids coordinated omission).
      executor: 'constant-arrival-rate',
      rate: RATE, // iterations started per timeUnit
      timeUnit: '1s', // makes `rate` requests per second
      duration: '60s', // long enough for stable percentiles
      preAllocatedVUs: 500, // all VUs created up front: spawning VUs mid-run causes k6-side drops
      maxVUs: 500, // headroom if latency rises and more concurrency is needed
    },
  },
  // Report the median and tail latencies, not just avg/p(90).
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(50)', 'p(95)', 'p(99)'],
  thresholds: {
    // Any failed request invalidates the baseline.
    http_req_failed: ['rate==0'],
    // Dropped iterations mean the target rate wasn't met; allow up to 0.1% of
    // the 60 s run's planned requests for k6 scheduling jitter.
    dropped_iterations: [`count<=${Math.floor(RATE * 60 * 0.001)}`],
  },
};

export default function () {
  http.get('http://localhost:8000/health');
}
