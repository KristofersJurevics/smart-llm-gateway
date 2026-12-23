import json,os,tempfile,unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from llm_gateway.core import *
from llm_gateway.governance import *
from llm_gateway.providers import *
class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.ledger=Ledger(Path(self.temp.name)/"test.sqlite")
    def tearDown(self):self.temp.cleanup()
    def gateway(self,primary,backup,policy=TeamPolicy(10000),retries=1,circuit=None):
        return Gateway([Route(primary),Route(backup)],self.ledger,MemoryBucket(100,.001),{"a":policy,"b":policy},circuit=circuit,retries=retries)
    def test_transient_fallback_and_circuit(self):
        g=self.gateway(DemoProvider("primary",[ProviderError("http_503",True)]*4),DemoProvider("backup"))
        r=g.complete("a","hello");self.assertEqual(r["provider"],"backup");self.assertEqual(len(r["attempts"]),3)
        self.assertEqual(self.ledger.report("a")["unknown_attempts"],2)
        second=g.complete("a","hello");self.assertEqual(second["attempts"][0]["outcome"],"circuit_open")
    def test_permanent_failure_no_fallback(self):
        g=self.gateway(DemoProvider("primary",[ProviderError("http_401",False,False)]),DemoProvider("backup"))
        r=g.complete("a","hello");self.assertEqual(r["status"],"rejected");self.assertEqual(len(r["attempts"]),1);self.assertEqual(self.ledger.report("a")["accounted_tokens"],0)
    def test_budget_denial_and_team_isolation(self):
        g=Gateway([Route(DemoProvider("a"))],self.ledger,MemoryBucket(),{"a":TeamPolicy(4),"b":TeamPolicy(1000)})
        self.assertEqual(g.complete("a","hello")["attempts"][0]["outcome"],"budget_blocked")
        self.assertEqual(g.complete("b","hello")["status"],"ok")
    def test_atomic_reservation(self):
        def reserve(_):
            try:self.ledger.reserve("a","provider",60,0,100,0);return True
            except LimitError:return False
        with ThreadPoolExecutor(max_workers=8) as p: self.assertEqual(sum(p.map(reserve,range(20))),1)
    def test_rate_limit_refill(self):
        now=[0];b=MemoryBucket(1,1,lambda:now[0]);self.assertTrue(b.allow("a"));self.assertFalse(b.allow("a"));self.assertTrue(b.allow("b"));now[0]=1;self.assertTrue(b.allow("a"))
    def test_half_open_single_probe(self):
        now=[0];c=Circuit(1,5,lambda:now[0]);c.result("p",True);self.assertFalse(c.allow("p"));now[0]=5;self.assertTrue(c.allow("p"));self.assertFalse(c.allow("p"));c.result("p",False);self.assertTrue(c.allow("p"))
    def test_credentials_and_real_provider_payload_contract(self):
        calls=[]
        def fake(url,body,headers,timeout):
            calls.append((url,body,headers));return {"choices":[{"message":{"content":"ok"}}],"usage":{"prompt_tokens":2,"completion_tokens":3}}
        with patch.dict(os.environ,{"ALLOW_PAID_PROVIDERS":"1"}):
            p=HTTPProvider("openai","configured-model",key="fake-test-only",transport=fake)
            self.assertEqual(p.complete("hello",4).output_tokens,3)
        self.assertEqual(calls[0][0],"https://api.openai.com/v1/chat/completions")
        self.assertEqual(calls[0][1]["max_completion_tokens"],4)
        with patch.dict(os.environ,{"ALLOW_PAID_PROVIDERS":"0"}):
            with self.assertRaises(ValueError):HTTPProvider("openai","model",key="fake")
    def test_ollama_json_and_anthropic_contract(self):
        calls=[]
        def ollama(url,body,headers,timeout):
            calls.append((url,body,headers))
            return {"message":{"content":"{}"},"prompt_eval_count":10,"eval_count":2}
        result=HTTPProvider("ollama","configured",transport=ollama).complete("Return JSON",10,json_mode=True)
        self.assertEqual(result.text,"{}")
        self.assertEqual(calls[-1][1]["format"],"json")
        def anthropic(url,body,headers,timeout):
            calls.append((url,body,headers))
            return {"content":[{"type":"text","text":"ok"}],"usage":{"input_tokens":5,"output_tokens":2}}
        with patch.dict(os.environ,{"ALLOW_PAID_PROVIDERS":"1"}):
            self.assertEqual(HTTPProvider("anthropic","configured",key="fake",transport=anthropic).complete("hello",5).input_tokens,5)
        self.assertEqual(calls[-1][2]["anthropic-version"],"2023-06-01")
    def test_api(self):
        from fastapi.testclient import TestClient
        from llm_gateway.api import create_app
        config={"team":{"token":"test-token-abcdefghijklmnopqrstuvwxyz","daily_tokens":1000,"daily_cost_microusd":0}}
        with patch.dict(os.environ,{"GATEWAY_DB":str(Path(self.temp.name)/"api.sqlite"),"GATEWAY_TEAMS_JSON":json.dumps(config),"GATEWAY_PROVIDER_ORDER":"ollama"}):
            c=TestClient(create_app())
            self.assertEqual(c.post("/v1/complete",json={"prompt":"hello"}).status_code,401)
            self.assertEqual(c.get("/v1/usage",headers={"Authorization":"Bearer bad"}).status_code,403)
            self.assertEqual(c.get("/v1/usage",headers={"Authorization":"Bearer "+config["team"]["token"]}).status_code,200)
            r=c.post("/demo",json={"scenario":"provider_outage"}).json()
            self.assertEqual(r["requests"][0]["provider"],"demo-backup");self.assertIn("llm_gateway_attempts_total",r["metrics"])
    def test_scenarios(self):
        from llm_gateway.api import scenario
        for name in ["healthy","rate_limit","provider_outage","budget","circuit","team_isolation"]:
            r=scenario(name,"hello");self.assertTrue(r["requests"])
        self.assertEqual(scenario("rate_limit","hello")["requests"][1]["status"],"limited")
        self.assertEqual(scenario("team_isolation","hello")["requests"][1]["status"],"ok")
