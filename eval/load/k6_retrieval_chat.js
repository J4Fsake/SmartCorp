/**
 * Load test for SmartCope retrieval + chat APIs (tasks.md §11.3).
 *
 * Prerequisites:
 *   - Seeded environment with >= 50k vectors (see eval/load/README.md)
 *   - Valid JWT in AUTH_TOKEN
 *
 * Usage:
 *   k6 run eval/load/k6_retrieval_chat.js
 *   SMOKE=true k6 run eval/load/k6_retrieval_chat.js
 *
 * Env:
 *   BASE_URL      API origin (default http://localhost:8000)
 *   AUTH_TOKEN    Bearer JWT (required)
 *   SMOKE         "true" for 1 VU / 15s (CI smoke; not a substitute for full gate)
 */

import http from "k6/http";
import { check, sleep } from "k6";

const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";
const AUTH_TOKEN = __ENV.AUTH_TOKEN || "";
const SMOKE = (__ENV.SMOKE || "").toLowerCase() === "true";

const VUS = SMOKE ? 1 : 20;
const DURATION = SMOKE ? "15s" : "2m";

export const options = {
  scenarios: {
    retrieve: {
      executor: "constant-vus",
      vus: VUS,
      duration: DURATION,
      exec: "retrieve",
    },
    chat: {
      executor: "constant-vus",
      vus: VUS,
      duration: DURATION,
      exec: "chat",
      startTime: SMOKE ? "0s" : "30s",
    },
  },
  thresholds: SMOKE
    ? {
        http_req_failed: ["rate<0.5"],
      }
    : {
        "http_req_duration{endpoint:retrieve}": ["p(95)<1500"],
        "http_req_duration{endpoint:chat}": ["p(95)<5000"],
        http_req_failed: ["rate<0.01"],
      },
};

function authHeaders() {
  if (!AUTH_TOKEN) {
    throw new Error("AUTH_TOKEN is required for load test");
  }
  return {
    Authorization: `Bearer ${AUTH_TOKEN}`,
    "Content-Type": "application/json",
  };
}

export function retrieve() {
  const res = http.post(
    `${BASE_URL}/api/retrieve`,
    JSON.stringify({ query: "chính sách nghỉ phép", top_k: 5 }),
    { headers: authHeaders(), tags: { endpoint: "retrieve" } }
  );
  check(res, {
    "retrieve status 200": (r) => r.status === 200,
    "retrieve has chunks array": (r) => {
      try {
        return Array.isArray(r.json("chunks"));
      } catch {
        return false;
      }
    },
  });
  sleep(SMOKE ? 0.5 : 0.2);
}

export function chat() {
  const res = http.post(
    `${BASE_URL}/api/chatbot/ask`,
    JSON.stringify({ message: "Tóm tắt chính sách nghỉ phép" }),
    { headers: authHeaders(), tags: { endpoint: "chat" }, timeout: "30s" }
  );
  check(res, {
    "chat status 200": (r) => r.status === 200,
    "chat has status field": (r) => {
      try {
        return typeof r.json("status") === "string";
      } catch {
        return false;
      }
    },
  });
  sleep(SMOKE ? 1 : 0.5);
}

export function setup() {
  if (!AUTH_TOKEN) {
    console.warn(
      "AUTH_TOKEN not set — export a JWT before running the full load gate."
    );
  }
  const health = http.get(`${BASE_URL}/healthz`);
  check(health, { "healthz ok": (r) => r.status === 200 });
  return { baseUrl: BASE_URL, smoke: SMOKE };
}
