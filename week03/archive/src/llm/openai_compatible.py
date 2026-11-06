"""Explicit provider capabilities; standard-library HTTP; no SDK/key required offline."""
import json
import os
from urllib import request, parse, error
from .base import Provider
from .prompts import SYSTEM


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError("llm_redirect_blocked")


class OpenAICompatibleProvider(Provider):
    name = "openai_compatible"

    def __init__(self, policy, *, opener=None):
        self.base = os.getenv("LLM_BASE_URL", "").rstrip("/")
        self.key = os.getenv("LLM_API_KEY", "")
        self.model = os.getenv("LLM_MODEL", "")
        self.timeout = float(os.getenv("LLM_TIMEOUT_SECONDS", "20"))
        self.policy = policy
        host = parse.urlparse(self.base)
        if host.username or host.password or host.query or host.fragment:
            raise ValueError("invalid_llm_base_url")
        if host.scheme != "https" and not (host.scheme == "http" and host.hostname in ("127.0.0.1", "localhost", "::1")):
            raise ValueError("llm_requires_https_or_loopback")
        if not self.model or not 0 < self.timeout <= 120:
            raise ValueError("llm_model_or_timeout_missing")
        if (policy.get("structured_output") or policy.get("temperature_supported")) and not policy.get("capabilities_verified"):
            raise ValueError("llm_capabilities_not_verified")
        self.opener = opener or request.build_opener(request.ProxyHandler({}), NoRedirect())

    def complete(self, context, schema):
        body = {"model":self.model, "messages":[
            {"role":"system","content":SYSTEM+"\nSchema: "+json.dumps(schema)},
            {"role":"user","content":json.dumps(context, ensure_ascii=False)}]}
        if self.policy.get("structured_output"):
            body["response_format"] = {"type":"json_schema", "json_schema":{
                "name":"peco_semantic_review", "strict":True, "schema":schema}}
        if self.policy.get("temperature_supported"):
            body["temperature"] = 0
        headers = {"Content-Type":"application/json"}
        if self.key:
            headers["Authorization"] = "Bearer "+self.key
        req = request.Request(self.base+"/chat/completions", data=json.dumps(body).encode(), headers=headers)
        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                value = json.loads(response.read(1_000_001))
            choice = value["choices"][0]
            if choice.get("finish_reason") != "stop" or choice["message"].get("refusal"):
                raise RuntimeError("llm_incomplete_or_refused")
            return {"content":choice["message"]["content"], "model":value["model"], "usage":value.get("usage", {})}
        except error.HTTPError as exc:
            raise RuntimeError("llm_http_"+str(exc.code)) from None
        except (error.URLError, TimeoutError, OSError):
            raise RuntimeError("llm_timeout_or_connection_error") from None
