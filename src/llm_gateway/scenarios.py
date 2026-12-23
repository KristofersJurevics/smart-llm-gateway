"""Synthetic fault scenarios shared by the browser and API."""
import tempfile
from pathlib import Path
from .core import Gateway,Route,TeamPolicy,Circuit
from .governance import Ledger,MemoryBucket,LimitError
from .providers import DemoProvider,ProviderError

def scenario(name,prompt):
    # A fresh sandbox per public scenario; no external provider calls.
    with tempfile.TemporaryDirectory() as tmp:
        primary=DemoProvider("demo-primary")
        backup=DemoProvider("demo-backup")
        policies={"engineering":TeamPolicy(10000),"analytics":TeamPolicy(10000)}
        limiter=MemoryBucket(capacity=10,refill=.00001)
        if name in ("provider_outage","circuit"):
            primary.outcomes=[ProviderError("http_503",True)]*8
        if name=="rate_limit":limiter=MemoryBucket(1,.00001)
        if name=="budget":policies["engineering"]=TeamPolicy(10)
        if name=="team_isolation":policies["engineering"]=TeamPolicy(10)
        g=Gateway([Route(primary),Route(backup)],Ledger(Path(tmp)/"ledger.sqlite"),limiter,policies,circuit=Circuit(threshold=2),retries=1,sleeper=lambda _:None)
        requests=[]
        teams=["engineering"]* (2 if name in ("rate_limit","circuit") else 1)
        if name=="team_isolation":teams.append("analytics")
        for team in teams:
            try:r=g.complete(team,prompt,64)
            except LimitError as e:r={"status":"limited","reason":str(e),"attempts":[]}
            requests.append({"team":team,**r})
        return {"mode":"synthetic fault injection; no LLM called","requests":requests,"teams":{t:g.ledger.report(t) for t in policies},"metrics":g.metrics()}

