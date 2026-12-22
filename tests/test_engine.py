import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend.main import build_app
from backend.providers import generate, ProviderError, ModelResult
from backend.mcp_adapter import call_mcp
from backend.tools import inspect_evidence
import httpx

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.url = "sqlite:///" + self.temp.name + "/test.db"
        self.app = build_app(self.url, seed_demo=False, worker=False)
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.engine = self.app.state.engine
        self.agent = self.make_agent("Atlas", ["summarize_input", "publish_note"])
        self.reviewer = self.make_agent("Reviewer", ["summarize_input"])
    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp.cleanup()
    def make_agent(self, name, tools):
        r = self.client.post("/api/agents", json={"name":name,"role":"Evidence processing","tools":tools})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()
    def launch(self, **kwargs):
        payload = {"agent_id":self.agent["id"],"workflow":"research_digest","input":"Evidence: reports reduced manual work.",**kwargs}
        r = self.client.post("/api/runs", json=payload)
        self.assertEqual(r.status_code,201,r.text)
        return r.json()
    def detail(self,rid):
        return self.client.get("/api/runs/"+rid).json()
    def decide(self, aid, approve=True):
        return self.client.post(f"/api/approvals/{aid}/decision",json={"approve":approve,"reason":"Reviewed evidence"})

    def test_approval_and_handoff_exactly_once(self):
        r=self.launch(publish=True,reviewer_id=self.reviewer["id"])
        self.assertTrue(self.engine.tick())
        d=self.detail(r["id"])
        self.assertEqual(d["run"]["status"],"awaiting_approval")
        self.assertIsNone(d["note"])
        self.assertIn("handoff",[e["event_type"] for e in d["events"]])
        self.assertEqual(d["run"]["tokens_in"],0)
        self.assertEqual(self.decide(d["approval"]["id"]).status_code,200)
        self.assertEqual(self.decide(d["approval"]["id"]).status_code,409)
        self.assertTrue(self.engine.tick())
        self.assertFalse(self.engine.tick())
        d=self.detail(r["id"])
        self.assertEqual(d["run"]["status"],"succeeded")
        self.assertIsNotNone(d["note"])
        self.assertEqual(len(self.client.get("/api/overview").json()["notes"]),1)

    def test_rejection_never_archives(self):
        r=self.launch(publish=True)
        self.engine.tick()
        self.assertEqual(self.decide(self.detail(r["id"])["approval"]["id"],False).status_code,200)
        self.assertFalse(self.engine.tick())
        self.assertEqual(self.detail(r["id"])["run"]["status"],"cancelled")
        self.assertIsNone(self.detail(r["id"])["note"])

    def test_idempotency_and_conflict(self):
        r=self.launch(request_key="abc")
        self.assertEqual(r["id"],self.launch(request_key="abc")["id"])
        res=self.client.post("/api/runs",json={"agent_id":self.agent["id"],"workflow":"research_digest","input":"different","request_key":"abc"})
        self.assertEqual(res.status_code,409)

    def test_permission_denied(self):
        res=self.client.post("/api/runs",json={"agent_id":self.reviewer["id"],"workflow":"research_digest","input":"evidence","publish":True})
        self.assertEqual(res.status_code,403)

    def test_permission_revoked_before_write(self):
        r=self.launch(publish=True); self.engine.tick()
        self.decide(self.detail(r["id"])["approval"]["id"])
        self.client.put("/api/agents/"+self.agent["id"],json={"name":"Atlas","role":"Evidence processing","tools":["summarize_input"]})
        self.engine.tick()
        d=self.detail(r["id"])
        self.assertEqual(d["run"]["status"],"failed")
        self.assertIsNone(d["note"])

    def test_cancellation_retry(self):
        r=self.launch()
        self.assertEqual(self.client.post("/api/runs/"+r["id"]+"/cancel").status_code,200)
        self.assertFalse(self.engine.tick())
        retry=self.client.post("/api/runs/"+r["id"]+"/retry")
        self.assertEqual(retry.status_code,201)
        self.assertNotEqual(retry.json()["id"],r["id"])
        self.engine.tick()
        self.assertEqual(self.detail(retry.json()["id"])["run"]["status"],"succeeded")

    def test_restart_recovery_and_persistence(self):
        r=self.launch()
        with self.app.state.db.connect() as tx:
            tx.execute("UPDATE runs SET status='running' WHERE id=?",(r["id"],))
        self.engine.recover()
        with TestClient(build_app(self.url,seed_demo=False,worker=False)) as other:
            self.assertEqual(other.get("/api/runs/"+r["id"]).json()["run"]["status"],"failed")

    def test_schedule_runs_once_and_pause(self):
        res=self.client.post("/api/schedules",json={"name":"Daily review","agent_id":self.agent["id"],"workflow":"research_digest","input":"Observations","interval_minutes":60,"run_now":True})
        self.assertEqual(res.status_code,201,res.text)
        sid=res.json()["id"]
        self.assertTrue(self.engine.tick())
        self.assertFalse(self.engine.tick())
        d=self.client.get("/api/overview").json()
        self.assertEqual(d["counts"]["succeeded"],1)
        self.assertEqual(self.client.patch("/api/schedules/"+sid,json={"enabled":False}).status_code,200)
        self.assertEqual(self.client.delete("/api/schedules/"+sid).status_code,200)

    def test_reported_usage_and_provider_failure(self):
        self.engine.model=lambda *args: ModelResult("Provider output",99,31,0.002,"provider-reported")
        r=self.launch(); self.engine.tick()
        self.assertEqual(self.detail(r["id"])["run"]["tokens_in"],99)
        def fail(*args): raise ProviderError("Provider unavailable.")
        self.engine.model=fail
        r=self.launch(); self.engine.tick()
        self.assertEqual(self.detail(r["id"])["run"]["status"],"failed")

    def test_cross_origin(self):
        r=self.client.post("/api/runs",headers={"origin":"https://not-my-origin.invalid"},json={})
        self.assertEqual(r.status_code,403)

    def test_mcp_transport(self):
        with patch.dict(os.environ,{"TOOL_TRANSPORT":"mcp"}):
            r=self.launch(); self.engine.tick()
        self.assertEqual(self.detail(r["id"])["run"]["status"],"succeeded")

class ProviderTests(unittest.TestCase):
    def test_authentication(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{"MISSION_CONTROL_TOKEN":"test-secret"}):
            with TestClient(build_app("sqlite:///"+d+"/test.db",seed_demo=False,worker=False)) as c:
                self.assertEqual(c.get("/api/health").status_code,200)
                self.assertEqual(c.get("/api/overview").status_code,401)
                self.assertEqual(c.get("/api/overview",headers={"Authorization":"Bearer test-secret"}).status_code,200)
    def test_openai_response_and_cost(self):
        def fake(req):
            self.assertEqual(req.url.path,"/v1/responses")
            self.assertEqual(req.headers["Authorization"],"Bearer test-key")
            return httpx.Response(200,json={"status":"completed","output":[{"type":"message","content":[{"type":"output_text","text":"Review"}]}],"usage":{"input_tokens":1000,"output_tokens":500}})
        real=httpx.Client
        with patch.dict(os.environ,{"OPENAI_API_KEY":"test-key","OPENAI_MODEL":"test-model","OPENAI_INPUT_USD_PER_MTOK":"2","OPENAI_OUTPUT_USD_PER_MTOK":"4"}),patch("backend.providers.httpx.Client",side_effect=lambda **kw:real(transport=httpx.MockTransport(fake),**kw)):
            r=generate("openai","research_digest",{"excerpt":"Evidence"})
            self.assertEqual((r.tokens_in,r.tokens_out,r.cost_usd),(1000,500,0.004))
    def test_ollama_response(self):
        real=httpx.Client
        with patch.dict(os.environ,{"OLLAMA_BASE_URL":"http://127.0.0.1:11434","OLLAMA_MODEL":"test-model"}),patch("backend.providers.httpx.Client",side_effect=lambda **kw:real(transport=httpx.MockTransport(lambda req:httpx.Response(200,json={"message":{"content":"Review"},"prompt_eval_count":14,"eval_count":7})),**kw)):
            r=generate("ollama","research_digest",{"excerpt":"Evidence"})
            self.assertEqual((r.tokens_in,r.tokens_out),(14,7))
    def test_mcp_matches_direct(self):
        r=asyncio.run(call_mcp("inspect_evidence","API: healthy\nBackup: failed"))
        self.assertEqual(r,inspect_evidence("API: healthy\nBackup: failed"))

if __name__=="__main__": unittest.main()
