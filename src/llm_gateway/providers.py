"""Text-only provider adapters. Cloud requests require explicit operator opt-in."""
from dataclasses import dataclass
import json
import os
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    finish_reason: str | None = None

class ProviderError(Exception):
    def __init__(self, code: str, transient: bool, unknown_usage: bool = True):
        self.code, self.transient, self.unknown_usage = code, transient, unknown_usage
        super().__init__(code)

def usage(value):
    if type(value) is not int or value<0 or value>10_000_000:
        raise ProviderError("invalid_usage", True)
    return value

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def post(url, body, headers, timeout):
    # No redirects: never forward credentials to another origin.
    try:
        req=Request(url,data=json.dumps(body).encode(),headers={"Content-Type":"application/json",**headers})
        with build_opener(NoRedirect).open(req,timeout=timeout) as response:
            data=response.read(2_000_001)
        if len(data)>2_000_000: raise ProviderError("response_too_large",True)
        return json.loads(data)
    except HTTPError as e:
        transient=e.code==429 or e.code==408 or 500<=e.code<=599
        raise ProviderError("http_"+str(e.code),transient, e.code==408 or e.code>=500) from None
    except (URLError,TimeoutError,OSError):
        raise ProviderError("transport_error",True) from None
    except (ValueError,UnicodeError):
        raise ProviderError("invalid_response",True) from None

class HTTPProvider:
    def __init__(self, name, model, *, key=None, timeout=15, transport=post):
        self.name,self.model,self.key,self.timeout,self.transport=name,model,key,timeout,transport
        # Only an operator may select the local Ollama or Compose service endpoint.
        # No request parameter can influence this URL.
        self.ollama_url=os.getenv("OLLAMA_BASE_URL","http://127.0.0.1:11434").rstrip("/")+"/api/chat"
        if name=="ollama" and self.ollama_url not in {"http://127.0.0.1:11434/api/chat","http://ollama:11434/api/chat"}:
            raise ValueError("OLLAMA_BASE_URL must target loopback or the Compose Ollama service")
        if name not in {"openai","anthropic","ollama"}: raise ValueError("Unknown provider")
        if name!="ollama" and (not key or os.getenv("ALLOW_PAID_PROVIDERS")!="1"):
            raise ValueError("Paid providers require explicit operator opt-in and credentials")
    def complete(self,prompt,max_tokens,*,json_mode=False,messages=None):
        history = messages if messages is not None else [{"role":"user","content":prompt}]
        if self.name=="openai":
            body={"model":self.model,"messages":history,"max_completion_tokens":max_tokens}
            if json_mode:body["response_format"]={"type":"json_object"}
            r=self.transport("https://api.openai.com/v1/chat/completions",body,{"Authorization":"Bearer "+self.key},self.timeout)
            try: c=Completion(r["choices"][0]["message"]["content"],usage(r["usage"]["prompt_tokens"]),usage(r["usage"]["completion_tokens"]),r["choices"][0].get("finish_reason"))
            except (KeyError,IndexError,TypeError):raise ProviderError("invalid_response",True) from None
        elif self.name=="anthropic":
            body={"model":self.model,"messages":history,"max_tokens":max_tokens}
            if history[0]["role"]=="system":
                body["system"]=history[0]["content"]; body["messages"]=history[1:]
            r=self.transport("https://api.anthropic.com/v1/messages",body,{"x-api-key":self.key,"anthropic-version":"2023-06-01"},self.timeout)
            try:
                # Cache accounting is explicit if returned by the API.
                u=r["usage"]; inputs=usage(u["input_tokens"])+usage(u.get("cache_read_input_tokens",0))+usage(u.get("cache_creation_input_tokens",0))
                c=Completion("".join(x["text"] for x in r["content"] if x["type"]=="text"),inputs,usage(u["output_tokens"]),{"end_turn":"stop","stop_sequence":"stop","max_tokens":"length"}.get(r.get("stop_reason")))
            except (KeyError,TypeError):raise ProviderError("invalid_response",True) from None
        else:
            body={"model":self.model,"messages":history,"stream":False,"think":False,"options":{"num_predict":max_tokens}}
            if json_mode:body["format"]="json"
            r=self.transport(self.ollama_url,body,{},self.timeout)
            try: c=Completion(r["message"]["content"],usage(r["prompt_eval_count"]),usage(r["eval_count"]),{"stop":"stop","length":"length"}.get(r.get("done_reason")))
            except (KeyError,TypeError):raise ProviderError("invalid_response",True) from None
        if not isinstance(c.text,str) or not c.text.strip(): raise ProviderError("empty_response",True)
        return c

class DemoProvider:
    """Deterministic scenario adapter, never claims to be an LLM."""
    model="synthetic"
    def __init__(self,name,outcomes=None):
        self.name=name;self.outcomes=list(outcomes or [])
    def complete(self,prompt,max_tokens,*,json_mode=False):
        if self.outcomes:
            outcome=self.outcomes.pop(0)
            if isinstance(outcome,ProviderError): raise outcome
        text="Synthetic completion: "+prompt[:100]
        return Completion(text,max(1,len(prompt.split())),min(max_tokens,max(1,len(text.split()))))
