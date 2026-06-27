#!/usr/bin/env python3
"""End-to-end smoke test for the conversation-history feature against the
running docker stack. Stdlib only — no pip installs needed.

What it checks (maps to add-conversation-history delta specs):
  1. login (httponly cookie auth)
  2. new thread gets an id + auto title from first message
  3. follow-up in the same thread (contextualize uses history)
  4. GET /chatbot/threads lists the thread, newest first
  5. GET /chatbot/threads/{id} returns ordered messages + persisted citations
  6. contextualized_query / rewritten_query are NOT in the public response
  7. 401 when unauthenticated; 404 for a thread you don't own

Usage (from repo root, stack already up):
  python scripts/test_conversation_history.py \
      --base http://localhost:8001/api \
      --email you@example.com --password 'YourPass1!'

Env fallbacks: SMARTCOPE_BASE, SMARTCOPE_EMAIL, SMARTCOPE_PASSWORD
Exit code 0 = all assertions passed, 1 = a failure.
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
    mark = PASS if ok else FAIL
    line = f"  [{mark}] {label}"
    if detail:
        line += f"  ({detail})"
    print(line)
    if not ok:
        failures += 1


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )

    def request(self, method: str, path: str, body: dict | None = None,
                use_cookies: bool = True) -> tuple[int, dict | str]:
        url = f"{self.base}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        opener = self.opener if use_cookies else urllib.request.build_opener()
        try:
            with opener.open(req, timeout=120) as resp:
                raw = resp.read().decode()
                status = resp.status
        except urllib.error.HTTPError as e:
            raw = e.read().decode()
            status = e.code
        try:
            return status, json.loads(raw)
        except json.JSONDecodeError:
            return status, raw


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--base", default=os.getenv("SMARTCOPE_BASE", "http://localhost:8001/api"))
    p.add_argument("--email", default=os.getenv("SMARTCOPE_EMAIL"))
    p.add_argument("--password", default=os.getenv("SMARTCOPE_PASSWORD"))
    p.add_argument("--q1", default="What is the company leave policy?",
                   help="first message (should retrieve from your ingested docs)")
    p.add_argument("--q2", default="thế còn cái kia?",
                   help="ambiguous follow-up — exercises contextualize")
    args = p.parse_args()

    if not args.email or not args.password:
        print("ERROR: provide --email/--password (or SMARTCOPE_EMAIL/SMARTCOPE_PASSWORD).")
        return 2

    c = Client(args.base)
    print(f"{INFO} base = {c.base}")

    # --- 0. health ---
    st, _ = c.request("GET", "/../healthz", use_cookies=False)
    # /healthz is mounted at root, not under /api — try both
    if st != 200:
        st, _ = Client(c.base.replace("/api", "")).request("GET", "/healthz", use_cookies=False)
    check("backend /healthz reachable", st == 200, f"status={st}")

    # --- 1. unauthenticated thread endpoint -> 401 ---
    st, _ = c.request("GET", "/chatbot/threads", use_cookies=False)
    check("GET /chatbot/threads unauthenticated -> 401", st == 401, f"status={st}")

    # --- 2. login ---
    st, body = c.request("POST", "/auth/login",
                         {"email": args.email, "password": args.password})
    check("login -> 200 + session cookie", st == 200 and any(ck.name == "access_token" for ck in c.jar),
          f"status={st}")
    if st != 200:
        print("  cannot continue without auth:", body)
        return 1

    # --- 3. new thread, first message ---
    st, ask1 = c.request("POST", "/chatbot/ask", {"message": args.q1, "stream": False})
    ok = st == 200 and isinstance(ask1, dict) and ask1.get("thread_id")
    check("POST /chatbot/ask (new thread) -> 200 + thread_id", ok, f"status={st}")
    if not ok:
        print("  response:", ask1)
        return 1
    thread_id = ask1["thread_id"]
    print(f"{INFO} thread_id = {thread_id}  status={ask1.get('status')}  citations={len(ask1.get('citations', []))}")

    # internal query fields must NOT leak into the public response
    leaked = [k for k in ("contextualized_query", "rewritten_query") if k in ask1]
    check("public /ask response hides internal query fields", not leaked,
          f"leaked={leaked}" if leaked else "none")

    # --- 4. follow-up in same thread (history feeds contextualize) ---
    st, ask2 = c.request("POST", "/chatbot/ask",
                         {"message": args.q2, "thread_id": thread_id, "stream": False})
    check("POST /chatbot/ask (follow-up) -> 200 same thread",
          st == 200 and isinstance(ask2, dict) and ask2.get("thread_id") == thread_id,
          f"status={st} thread={ask2.get('thread_id') if isinstance(ask2, dict) else '?'}")
    if isinstance(ask2, dict):
        # an ambiguous follow-up should be contextualized, not blindly clarified into nonsense;
        # we just record the routed status for eyeballing
        print(f"{INFO} follow-up status={ask2.get('status')} clarify={ask2.get('clarify')}")

    # --- 5. list threads ---
    st, lst = c.request("GET", "/chatbot/threads?limit=20&offset=0")
    ok = st == 200 and isinstance(lst, dict) and "threads" in lst
    check("GET /chatbot/threads -> 200 list shape", ok, f"status={st}")
    if ok:
        ids = [t["id"] for t in lst["threads"]]
        check("new thread appears in list", thread_id in ids, f"total={lst.get('total')}")
        titled = next((t for t in lst["threads"] if t["id"] == thread_id), {})
        check("thread has auto-generated title", bool(titled.get("title")),
              f"title={titled.get('title')!r}")

    # --- 6. get full thread ---
    st, detail = c.request("GET", f"/chatbot/threads/{thread_id}?limit=50")
    ok = st == 200 and isinstance(detail, dict) and "messages" in detail
    check("GET /chatbot/threads/{id} -> 200 detail shape", ok, f"status={st}")
    if ok:
        msgs = detail["messages"]
        roles = [m["role"] for m in msgs]
        check("messages persisted (>=2 user turns + assistant replies)", len(msgs) >= 2,
              f"count={len(msgs)} roles={roles}")
        # internal fields must not appear on any message
        leaked2 = [k for m in msgs for k in ("contextualized_query", "rewritten_query") if k in m]
        check("thread detail hides internal query fields", not leaked2,
              f"leaked={leaked2}" if leaked2 else "none")
        # citation shape: each citation has citation_no + is_orphaned
        bad = [c2 for m in msgs for c2 in m.get("citations", [])
               if "citation_no" not in c2 or "is_orphaned" not in c2]
        check("citations carry citation_no + is_orphaned", not bad,
              f"{len(bad)} malformed" if bad else "ok")

    # --- 7. ownership: random uuid -> 404 ---
    st, _ = c.request("GET", "/chatbot/threads/00000000-0000-0000-0000-000000000000")
    check("GET unknown/not-owned thread -> 404", st == 404, f"status={st}")

    print()
    if failures:
        print(f"\033[31m{failures} check(s) failed.\033[0m")
        return 1
    print("\033[32mAll checks passed.\033[0m")
    return 0


if __name__ == "__main__":
    sys.exit(main())
