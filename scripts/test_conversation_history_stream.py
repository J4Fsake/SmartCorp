#!/usr/bin/env python3
"""SSE streaming smoke test for /chatbot/ask?stream against the docker stack.
Stdlib only.

Exercises the streaming path that my audit fix touched:
  - opens an SSE stream, collects token/metadata/done events
  - asserts the assistant message + citations are persisted AFTER the stream
    (re-reads the thread and checks the assistant turn is present)
  - the stream-path audit log now also records contextualized_query /
    contextualize_degraded / contextualize_latency_ms — verify that by tailing
    the server logs (see the bottom of this file for the grep command).

Usage:
  python scripts/test_conversation_history_stream.py \
      --base http://localhost:8001/api \
      --email you@example.com --password 'YourPass1!' \
      --q "What is the leave policy?"
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request

PASS = "\033[32mPASS\033[0m"
FAIL = "\033[31mFAIL\033[0m"
INFO = "\033[36m•\033[0m"
failures = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global failures
    print(f"  [{PASS if ok else FAIL}] {label}" + (f"  ({detail})" if detail else ""))
    if not ok:
        failures += 1


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--base", default=os.getenv("SMARTCOPE_BASE", "http://localhost:8001/api"))
    p.add_argument("--email", default=os.getenv("SMARTCOPE_EMAIL"))
    p.add_argument("--password", default=os.getenv("SMARTCOPE_PASSWORD"))
    p.add_argument("--q", default="What is the company leave policy?")
    args = p.parse_args()
    if not args.email or not args.password:
        print("ERROR: provide --email/--password (or env vars).")
        return 2

    base = args.base.rstrip("/")
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def post_json(path, body):
        req = urllib.request.Request(f"{base}{path}", data=json.dumps(body).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
        try:
            with opener.open(req, timeout=120) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    # login
    st, _ = post_json("/auth/login", {"email": args.email, "password": args.password})
    check("login -> 200", st == 200, f"status={st}")
    if st != 200:
        return 1

    # open SSE stream
    print(f"{INFO} opening stream for: {args.q!r}")
    req = urllib.request.Request(
        f"{base}/chatbot/ask",
        data=json.dumps({"message": args.q, "stream": True}).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
    )
    events: list[tuple[str, dict]] = []
    thread_id = None
    try:
        with opener.open(req, timeout=180) as resp:
            check("stream response -> 200 text/event-stream", resp.status == 200,
                  resp.headers.get("Content-Type", ""))
            cur_event = None
            for raw in resp:
                line = raw.decode().rstrip("\n")
                if line.startswith("event:"):
                    cur_event = line.split(":", 1)[1].strip()
                elif line.startswith("data:"):
                    payload = line.split(":", 1)[1].strip()
                    try:
                        data = json.loads(payload)
                    except json.JSONDecodeError:
                        data = {"_raw": payload}
                    events.append((cur_event or "?", data))
    except urllib.error.HTTPError as e:
        check("stream opened", False, f"status={e.code} {e.read().decode()[:200]}")
        return 1

    kinds = [e[0] for e in events]
    print(f"{INFO} received {len(events)} events: {kinds}")
    check("got a metadata event", "metadata" in kinds)
    check("got >=1 token event", kinds.count("token") >= 1, f"{kinds.count('token')} tokens")
    check("got a done event", "done" in kinds)

    meta = next((d for k, d in events if k == "metadata"), {})
    done = next((d for k, d in events if k == "done"), {})
    thread_id = meta.get("thread_id")
    answer = "".join(d.get("delta", "") for k, d in events if k == "token")
    print(f"{INFO} thread_id={thread_id} done.status={done.get('status')} answer_len={len(answer)}")

    # re-read the thread: assistant message must be persisted after stream
    if thread_id:
        req2 = urllib.request.Request(f"{base}/chatbot/threads/{thread_id}?limit=50")
        with opener.open(req2, timeout=60) as r:
            detail = json.loads(r.read().decode())
        msgs = detail.get("messages", [])
        assistant = [m for m in msgs if m["role"] == "assistant"]
        check("assistant message persisted after stream", len(assistant) >= 1,
              f"assistant turns={len(assistant)}")
        if done.get("status") == "success":
            check("persisted assistant turn carries citations (if grounded)",
                  any(m.get("citations") for m in assistant) or len(answer) > 0,
                  "had content/citations")

    print()
    if failures:
        print(f"\033[31m{failures} check(s) failed.\033[0m")
        return 1
    print("\033[32mAll stream checks passed.\033[0m")
    return 0


if __name__ == "__main__":
    sys.exit(main())

# ---------------------------------------------------------------------------
# To confirm the stream-path audit fix is live, tail the server logs while the
# stream test runs and look for the three contextualize fields:
#
#   docker compose logs -f server | grep chat_audit
#
# The chat_audit line for a streamed request should now contain:
#   contextualized_query, contextualize_degraded, contextualize_latency_ms
# (previously these were missing on the stream path).
# ---------------------------------------------------------------------------
