"""Run real Redis atomic limiter, OpenTelemetry export, and Ollama failover."""
import json,os,tempfile,uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from llm_gateway.core import Gateway,Route,TeamPolicy,Circuit
from llm_gateway.providers import HTTPProvider,DemoProvider,ProviderError
from llm_gateway.governance import Ledger,RedisBucket
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
def main():
    namespace="gateway-ci-"+uuid.uuid4().hex
    a=RedisBucket(os.getenv("REDIS_URL","redis://localhost:6379"),capacity=5,refill=.01,namespace=namespace)
    b=RedisBucket(os.getenv("REDIS_URL","redis://localhost:6379"),capacity=5,refill=.01,namespace=namespace)
    with ThreadPoolExecutor(max_workers=12) as pool:
        accepted=sum(pool.map(lambda i:(a if i%2 else b).allow("team"),range(30)))
    assert accepted==5,accepted
    assert b.allow("separate")
    export=InMemorySpanExporter();tp=TracerProvider();tp.add_span_processor(SimpleSpanProcessor(export))
    with tempfile.TemporaryDirectory() as t:
        g=Gateway([Route(DemoProvider("injected-outage",[ProviderError("http_503",True)]*2)),Route(HTTPProvider("ollama",os.getenv("OLLAMA_MODEL","qwen3:0.6b"),timeout=120))],Ledger(Path(t)/"ledger.sqlite"),RedisBucket(os.getenv("REDIS_URL","redis://localhost:6379"),namespace=namespace+"-live"),{"team":TeamPolicy()},tracer=tp.get_tracer("gateway"),circuit=Circuit(threshold=2),retries=1)
        r=g.complete("team","Answer with the word READY.",64)
        assert r["status"]=="ok" and r["provider"]=="ollama" and r["input_tokens"]>0 and r["output_tokens"]>0,r
        spans=export.get_finished_spans();assert len(spans)==3
        result={"redis_concurrent_accepted":accepted,"redis_concurrent_total":30,"real_ollama":r,"usage":g.ledger.report("team"),"span_count":len(spans),"metrics":g.metrics()}
        print(json.dumps(result,indent=2));Path("integration-results.json").write_text(json.dumps(result,indent=2))
        tp.shutdown()
if __name__=="__main__":main()
