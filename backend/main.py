"""Mission Control API and static UI server."""
from __future__ import annotations
import os
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from .db import DB
from .engine import Engine, DomainError, add_agent, agent_view, get_agent, check_agent, enqueue, log, now, after, uid
from .tools import TOOLS, WORKFLOWS
from .providers import configured_providers

Provider = Literal["demo", "openai", "ollama"]
Workflow = Literal["release_review", "health_review", "research_digest"]

class AgentInput(BaseModel):
    name: str = Field(min_length=2,max_length=60)
    role: str = Field(min_length=2,max_length=160)
    provider: Provider = "demo"
    tools: list[str] = Field(default_factory=list, max_length=4)
    enabled: bool = True

class RunInput(BaseModel):
    agent_id: str = Field(min_length=1,max_length=80)
    workflow: Workflow
    input: str = Field(min_length=1,max_length=12000)
    publish: bool = False
    reviewer_id: str | None = Field(default=None, max_length=80)
    request_key: str | None = Field(default=None, max_length=180)

class Decision(BaseModel):
    approve: bool
    reason: str = Field(default="",max_length=400)

class ScheduleInput(BaseModel):
    name: str = Field(min_length=2,max_length=80)
    agent_id: str = Field(min_length=1,max_length=80)
    workflow: Workflow
    input: str = Field(min_length=1,max_length=12000)
    interval_minutes: int = Field(ge=1,le=10080)
    publish: bool = False
    run_now: bool = False

class Enabled(BaseModel):
    enabled: bool

def build_app(db_url=None, *, seed_demo=None, worker=True, model=None):
    db = DB(db_url)
    eng = Engine(db, **({"model":model} if model else {}))
    stop = threading.Event()
    token = os.getenv("MISSION_CONTROL_TOKEN", "")
    seed = seed_demo if seed_demo is not None else os.getenv("SEED_DEMO", "true").lower() == "true"

    @asynccontextmanager
    async def lifespan(app):
        db.initialize()
        if worker:
            eng.recover()
        if seed:
            eng.seed()
        thread = threading.Thread(target=eng.work, args=(stop,), name="mission-control-worker", daemon=True) if worker else None
        if thread:
            stop.clear()
            thread.start()
        try:
            yield
        finally:
            stop.set()
            if thread:
                thread.join(timeout=50)

    app = FastAPI(title="Mission Control", version="1.0.0", lifespan=lifespan)
    app.state.db, app.state.engine = db, eng

    @app.middleware("http")
    async def security(request: Request, call_next):
        if request.url.path.startswith("/api/") and request.url.path not in ("/api/health",):
            if token:
                expected = "Bearer " + token
                if not secrets.compare_digest(request.headers.get("authorization", ""), expected):
                    return JSONResponse({"detail":"Operator token required."}, status_code=401)
            if request.method not in ("GET","HEAD","OPTIONS"):
                origin = request.headers.get("origin")
                # Same-origin UI; dev server proxy forwards browser origin explicitly.
                allowed = {str(request.base_url).rstrip("/"), "http://localhost:5173", "http://127.0.0.1:5173"}
                if origin and origin not in allowed:
                    return JSONResponse({"detail":"Cross-origin mutation refused."}, status_code=403)
                if int(request.headers.get("content-length", "0") or 0) > 100_000:
                    return JSONResponse({"detail":"Request too large."}, status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(DomainError)
    async def domain_error(request, exc):
        return JSONResponse({"detail":str(exc)},status_code=exc.status)

    @app.get("/api/health")
    def health():
        with db.connect() as tx:
            tx.one("SELECT 1 AS ok")
        return {"status":"ok","version":"1.0.0"}

    @app.get("/api/config")
    def config():
        return {"providers": configured_providers(), "tools": TOOLS, "workflows": WORKFLOWS, "authentication": bool(token),
                "tool_transport": os.getenv("TOOL_TRANSPORT", "direct"), "database": "PostgreSQL" if db.postgres else "SQLite", "worker": "single local worker" if worker else "manual test worker"}

    @app.get("/api/overview")
    def overview():
        with db.connect() as tx:
            agents = [agent_view(x) for x in tx.all("SELECT * FROM agents ORDER BY created_at,id")]
            runs = tx.all("SELECT * FROM runs ORDER BY created_at DESC,id DESC LIMIT 100")
            counts = {x["status"]: x["n"] for x in tx.all("SELECT status,COUNT(*) AS n FROM runs GROUP BY status")}
            usage = tx.one("SELECT COALESCE(SUM(tokens_in),0) AS tokens_in, COALESCE(SUM(tokens_out),0) AS tokens_out, COALESCE(SUM(cost_usd),0) AS known_cost, SUM(CASE WHEN usage_source IS NOT NULL AND cost_usd IS NULL THEN 1 ELSE 0 END) AS unknown_cost_runs FROM runs")
            approvals = tx.all("SELECT approvals.*,runs.agent_name,runs.workflow,runs.result FROM approvals JOIN runs ON runs.id=approvals.run_id ORDER BY approvals.created_at DESC LIMIT 100")
            schedules = tx.all("SELECT schedules.*,agents.name AS agent_name FROM schedules JOIN agents ON agents.id=schedules.agent_id ORDER BY schedules.created_at DESC")
            notes = tx.all("SELECT notes.*,runs.workflow,runs.agent_name FROM notes JOIN runs ON runs.id=notes.run_id ORDER BY notes.created_at DESC LIMIT 100")
        return {"agents":agents,"runs":runs,"counts":counts,"usage":usage,"approvals":approvals,"schedules":schedules,"notes":notes,"updated_at":now()}

    @app.post("/api/agents", status_code=201)
    def create_agent(body: AgentInput):
        with db.connect() as tx:
            return add_agent(tx, body.name.strip(), body.role.strip(), body.provider, body.tools, body.enabled)

    @app.put("/api/agents/{aid}")
    def update_agent(aid:str, body: AgentInput):
        import json
        if any(t not in TOOLS for t in body.tools):
            raise DomainError("Invalid tool.")
        with db.connect() as tx:
            get_agent(tx,aid)
            tx.execute("UPDATE agents SET name=?,role=?,provider=?,enabled=?,tools=? WHERE id=?", (body.name.strip(),body.role.strip(),body.provider,int(body.enabled),json.dumps(list(dict.fromkeys(body.tools))),aid))
            return get_agent(tx,aid)

    @app.post("/api/runs",status_code=201)
    def launch(body:RunInput):
        with db.connect() as tx:
            return enqueue(tx,body.agent_id,body.workflow,body.input,body.publish,body.request_key,body.reviewer_id)

    @app.get("/api/runs/{rid}")
    def get_run(rid:str):
        with db.connect() as tx:
            r=tx.one("SELECT * FROM runs WHERE id=?",(rid,))
            if not r:
                raise DomainError("Run not found.",404)
            return {"run":r,"events":tx.all("SELECT * FROM events WHERE run_id=? ORDER BY ordinal",(rid,)),"approval":tx.one("SELECT * FROM approvals WHERE run_id=?",(rid,)),"note":tx.one("SELECT * FROM notes WHERE run_id=?",(rid,))}

    @app.post("/api/runs/{rid}/cancel")
    def cancel(rid:str):
        with db.connect() as tx:
            row=tx.one("SELECT * FROM runs WHERE id=?",(rid,))
            if not row:
                raise DomainError("Run not found.",404)
            c=tx.execute("UPDATE runs SET status='cancelled',finished_at=? WHERE id=? AND status IN ('queued','running','awaiting_approval','queued_publish','running_publish')",(now(),rid))
            if not c.rowcount:
                raise DomainError("Run is already terminal.",409)
            tx.execute("UPDATE approvals SET status='cancelled',decided_at=? WHERE run_id=? AND status='pending'",(now(),rid))
            log(tx,rid,"cancelled","Operator cancelled run. An in-flight provider request may still incur usage.")
            return tx.one("SELECT * FROM runs WHERE id=?",(rid,))

    @app.post("/api/runs/{rid}/retry",status_code=201)
    def retry(rid:str):
        with db.connect() as tx:
            r=tx.one("SELECT * FROM runs WHERE id=?",(rid,))
            if not r: raise DomainError("Run not found.",404)
            if r["status"] not in ("failed","cancelled"): raise DomainError("Only failed or cancelled runs can be retried.",409)
            return enqueue(tx,r["agent_id"],r["workflow"],r["input"],bool(r["publish"]),reviewer_id=r["reviewer_id"])

    @app.post("/api/approvals/{approval_id}/decision")
    def decide(approval_id:str,body:Decision):
        with db.connect() as tx:
            a=tx.one("SELECT * FROM approvals WHERE id=?",(approval_id,))
            if not a: raise DomainError("Approval not found.",404)
            run_id=a["run_id"]
            new_status="queued_publish" if body.approve else "cancelled"
            c=tx.execute("UPDATE runs SET status=?,finished_at=? WHERE id=? AND status='awaiting_approval'",(new_status,None if body.approve else now(),run_id))
            if c.rowcount!=1: raise DomainError("This request is no longer awaiting approval.",409)
            c=tx.execute("UPDATE approvals SET status=?,decision_reason=?,decided_at=? WHERE id=? AND status='pending'",("approved" if body.approve else "rejected",body.reason,now(),approval_id))
            if c.rowcount!=1: raise DomainError("Approval already resolved.",409)
            log(tx,run_id,"decision","Human approved archive write." if body.approve else "Human rejected archive write; no note saved.")
            return tx.one("SELECT * FROM approvals WHERE id=?",(approval_id,))

    @app.post("/api/schedules",status_code=201)
    def create_schedule(body:ScheduleInput):
        with db.connect() as tx:
            agent=get_agent(tx,body.agent_id)
            check_agent(agent,[WORKFLOWS[body.workflow]["tool"]]+(["publish_note"] if body.publish else []))
            sid=uid()
            tx.execute("INSERT INTO schedules VALUES (?,?,?,?,?,?,?,?,?,?)",(sid,body.agent_id,body.name,body.workflow,body.input,int(body.publish),body.interval_minutes,1,now() if body.run_now else after(body.interval_minutes),now()))
            return tx.one("SELECT * FROM schedules WHERE id=?",(sid,))

    @app.patch("/api/schedules/{sid}")
    def set_schedule(sid:str,body:Enabled):
        with db.connect() as tx:
            row=tx.one("SELECT * FROM schedules WHERE id=?",(sid,))
            if not row: raise DomainError("Schedule not found.",404)
            tx.execute("UPDATE schedules SET enabled=?,next_at=? WHERE id=?",(int(body.enabled),after(row["interval_minutes"]) if body.enabled else row["next_at"],sid))
            return tx.one("SELECT * FROM schedules WHERE id=?",(sid,))

    @app.delete("/api/schedules/{sid}")
    def delete_schedule(sid:str):
        with db.connect() as tx:
            if not tx.execute("DELETE FROM schedules WHERE id=?",(sid,)).rowcount:
                raise DomainError("Schedule not found.",404)
            return {"deleted":True}

    # Built React assets served on the same origin. API and UI may run together in Docker.
    static=Path(os.getenv("FRONTEND_DIST","frontend/dist"))
    if static.is_dir() and (static/"index.html").exists():
        app.mount("/assets",StaticFiles(directory=static/"assets"),name="assets")
        @app.get("/")
        def homepage(): return FileResponse(static/"index.html")
    else:
        @app.get("/")
        def homepage(): return {"name":"Mission Control","frontend":"Build frontend with npm ci && npm run build, then restart.","api_docs":"/docs"}
    return app

app=build_app()
