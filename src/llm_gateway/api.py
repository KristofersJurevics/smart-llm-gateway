"""Local control-plane API. Never expose the development demo on the public internet."""
import json,os,secrets,tempfile
from pathlib import Path
from importlib.resources import files
from typing import Literal
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import HTMLResponse,PlainTextResponse
from pydantic import BaseModel,Field
from .core import Gateway,Route,TeamPolicy,Circuit
from .governance import Ledger,MemoryBucket,RedisBucket,LimitError
from .providers import HTTPProvider,DemoProvider,ProviderError

class Ask(BaseModel):
    prompt:str=Field(min_length=1,max_length=4000)
    max_tokens:int=Field(default=128,ge=1,le=512,strict=True)
    json_mode:bool=False
class Scenario(BaseModel):
    scenario:Literal["healthy","rate_limit","provider_outage","budget","circuit","team_isolation"]
    prompt:str=Field(default="Explain resilient routing in one sentence.",min_length=1,max_length=4000)

from .scenarios import scenario

def configured():
    raw=json.loads(os.getenv("GATEWAY_TEAMS_JSON","{}"))
    if not isinstance(raw,dict):raise ValueError("GATEWAY_TEAMS_JSON must be object")
    keys={};policies={}
    for team,p in raw.items():
        if not isinstance(team,str) or not 1<=len(team)<=64 or not team.replace("-","").replace("_","").isalnum():raise ValueError("Invalid team")
        token=p["token"]
        if not isinstance(token,str) or len(token)<24 or token in keys:raise ValueError("Team tokens must be distinct and >=24 characters")
        keys[token]=team
        limits=(p["daily_tokens"],p["daily_cost_microusd"])
        if any(type(x)is not int or x<0 or x>10**12 for x in limits):raise ValueError("Invalid team budgets")
        policies[team]=TeamPolicy(*limits)
    routes=[]
    for name in os.getenv("GATEWAY_PROVIDER_ORDER","ollama").split(","):
        if name=="ollama":
            routes.append(Route(HTTPProvider("ollama",os.getenv("OLLAMA_MODEL","qwen3:0.6b"))))
        elif name in {"openai","anthropic"}:
            prefix=name.upper()
            price=[int(os.environ[f"{prefix}_{kind}_MICROUSD_PER_TOKEN"]) for kind in ("INPUT","OUTPUT")]
            if any(x<=0 for x in price):raise ValueError("Cloud route needs positive operator-configured prices")
            routes.append(Route(HTTPProvider(name,os.environ[prefix+"_MODEL"],key=os.environ[prefix+"_API_KEY"]),*price))
        else:raise ValueError("Unknown configured provider")
    redis_url=os.getenv("REDIS_URL")
    limiter=RedisBucket(redis_url) if redis_url else MemoryBucket()
    tracer=None
    if os.getenv("ENABLE_OTEL")=="1":
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor,ConsoleSpanExporter
        tp=TracerProvider();tp.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()));tracer=tp.get_tracer("llm-gateway")
    return Gateway(routes,Ledger(Path(os.getenv("GATEWAY_DB",".cache/gateway.sqlite"))),limiter,policies,tracer=tracer),keys

def create_app():
    app=FastAPI(title="Smart LLM Gateway",version="0.1.0")
    g,keys=configured()
    def auth(authorization):
        if not authorization or not authorization.startswith("Bearer "):raise HTTPException(401,"Missing bearer token")
        token=authorization[7:]
        team=next((v for k,v in keys.items() if secrets.compare_digest(k.encode(),token.encode())),None)
        if team is None:raise HTTPException(403,"Invalid team token")
        return team
    @app.get("/",response_class=HTMLResponse,include_in_schema=False)
    def home():return files("llm_gateway").joinpath("demo.html").read_text()
    @app.post("/demo")
    def demo(body:Scenario):
        result=scenario(body.scenario,body.prompt)
        for request in result["requests"]:
            for attempt in request["attempts"]:
                g.mark(attempt["provider"],attempt["outcome"],attempt.get("latency_ms",0)/1000)
        return result
    @app.get("/health")
    def health():return {"status":"ok","provider_order":[r.provider.name for r in g.routes],"configured_teams":len(keys),"rate_limit_backend":type(g.limiter).__name__}
    @app.post("/v1/complete")
    def complete(body:Ask,authorization:str|None=Header(default=None)):
        team=auth(authorization)
        try:r=g.complete(team,body.prompt,body.max_tokens,json_mode=body.json_mode)
        except LimitError as e:raise HTTPException(503 if str(e)=="rate_store_unavailable" else 429,str(e)) from None
        except ValueError as e:raise HTTPException(400,str(e)) from None
        if r["status"]!="ok":
            status=429 if any(a["outcome"]=="budget_blocked" for a in r["attempts"]) else (502 if r["status"]=="rejected" else 503)
            raise HTTPException(status,r)
        return r
    @app.get("/v1/usage")
    def budget(authorization:str|None=Header(default=None)):
        team=auth(authorization);return {**g.ledger.report(team),"policy":g.policies[team].__dict__}
    @app.get("/metrics",response_class=PlainTextResponse)
    def metrics():return g.metrics()
    return app
app=create_app()
