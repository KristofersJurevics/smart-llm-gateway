import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from llm_gateway.api import create_app
from llm_gateway.core import Circuit, Gateway, Route, TeamPolicy
from llm_gateway.governance import Ledger, MemoryBucket
from llm_gateway.providers import HTTPProvider, ProviderError

TOKEN = "test-token-abcdefghijklmnopqrstuvwxyz"
HISTORY = [{"role":"system","content":"Be brief."},
           {"role":"user","content":"What is failover?"},
           {"role":"assistant","content":"Using a backup."},
           {"role":"user","content":"Give a short example."}]


class CompatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.calls = []
        def fail(url, body, headers, timeout):
            self.calls.append(("primary", body))
            raise ProviderError("http_503", True)
        def succeed(url, body, headers, timeout):
            self.calls.append(("backup", body))
            return {"message":{"content":"Switch to a healthy model."},
                    "prompt_eval_count":23,"eval_count":6,"done_reason":"stop"}
        with patch.dict(os.environ, {"ALLOW_PAID_PROVIDERS":"1"}):
            primary = HTTPProvider("openai","configured",key="test-only",transport=fail)
        backup = HTTPProvider("ollama","local",transport=succeed)
        self.gateway = Gateway([Route(primary,1,1),Route(backup)],
                               Ledger(Path(self.tmp.name)/"test.sqlite"),
                               MemoryBucket(capacity=50),
                               {"team":TeamPolicy(10000,10000),"other":TeamPolicy(1,0)},
                               circuit=Circuit(threshold=1),sleeper=lambda _:None)
        self.client = TestClient(create_app(self.gateway,{TOKEN:"team","other-token-abcdefghijklmnop":"other"}))
        self.headers={"Authorization":"Bearer "+TOKEN}
        self.body={"model":"auto","messages":HISTORY,"max_completion_tokens":12}

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_chat_failover_preserves_roles_and_usage(self):
        r=self.client.post("/v1/chat/completions",json=self.body,headers=self.headers)
        self.assertEqual(r.status_code,200,r.text)
        data=r.json()
        self.assertEqual(data["object"],"chat.completion")
        self.assertEqual(data["choices"][0]["finish_reason"],"stop")
        self.assertEqual(data["usage"]["total_tokens"],29)
        self.assertEqual(r.headers["X-Gateway-Provider"],"ollama")
        self.assertEqual(len(r.headers["X-Gateway-Trace-Id"]),32)
        self.assertEqual([c[1]["messages"] for c in self.calls],[HISTORY,HISTORY])
        usage=self.client.get("/v1/usage",headers=self.headers).json()
        self.assertEqual(usage["attempts"],2)
        self.assertEqual(usage["unknown_attempts"],1)

    def test_models_and_auth(self):
        self.assertEqual(self.client.get("/v1/models").status_code,401)
        r=self.client.get("/v1/models",headers=self.headers)
        self.assertEqual(r.json()["data"][0]["id"],"auto")
        self.assertEqual(self.client.post("/v1/chat/completions",json=self.body).status_code,401)
        self.assertEqual(self.client.post("/v1/chat/completions",json=self.body,headers={"Authorization":"Bearer invalid"}).status_code,403)
        self.assertEqual(self.calls,[])

    def test_unsupported_requests_fail_without_provider_calls(self):
        for extra in [{"stream":True},{"temperature":0.5},{"model":"arbitrary"},
                      {"tools":[]},{"max_tokens":12},{"messages":[{"role":"user","content":[{"type":"text","text":"hi"}]}]},
                      {"messages":[{"role":"assistant","content":"oops"}]},
                      {"messages":[{"role":"user","content":"private-test"},{"role":"system","content":"bad"}]},
                      {"messages":[{"role":"user","content":"x"*3000},{"role":"assistant","content":"y"*1001},{"role":"user","content":"z"}]}]:
            with self.subTest(extra=extra.keys()):
                r=self.client.post("/v1/chat/completions",json={**self.body,**extra},headers=self.headers)
                self.assertEqual(r.status_code,400,r.text)
                self.assertIn("error",r.json())
                self.assertNotIn("private-test",r.text)
        self.assertEqual(self.calls,[])

    def test_budget_denial_and_json_format(self):
        other={"Authorization":"Bearer other-token-abcdefghijklmnop"}
        self.assertEqual(self.client.post("/v1/chat/completions",json=self.body,headers=other).status_code,429)
        self.assertEqual(self.calls,[])
        r=self.client.post("/v1/chat/completions",json={**self.body,"response_format":{"type":"json_object"}},headers=self.headers)
        self.assertEqual(r.status_code,200)
        self.assertEqual(self.calls[0][1]["response_format"],{"type":"json_object"})
        self.assertEqual(self.calls[1][1]["format"],"json")

    def test_anthropic_system_mapping(self):
        def transport(url,body,headers,timeout):
            self.assertEqual(body["system"],"Be brief.")
            self.assertEqual(body["messages"],HISTORY[1:])
            return {"content":[{"type":"text","text":"done"}],"usage":{"input_tokens":8,"output_tokens":2},"stop_reason":"max_tokens"}
        with patch.dict(os.environ,{"ALLOW_PAID_PROVIDERS":"1"}):
            p=HTTPProvider("anthropic","configured",key="test-only",transport=transport)
        self.assertEqual(p.complete("last",5,messages=HISTORY).finish_reason,"length")

    @unittest.skipUnless(importlib.util.find_spec("openai"),"OpenAI SDK installed in CI")
    def test_real_openai_sdk_client(self):
        from openai import OpenAI
        sdk=OpenAI(base_url="http://testserver/v1",api_key=TOKEN,http_client=self.client,max_retries=0)
        available=sdk.models.list()
        self.assertEqual(available.data[0].id,"auto")
        r=sdk.chat.completions.create(model="auto",messages=HISTORY,max_completion_tokens=12)
        self.assertEqual(r.choices[0].message.content,"Switch to a healthy model.")
        self.assertEqual(r.usage.total_tokens,29)

    def test_ollama_url_is_operator_bounded(self):
        with patch.dict(os.environ,{"OLLAMA_BASE_URL":"http://example.invalid"}):
            with self.assertRaises(ValueError):
                HTTPProvider("ollama","local")
        with patch.dict(os.environ,{"OLLAMA_BASE_URL":"http://ollama:11434"}):
            self.assertEqual(HTTPProvider("ollama","local").ollama_url,"http://ollama:11434/api/chat")
