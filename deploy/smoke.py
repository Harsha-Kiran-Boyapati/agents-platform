"""The eight acceptance steps, against a deployed platform, through its public API.

`tests/` checks the code. This checks a *deployment*: TLS, the proxy, the
worker, Temporal, E2B and the provider, as a consumer sees them. Stdlib only, so
it runs from anywhere.

    PLATFORM_API_TOKEN=... python deploy/smoke.py https://agents.example.com \\
        --kill-worker "ssh root@host 'cd /opt/agents-platform && docker compose kill -s KILL worker && docker compose up -d worker'"

It spends real money -- a few cents -- and step 8 spends up to its budget on
purpose. Without --kill-worker, step 5 is skipped rather than faked.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = ""
TOKEN = os.environ.get("PLATFORM_API_TOKEN", "")


def call(method: str, path: str, body=None):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"authorization": f"Bearer {TOKEN}", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path} -> {e.code} {e.read()[:300]!r}")


def events(sid: str) -> list[dict]:
    out, url = [], f"/v1/sessions/{sid}/events?limit=200"
    while True:
        page = call("GET", url)
        out += page["data"]
        if not page.get("has_more") or not page.get("next_page"):
            return out
        url = f"/v1/sessions/{sid}/events?limit=200&after={page['next_page']}"


def wait_idle(sid: str, timeout: float = 240) -> dict:
    """Settled: idle, with nothing left queued, on two polls in a row.

    Idle alone is not the end. A message sent behind an interrupt is answered by
    a second turn that starts as the first closes, so the session is briefly
    idle between them. Waiting for the queue to drain, twice, is what separates
    that gap from finishing.
    """
    end = time.time() + timeout
    quiet = 0
    while time.time() < end:
        s = call("GET", f"/v1/sessions/{sid}")
        queued = any(b["kind"] == "queued"
                     for b in call("GET", f"/v1/sessions/{sid}/transcript")["data"])
        quiet = quiet + 1 if (s["status"] != "running" and not queued) else 0
        if quiet >= 2:
            return s
        time.sleep(2)
    raise SystemExit(f"{sid}: not settled after {timeout}s")


def wait_for(sid: str, pred, timeout: float = 120) -> list[dict]:
    end = time.time() + timeout
    while time.time() < end:
        ev = events(sid)
        if any(pred(e) for e in ev):
            return ev
        time.sleep(1)
    raise SystemExit(f"{sid}: condition not met within {timeout}s")


def text(e: dict) -> str:
    c = e.get("content") or []
    return " ".join(x.get("text", "") for x in c if isinstance(x, dict)) if isinstance(c, list) else str(c)


def msg(t: str) -> dict:
    return {"type": "user.message", "content": [{"type": "text", "text": t}]}


def session(agent_id: str, first: str, **extra) -> str:
    return call("POST", "/v1/sessions",
                {"agent": agent_id, "initial_events": [msg(first)], **extra})["id"]


def last_idle(ev: list[dict]) -> dict:
    return next((e for e in reversed(ev) if e["type"] == "session.status_idle"), {})


def uses(ev: list[dict]) -> list[str]:
    return [json.dumps(e.get("input")) for e in ev if e["type"] == "agent.tool_use"]


results: list[tuple[int, str, bool | None, str]] = []


def record(n: int, name: str, ok: bool | None, detail: str):
    results.append((n, name, ok, detail))
    mark = {True: "PASS", False: "FAIL", None: "SKIP"}[ok]
    print(f"  {n}. {mark}  {name} -- {detail}", flush=True)


def main():
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--kill-worker", help="shell command that SIGKILLs the worker and starts it again")
    a = ap.parse_args()
    BASE = a.base.rstrip("/")
    if not TOKEN:
        raise SystemExit("set PLATFORM_API_TOKEN")
    stamp = int(time.time())
    system = "Use the bash tool for every command. Be brief."

    # 1 -- the resource model
    agent = call("POST", "/v1/agents", {"name": f"smoke-{stamp}", "system": system})
    s1 = session(agent["id"], "Run `echo hello` with bash and reply with its output.")
    st = wait_idle(s1)
    record(1, "create agent and session", st["status"] == "idle",
           f"{agent['id']} -> {s1}, model {agent['model']['id']}")

    # 2 -- several tool calls: write, run, fix
    s2 = session(agent["id"],
                 "Write fizzbuzz.py for 1..15 but call an undefined function fizz() in it, "
                 "run it with python, then fix the error and run it again. Report the last line.")
    wait_idle(s2)
    ev = events(s2)
    n_tools = len(uses(ev))
    outs = [text(e) for e in ev if e["type"] == "agent.tool_result"]
    # the shell reports a failing python as exit 0 when the command ends in `echo`,
    # so the error is in the output, not in an is_error flag
    failed_then_fixed = any("Traceback" in o or "NameError" in o for o in outs) \
        and "FizzBuzz" in outs[-1]
    record(2, "a task needing several tool calls",
           # two or more: the step is a loop that recovers from an error, and a model
           # that writes and runs in one call and fixes and runs in the next has done
           # exactly that. Demanding three failed a correct run on 2026-11-21.
           n_tools >= 2 and failed_then_fixed
           and last_idle(ev).get("stop_reason", {}).get("type") == "end_turn",
           f"{n_tools} tool calls, hit an error and fixed it: {failed_then_fixed}")

    # 3 -- interrupt mid-run and redirect
    s3 = session(agent["id"],
                 "Run these one at a time, each in its own bash call: `sleep 6`, `sleep 6`, "
                 "`sleep 6`, `sleep 6`, `sleep 6`, then `echo ALL-DONE`.")
    wait_for(s3, lambda e: e["type"] == "agent.tool_use")
    call("POST", f"/v1/sessions/{s3}/events", {"events": [
        {"type": "user.interrupt"},
        msg("Stop that task entirely. Instead run `echo redirected` and reply REDIRECTED.")]})
    wait_idle(s3)
    ev = events(s3)
    cut = next(i for i, e in enumerate(ev) if e["type"] == "user.interrupt")
    after = uses(ev[cut:])
    sleeps = sum("sleep" in u for u in uses(ev))
    redirected = any("echo redirected" in u for u in after)
    finished_old = any("ALL-DONE" in u for u in uses(ev))
    record(3, "interrupt and redirect", redirected and not finished_old and sleeps < 5,
           f"{sleeps}/5 sleeps ran, redirected: {redirected}, old task finished: {finished_old}")

    # 4 -- compaction, forced with a small window; the task must survive it
    small = call("POST", "/v1/agents", {
        "name": f"smoke-window-{stamp}", "system": system,
        "model": {**agent["model"], "context_window": 6000}})
    s4 = session(small["id"], "Remember the code word PELICAN-42. "
                              "Run `seq 1 3000` with bash and tell me only the last number.")
    wait_idle(s4)
    call("POST", f"/v1/sessions/{s4}/events", {"events": [msg("What was the code word?")]})
    wait_idle(s4)
    ev = events(s4)
    kinds = {e["type"] for e in ev}
    reduced = "agent.thread_context_compacted" in kinds or "agent.tool_result_cleared" in kinds
    answer = text([e for e in ev if e["type"] == "agent.message"][-1])
    record(4, "compaction keeps the task", reduced and "PELICAN-42" in answer,
           f"summarised: {'agent.thread_context_compacted' in kinds}, "
           f"results cleared: {'agent.tool_result_cleared' in kinds}, answer: {answer.strip()[:60]!r}")

    # 5 -- kill the worker mid-tool-call; the session completes, the command did not run twice
    if a.kill_worker:
        s5 = session(agent["id"],
                     "Run exactly this once with bash and never run it again, even if it fails or "
                     "is interrupted: `sleep 10; echo x >> ran.txt`. Afterwards, in a separate call, "
                     "run `wc -l < ran.txt 2>/dev/null || echo 0` and report the number.")
        wait_for(s5, lambda e: e["type"] == "agent.tool_use" and "ran.txt" in json.dumps(e.get("input")))
        time.sleep(3)
        subprocess.run(a.kill_worker, shell=True, check=True, capture_output=True)
        st = wait_idle(s5, timeout=300)
        ev = events(s5)
        appends = sum("echo x >> ran.txt" in u for u in uses(ev))
        record(5, "worker killed mid-tool-call", st["status"] == "idle" and appends == 1,
               f"session {st['status']}, the append was issued {appends} time(s), "
               f"agent says: {text([e for e in ev if e['type'] == 'agent.message'][-1]).strip()[:80]!r}")
    else:
        record(5, "worker killed mid-tool-call", None, "no --kill-worker given")

    # 6 -- the transcript reads in order, the interruption visible
    blocks = call("GET", f"/v1/sessions/{s3}/transcript")["data"]
    stamps = [b["at"] for b in blocks if b.get("at")]
    seen_interrupt = any(b["kind"] == "interrupted" for b in blocks)
    record(6, "transcript in order, interruption visible",
           stamps == sorted(stamps) and seen_interrupt and len(blocks) > 2,
           f"{len(blocks)} blocks, ordered: {stamps == sorted(stamps)}, interruption shown: {seen_interrupt}")

    # 7 -- cost is real and traceable to the provider
    ev = events(s2)
    gens = [e.get("generation_id") for e in ev if e["type"] == "span.model_request_end"]
    cost = call("GET", f"/v1/sessions/{s2}")["usage"].get("list_cost", {})
    record(7, "non-zero cost, each charge with a generation_id",
           int(cost.get("amount", "0") or 0) > 0 and gens and all(gens),
           f"{len(gens)} model requests, all with a generation_id: {bool(gens) and all(gens)}, "
           f"list cost {cost.get('amount')} {cost.get('currency')} minor units")

    # 8 -- a budget ceiling stops spending. Not a runaway loop: both attempts at
    # one failed, because this model declines to loop ("avoiding resource waste")
    # and will not run a finite job it thinks floods its context, and a check that
    # needs the model to misbehave is not a check. Instead one request is made to
    # cost more than the whole ceiling -- a ~120k-token system prompt, ~1.2 cents
    # against a 1-cent budget -- so the gate must refuse the next request, however
    # willing the agent is to continue.
    pad = " ".join(str(i * 7919 % 100003) for i in range(40000))
    big = call("POST", "/v1/agents", {
        "name": f"smoke-budget-{stamp}", "system": system + " Reference data, ignore it:\n" + pad,
        "model": {**agent["model"], "context_window": 1_000_000}})
    s8 = session(big["id"], "Run `echo one`, then `echo two`, each as its own bash call, "
                            "then reply DONE.",
                 budget={"type": "limit", "max_list_cost": {"amount": "1", "currency": "USD"}})
    st = wait_idle(s8, timeout=300)
    ev = events(s8)
    stop = last_idle(ev).get("stop_reason", {}).get("type")
    requests = sum(e["type"] == "span.model_request_end" for e in ev)
    spent = sum(float(e["model_usage"]["cost"]) for e in ev
                if e["type"] == "span.model_request_end" and e.get("model_usage"))
    # one request, which overshot; the second was refused rather than sent
    record(8, "a budget ceiling stops spending", stop == "budget_reached" and requests == 1,
           f"stop_reason {stop} after {requests} model request(s), spent ${spent:.4f} "
           f"against a $0.01 ceiling")

    passed = sum(1 for r in results if r[2] is True)
    print(f"\n{passed}/{len(results)} passed against {BASE}")
    sys.exit(0 if all(r[2] is not False for r in results) else 1)


if __name__ == "__main__":
    main()
