"""Durable, single-worker execution engine with explicit state transitions."""
from __future__ import annotations
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from .db import DB
from .providers import generate, ProviderError
from .tools import TOOLS, WORKFLOWS
from .mcp_adapter import read_tool

def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

def after(minutes: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec="milliseconds")

def uid() -> str:
    return str(uuid.uuid4())

class DomainError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status

def log(tx, run_id, event, message):
    ordinal = tx.one("SELECT COALESCE(MAX(ordinal),0)+1 AS n FROM events WHERE run_id=?", (run_id,))["n"]
    tx.execute("INSERT INTO events VALUES (?,?,?,?,?,?)", (uid(), run_id, event, message[:2000], now(), ordinal))

def agent_view(row):
    return {**row, "enabled": bool(row["enabled"]), "tools": json.loads(row["tools"])}

def add_agent(tx, name, role, provider, tools, enabled=True):
    if provider not in ("demo", "openai", "ollama") or any(t not in TOOLS for t in tools):
        raise DomainError("Invalid provider or tool.")
    ident = uid()
    tx.execute("INSERT INTO agents VALUES (?,?,?,?,?,?,?)", (ident, name, role, provider, int(enabled), json.dumps(list(dict.fromkeys(tools))), now()))
    return agent_view(tx.one("SELECT * FROM agents WHERE id=?", (ident,)))

def get_agent(tx, agent_id):
    row = tx.one("SELECT * FROM agents WHERE id=?", (agent_id,))
    if not row:
        raise DomainError("Agent not found.", 404)
    return agent_view(row)

def check_agent(agent, required):
    if not agent["enabled"]:
        raise DomainError("Agent is disabled.", 409)
    blocked = set(required) - set(agent["tools"])
    if blocked:
        raise DomainError("Agent permission denied: " + ", ".join(sorted(blocked)), 403)

def enqueue(tx, agent_id, workflow, text, publish=False, request_key=None, reviewer_id=None):
    if workflow not in WORKFLOWS:
        raise DomainError("Unknown workflow.")
    agent = get_agent(tx, agent_id)
    need = [WORKFLOWS[workflow]["tool"]] + (["publish_note"] if publish else [])
    check_agent(agent, need)
    reviewer = None
    if reviewer_id:
        if reviewer_id == agent_id:
            raise DomainError("Reviewer must be a different agent.")
        reviewer = get_agent(tx, reviewer_id)
        check_agent(reviewer, ["summarize_input"])
    existing = tx.one("SELECT * FROM runs WHERE request_key=?", (request_key,)) if request_key else None
    if existing:
        # Idempotency is tied to the original request, not merely the same key.
        if (existing["agent_id"], existing["workflow"], existing["input"], bool(existing["publish"]), existing["reviewer_id"]) != (agent_id, workflow, text, bool(publish), reviewer_id):
            raise DomainError("Request key already used for a different workflow.", 409)
        return existing
    rid = uid()
    cursor = tx.execute(
        """INSERT INTO runs (id,agent_id,agent_name,provider,reviewer_id,reviewer_name,reviewer_provider,workflow,status,input,publish,request_key,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(request_key) DO NOTHING""",
        (rid, agent_id, agent["name"], agent["provider"], reviewer_id, reviewer["name"] if reviewer else None,
         reviewer["provider"] if reviewer else None, workflow, "queued", text, int(publish), request_key, now()),
    )
    if cursor.rowcount == 0:
        existing = tx.one("SELECT * FROM runs WHERE request_key=?", (request_key,))
        if not existing or (existing["agent_id"],existing["workflow"],existing["input"],bool(existing["publish"]),existing["reviewer_id"]) != (agent_id,workflow,text,bool(publish),reviewer_id):
            raise DomainError("Request key conflict.", 409)
        return existing
    log(tx, rid, "queued", f"Workflow queued for {agent['name']}.")
    return tx.one("SELECT * FROM runs WHERE id=?", (rid,))

class Engine:
    def __init__(self, db: DB, model=generate):
        self.db, self.model = db, model

    def recover(self):
        # The app runs exactly one worker. Interrupted external calls are never automatically retried.
        with self.db.connect() as tx:
            for row in tx.all("SELECT id FROM runs WHERE status IN ('running','running_publish')"):
                tx.execute("UPDATE runs SET status='failed', error=?, finished_at=? WHERE id=?", ("Execution interrupted by restart; inspect before retrying.", now(), row["id"]))
                log(tx, row["id"], "failed", "Interrupted execution marked failed.")

    def seed(self):
        with self.db.connect() as tx:
            if tx.one("SELECT value FROM meta WHERE key='demo_seeded'"):
                return
            research = add_agent(tx, "Atlas", "Research and synthesis", "demo", ["summarize_input", "extract_highlights"])
            ops = add_agent(tx, "Sentinel", "Reliability review", "demo", ["inspect_evidence", "extract_highlights", "publish_note"])
            editor = add_agent(tx, "Relay", "Publication review", "demo", ["summarize_input", "publish_note"])
            enqueue(tx, ops["id"], "health_review", WORKFLOWS["health_review"]["example"], False)
            enqueue(tx, ops["id"], "release_review", WORKFLOWS["release_review"]["example"], True, reviewer_id=editor["id"])
            enqueue(tx, research["id"], "research_digest", WORKFLOWS["research_digest"]["example"], False)
            tx.execute("INSERT INTO meta VALUES ('demo_seeded','1')")

    def tick(self):
        self._schedule()
        with self.db.connect() as tx:
            row = tx.one("SELECT * FROM runs WHERE status IN ('queued','queued_publish') ORDER BY created_at,id LIMIT 1")
            if not row:
                return False
            status = "running_publish" if row["status"] == "queued_publish" else "running"
            result = tx.execute("UPDATE runs SET status=?,started_at=COALESCE(started_at,?) WHERE id=? AND status=?", (status, now(), row["id"], row["status"]))
            if result.rowcount != 1:
                return False
            log(tx, row["id"], status, "Approved archive action started." if status == "running_publish" else "Execution started.")
        if status == "running_publish":
            self._publish(row)
        else:
            self._execute(row)
        return True

    def _event(self, rid, event, message):
        with self.db.connect() as tx:
            row = tx.one("SELECT status FROM runs WHERE id=?", (rid,))
            if not row or row["status"] != "running":
                raise DomainError("Run is no longer active.", 409)
            log(tx, rid, event, message)

    def _execute(self, row):
        rid = row["id"]
        try:
            with self.db.connect() as tx:
                agent = get_agent(tx, row["agent_id"])
                check_agent(agent, [WORKFLOWS[row["workflow"]]["tool"]] + (["publish_note"] if row["publish"] else []))
                if row["reviewer_id"]:
                    check_agent(get_agent(tx, row["reviewer_id"]), ["summarize_input"])
            tool = WORKFLOWS[row["workflow"]]["tool"]
            evidence = read_tool(tool, row["input"])
            self._event(rid, "tool", f"{tool} completed on supplied input.")
            self._event(rid, "model", f"{row['agent_name']} started {row['provider']} generation.")
            first = self.model(row["provider"], row["workflow"], evidence)
            result, ti, to, cost, usage = first.text, first.tokens_in, first.tokens_out, first.cost_usd, first.usage_source
            if row["reviewer_id"]:
                self._event(rid, "handoff", f"Handed draft to {row['reviewer_name']} ({row['reviewer_provider']}).")
                review_evidence = {"excerpt": result[:6000], "words": len(result.split()), "truncated": len(result) > 6000}
                second = self.model(row["reviewer_provider"], "research_digest", review_evidence)
                result += "\n\n--- Reviewer: " + row["reviewer_name"] + " ---\n" + second.text
                ti += second.tokens_in
                to += second.tokens_out
                cost = cost + second.cost_usd if cost is not None and second.cost_usd is not None else None
                usage = first.usage_source + " + " + second.usage_source
            with self.db.connect() as tx:
                status = "awaiting_approval" if row["publish"] else "succeeded"
                cur = tx.execute("UPDATE runs SET status=?, result=?, tokens_in=?, tokens_out=?, cost_usd=?, usage_source=?, finished_at=? WHERE id=? AND status='running'", (status, result[:24000], ti, to, cost, usage, None if row["publish"] else now(), rid))
                if cur.rowcount != 1:
                    return
                log(tx, rid, "result", "Result captured; provider usage stored when available.")
                if row["publish"]:
                    tx.execute("INSERT INTO approvals (id,run_id,action,status,created_at) VALUES (?,?,?,?,?)", (uid(), rid, "publish_note", "pending", now()))
                    log(tx, rid, "approval", "Paused for human approval before archive write.")
                else:
                    log(tx, rid, "succeeded", "Workflow completed without side effects.")
        except (DomainError, ProviderError) as exc:
            self._fail(rid, str(exc), "running")
        except Exception:
            self._fail(rid, "Unexpected execution failure. Review application logs.", "running")
            __import__("logging").exception("Run execution failed: %s", rid)

    def _publish(self, row):
        rid = row["id"]
        try:
            with self.db.connect() as tx:
                # Re-check authorization at side-effect time; neither LLM output nor queued approval bypasses it.
                agent = get_agent(tx, row["agent_id"])
                check_agent(agent, ["publish_note"])
                approval = tx.one("SELECT * FROM approvals WHERE run_id=? AND status='approved'", (rid,))
                if not approval:
                    raise DomainError("Missing human approval.", 403)
                current = tx.one("SELECT status, result FROM runs WHERE id=?", (rid,))
                if current["status"] != "running_publish":
                    return
                # State transition and internal note are atomic: no duplicate note on a restart.
                cursor = tx.execute("UPDATE runs SET status='succeeded',finished_at=? WHERE id=? AND status='running_publish'", (now(),rid))
                if cursor.rowcount != 1:
                    return
                tx.execute("INSERT INTO notes VALUES (?,?,?,?) ON CONFLICT(run_id) DO NOTHING", (uid(), rid, current["result"] or "", now()))
                log(tx, rid, "published", "Approved result saved to the internal archive exactly once.")
                log(tx, rid, "succeeded", "Workflow completed.")
        except DomainError as exc:
            self._fail(rid, str(exc), "running_publish")
        except Exception:
            self._fail(rid, "Archive action failed; no partial write committed.", "running_publish")
            __import__("logging").exception("Archive action failed: %s", rid)

    def _fail(self, rid, message, from_status):
        with self.db.connect() as tx:
            cursor = tx.execute("UPDATE runs SET status='failed',error=?,finished_at=? WHERE id=? AND status=?", (message[:500], now(), rid, from_status))
            if cursor.rowcount:
                log(tx, rid, "failed", message)

    def _schedule(self):
        with self.db.connect() as tx:
            due = tx.all("SELECT * FROM schedules WHERE enabled=1 AND next_at<=? ORDER BY next_at LIMIT 10", (now(),))
            for schedule in due:
                old = schedule["next_at"]
                cur = tx.execute("UPDATE schedules SET next_at=? WHERE id=? AND next_at=? AND enabled=1", (after(schedule["interval_minutes"]), schedule["id"], old))
                if cur.rowcount != 1:
                    continue
                try:
                    enqueue(tx, schedule["agent_id"], schedule["workflow"], schedule["input"], bool(schedule["publish"]), "schedule:"+schedule["id"]+":"+old)
                except DomainError:
                    # A revoked permission or disabled agent pauses its schedule instead of retrying endlessly.
                    tx.execute("UPDATE schedules SET enabled=0 WHERE id=?", (schedule["id"],))

    def work(self, stop):
        import logging
        while not stop.is_set():
            try:
                worked = self.tick()
            except Exception:
                logging.exception("Worker tick failed")
                worked = False
            stop.wait(0.1 if worked else 0.6)
