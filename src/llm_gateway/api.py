"""Local control-plane API. Never expose the development demo on the public internet."""
import json,os,secrets,tempfile,time
from pathlib import Path
from importlib.resources import files
from typing import Literal
from fastapi import FastAPI, HTTPException, Header, Response
from fastapi.responses import HTMLResponse,PlainTextResponse,JSONResponse
from fastapi.exceptions import RequestValidationError
from .compat import ChatRequest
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
    raw=json.loads(os.getenv("GATEWAY_TEAMS_JSON") or "{}")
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

def create_app(gateway=None, team_keys=None):
    app=FastAPI(title="Smart LLM Gateway",version="0.2.0")
    g,keys=configured() if gateway is None else (gateway,team_keys or {})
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
    def route(team,prompt,max_tokens,json_mode=False,messages=None):
        try:r=g.complete(team,prompt,max_tokens,json_mode=json_mode,messages=messages)
        except LimitError as e:raise HTTPException(503 if str(e)=="rate_store_unavailable" else 429,str(e)) from None
        except ValueError as e:raise HTTPException(400,str(e)) from None
        if r["status"]!="ok":
            status=429 if any(a["outcome"]=="budget_blocked" for a in r["attempts"]) else (502 if r["status"]=="rejected" else 503)
            raise HTTPException(status,r)
        return r
    @app.post("/v1/complete")
    def complete(body:Ask,authorization:str|None=Header(default=None)):
        return route(auth(authorization),body.prompt,body.max_tokens,body.json_mode)
    @app.get("/v1/models")
    def models(authorization:str|None=Header(default=None)):
        auth(authorization)
        return {"object":"list","data":[{"id":"auto","object":"model","created":0,"owned_by":"smart-llm-gateway"}]}
    def compat_error(status,code):
        kind="invalid_request_error" if status<500 and status!=429 else ("rate_limit_error" if status==429 else "server_error")
        return JSONResponse(status_code=status,content={"error":{"message":code,"type":kind,"param":None,"code":code}})
    @app.exception_handler(RequestValidationError)
    async def validation_error(request,exc):
        # Avoid echoing prompts or unsupported request field values into API errors.
        if request.url.path=="/v1/chat/completions":return compat_error(400,"unsupported_or_invalid_chat_request")
        return JSONResponse(status_code=422,content={"detail":"Invalid request"})
    @app.post("/v1/chat/completions")
    def chat(body:ChatRequest,response:Response,authorization:str|None=Header(default=None)):
        try:
            team=auth(authorization)
            messages=[m.model_dump() for m in body.messages]
            r=route(team,messages[-1]["content"],body.max_completion_tokens or body.max_tokens or 128,
                    body.response_format is not None and body.response_format.type=="json_object",messages)
        except HTTPException as e:
            code=e.detail if isinstance(e.detail,str) else "gateway_unavailable"
            return compat_error(e.status_code,code)
        response.headers["X-Gateway-Provider"]=r["provider"]
        response.headers["X-Gateway-Trace-Id"]=r["trace_id"]
        return {"id":"chatcmpl-"+r["trace_id"],"object":"chat.completion","created":int(time.time()),
                "model":r["model"],"choices":[{"index":0,"message":{"role":"assistant","content":r["text"]},"finish_reason":r["finish_reason"]}],
                "usage":{"prompt_tokens":r["input_tokens"],"completion_tokens":r["output_tokens"],"total_tokens":r["input_tokens"]+r["output_tokens"]}}
    @app.get("/v1/usage")
    def budget(authorization:str|None=Header(default=None)):
        team=auth(authorization);return {**g.ledger.report(team),"policy":g.policies[team].__dict__}
    @app.get("/metrics",response_class=PlainTextResponse)
    def metrics():return g.metrics()
    return app
app=create_app()
