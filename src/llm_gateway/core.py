"""Bounded failover, circuit breaking and privacy-preserving telemetry."""
from collections import Counter
from dataclasses import dataclass
from contextlib import nullcontext
import json,threading,time,uuid
from .providers import ProviderError, Completion
from .governance import LimitError

@dataclass(frozen=True)
class TeamPolicy:
    daily_tokens:int=100_000
    daily_cost_microusd:int=0
@dataclass(frozen=True)
class Route:
    provider:object
    input_microusd_per_token:int=0
    output_microusd_per_token:int=0
    def cost(self,i,o):return i*self.input_microusd_per_token+o*self.output_microusd_per_token

class Circuit:
    def __init__(self,threshold=2,cooldown=30,clock=time.monotonic):
        self.threshold=threshold;self.cooldown=cooldown;self.clock=clock;self.lock=threading.Lock();self.states={}
    def allow(self,key):
        with self.lock:
            failures,opened,probe=self.states.get(key,(0,None,False))
            if opened is None:return True
            if probe or self.clock()-opened<self.cooldown:return False
            self.states[key]=(failures,opened,True);return True
    def result(self,key,failed,transient=True):
        with self.lock:
            f,opened,probe=self.states.get(key,(0,None,False))
            if not failed or not transient:self.states.pop(key,None);return
            f+=1
            self.states[key]=(f,self.clock() if probe or f>=self.threshold else None,False)
    def release(self,key):
        with self.lock:
            f,opened,probe=self.states.get(key,(0,None,False))
            if probe:self.states[key]=(f,opened,False)

class Gateway:
    def __init__(self,routes,ledger,limiter,policies,*,circuit=None,tracer=None,retries=1,sleeper=time.sleep):
        if not routes or len(routes)>5 or len({r.provider.name for r in routes})!=len(routes) or not 0<=retries<=2:raise ValueError("Invalid routes or retries")
        if any(min(r.input_microusd_per_token,r.output_microusd_per_token)<0 for r in routes):raise ValueError("Negative pricing")
        self.routes=routes;self.ledger=ledger;self.limiter=limiter;self.policies=policies;self.circuit=circuit or Circuit();self.tracer=tracer;self.retries=retries;self.sleeper=sleeper
        self.lock=threading.Lock();self.counts=Counter();self.latency=Counter()
    def mark(self,provider,outcome,elapsed=0):
        with self.lock:self.counts[(provider,outcome)]+=1;self.latency[provider]+=elapsed
    def complete(self,team,prompt,max_tokens=128,*,json_mode=False,messages=None):
        if team not in self.policies:raise PermissionError("unknown_team")
        if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>4000 or type(max_tokens)is not int or not 1<=max_tokens<=512:raise ValueError("Invalid request bounds")
        if messages is not None:
            if (not isinstance(messages,list) or not 1<=len(messages)<=32 or
                any(not isinstance(m,dict) or set(m)!={"role","content"} or
                    m["role"] not in {"system","user","assistant"} or
                    not isinstance(m["content"],str) or not m["content"].strip()
                    for m in messages) or messages[-1]["role"]!="user" or
                any(m["role"]=="system" for m in messages[1:]) or
                sum(len(m["content"]) for m in messages)>4000):
                raise ValueError("Invalid or unsupported chat history")
        if not self.limiter.allow(team):raise LimitError("rate_limited")
        policy=self.policies[team];attempts=[];trace_id=uuid.uuid4().hex
        # UTF-8 bytes plus message overhead is a deliberately conservative estimate,
        # not a provider tokenizer or a guaranteed cost cap.
        estimated_input=(len(json.dumps(messages,ensure_ascii=False).encode("utf-8")) if messages is not None else len(prompt.encode("utf-8")))+128
        for route in self.routes:
            provider=route.provider;name=provider.name
            for i in range(self.retries+1):
                if not self.circuit.allow(name):
                    attempts.append({"provider":name,"outcome":"circuit_open"});self.mark(name,"circuit_open");break
                try: rid=self.ledger.reserve(team,name,estimated_input+max_tokens,route.cost(estimated_input,max_tokens),policy.daily_tokens,policy.daily_cost_microusd)
                except LimitError:
                    self.circuit.release(name);attempts.append({"provider":name,"outcome":"budget_blocked"});self.mark(name,"budget_blocked");break
                start=time.perf_counter()
                span=self.tracer.start_as_current_span("llm.provider_attempt") if self.tracer else nullcontext()
                try:
                    with span as s:
                        if s:s.set_attribute("llm.provider",name)
                        try:
                            options={}
                            if json_mode:options["json_mode"]=True
                            if messages is not None:options["messages"]=messages
                            result=provider.complete(prompt,max_tokens,**options)
                        except ProviderError as e:
                            self.ledger.settle(rid,None if e.unknown_usage else 0,None if e.unknown_usage else 0,e.code)
                            self.circuit.result(name,True,e.transient)
                            elapsed=time.perf_counter()-start
                            self.mark(name,e.code,elapsed)
                            attempts.append({"provider":name,"outcome":e.code,"latency_ms":round(elapsed*1000,2),"usage_unknown":e.unknown_usage})
                            if s:s.set_attribute("llm.outcome",e.code)
                            # Permanent request/provider failures are not silently retried.
                            if not e.transient:return {"status":"rejected","trace_id":trace_id,"attempts":attempts}
                            if i < self.retries: self.sleeper(0.05 * (2 ** i))
                            continue
                        if not isinstance(result,Completion) or min(result.input_tokens,result.output_tokens)<0:raise RuntimeError("Provider contract violated")
                        self.ledger.settle(rid,result.input_tokens+result.output_tokens,route.cost(result.input_tokens,result.output_tokens),"success")
                        self.circuit.result(name,False)
                        elapsed=time.perf_counter()-start;self.mark(name,"success",elapsed)
                        attempts.append({"provider":name,"outcome":"success","latency_ms":round(elapsed*1000,2)})
                        if s:s.set_attribute("llm.outcome","success")
                        return {"status":"ok","trace_id":trace_id,"provider":name,"model":provider.model,"text":result.text,"input_tokens":result.input_tokens,"output_tokens":result.output_tokens,"finish_reason":result.finish_reason,"attempts":attempts}
                except Exception:
                    # Preserve the reservation on unexpected failures; never log prompt or secrets.
                    self.circuit.result(name,True);raise
        return {"status":"unavailable","trace_id":trace_id,"attempts":attempts}
    def metrics(self):
        with self.lock:
            lines=["# TYPE llm_gateway_attempts_total counter"]
            lines += [f'llm_gateway_attempts_total{{provider="{p}",outcome="{o}"}} {n}' for (p,o),n in sorted(self.counts.items())]
            lines += ["# TYPE llm_gateway_provider_latency_seconds_total counter"]
            lines += [f'llm_gateway_provider_latency_seconds_total{{provider="{p}"}} {t:.6f}' for p,t in sorted(self.latency.items())]
            return "\n".join(lines)+"\n"
