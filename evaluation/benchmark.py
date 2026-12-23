"""Repeatable synthetic gateway overhead benchmark; not provider throughput."""
import argparse
import json
import math
import platform
import statistics
import tempfile
import time
from pathlib import Path

from llm_gateway.core import Circuit, Gateway, Route, TeamPolicy
from llm_gateway.governance import Ledger, MemoryBucket
from llm_gateway.providers import Completion, ProviderError


class Adapter:
    model = "synthetic"
    def __init__(self, name, fail=False):
        self.name, self.fail = name, fail
    def complete(self, prompt, max_tokens):
        if self.fail:
            raise ProviderError("http_503", True, False)
        return Completion("synthetic", 4, 1, "stop")


def run(case, count, directory):
    fallback = case == "one_failure_then_backup"
    primary = Adapter("primary", fallback)
    g = Gateway([Route(primary), Route(Adapter("backup"))],
                Ledger(directory / (case+".sqlite")),
                MemoryBucket(count+1,1),
                {"team":TeamPolicy(100_000_000)},
                circuit=Circuit(threshold=count+1),retries=0)
    durations=[]
    for _ in range(count):
        t=time.perf_counter_ns()
        result=g.complete("team","Test gateway overhead.",16)
        durations.append((time.perf_counter_ns()-t)/1_000_000)
        assert result["status"]=="ok"
        assert result["provider"]==("backup" if fallback else "primary")
        assert len(result["attempts"])==(2 if fallback else 1)
    return {"requests":count,"p50_ms":round(statistics.median(durations),3),
            "p95_ms":round(sorted(durations)[math.ceil(.95*count)-1],3),
            "provider_attempts":g.ledger.report("team")["attempts"]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests",type=int,default=200)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    if not 1<=args.requests<=10000:
        parser.error("requests must be between 1 and 10000")
    with tempfile.TemporaryDirectory() as tmp:
        result={"mode":"synthetic, sequential, real SQLite accounting; no LLM/network/Redis/retry sleep",
                "python":platform.python_version(),"platform":platform.system()+" "+platform.machine(),
                **{case:run(case,args.requests,Path(tmp)) for case in ("healthy","one_failure_then_backup")}}
    rendered=json.dumps(result,indent=2)
    print(rendered)
    if args.output:args.output.write_text(rendered+"\n")
if __name__=="__main__":main()
