"""Ollama on literal loopback only. No downloads, cloud fallback, tools or retries."""
import json
import re
import time
from urllib.error import URLError, HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler


def validate_local_policy(policy):
    url = urlsplit(policy.get('base_url', ''))
    if (url.scheme != 'http' or url.hostname != '127.0.0.1' or not url.port
            or url.username or url.password or url.path or url.query or url.fragment):
        raise ValueError('llm_literal_loopback_required')
    if not re.fullmatch(r'[a-f0-9]{64}', policy.get('model_digest', '')):
        raise ValueError('llm_pinned_model_digest_required')
    if policy.get('model') != 'qwen3:8b-q4_K_M':
        raise ValueError('llm_local_model_not_validated')
    if policy.get('quantization') != 'Q4_K_M' or policy.get('think') is not False:
        raise ValueError('llm_local_configuration_not_validated')
    for key, low, high in [('num_ctx', 4096, 8192), ('num_predict', 128, 1024),
                           ('daily_max_calls', 1, 100), ('seed', 0, 2147483647)]:
        if type(policy.get(key)) is not int or not low <= policy[key] <= high:
            raise ValueError('llm_invalid_' + key)
    if policy.get('temperature') != 0:
        raise ValueError('llm_zero_temperature_required')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('llm_http_redirect_forbidden')


class LocalClient:
    provider = 'ollama_local'
    inference_kind = 'REAL_LLM'

    def __init__(self, *, transport=None):
        self.transport = transport or self._http
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def _http(self, url, body, timeout):
        request = Request(url, data=json.dumps(body).encode() if body is not None else None,
                          headers={'Content-Type': 'application/json'})
        try:
            with self.opener.open(request, timeout=timeout) as response:
                raw = response.read(262145)
                if len(raw) > 262144:
                    raise ValueError('llm_http_response_too_large')
                return json.loads(raw)
        except (URLError, HTTPError, TimeoutError, OSError):
            raise ValueError('llm_local_transport_failed_no_retry') from None

    def infer(self, payload, policy):
        validate_local_policy(policy)
        deadline = time.monotonic() + policy['timeout_seconds']

        def request(path, body=None):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError('llm_timeout_no_retry')
            result = self.transport(policy['base_url'] + path, body, remaining)
            if not isinstance(result, dict) or result.get('error'):
                raise ValueError('llm_local_invalid_envelope')
            return result

        def identity():
            matches = [m for m in request('/api/tags').get('models', [])
                       if m.get('name') == policy['model']]
            if len(matches) != 1 or matches[0].get('digest') != policy['model_digest']:
                raise ValueError('llm_model_digest_mismatch')
            if matches[0].get('details', {}).get('quantization_level') != policy['quantization']:
                raise ValueError('llm_quantization_mismatch')
            return matches[0]

        identity()
        version = request('/api/version').get('version')
        if not isinstance(version, str) or len(version) > 80:
            raise ValueError('llm_runtime_version_missing')
        show = request('/api/show', {'model': policy['model']})
        if show.get('remote_host') or show.get('remote_model'):
            raise ValueError('llm_cloud_model_forbidden')
        # UTF-8 byte count conservatively bounds byte-token input; reserve chat-template
        # overhead and the entire output budget. Never silently truncate descriptions.
        user = 'INPUT:\n' + json.dumps(payload, ensure_ascii=False)
        prompt = policy['_prompt_file']
        schema_text = json.dumps(policy['_schema'], ensure_ascii=False)
        if len((prompt + user + schema_text).encode()) + 512 + policy['num_predict'] > policy['num_ctx']:
            raise ValueError('llm_input_exceeds_context_budget')
        result = request('/api/chat', {
            'model': policy['model'], 'stream': False, 'think': policy['think'],
            'format': policy['_schema'], 'keep_alive': '2m',
            'messages': [{'role': 'system', 'content': prompt},
                         {'role': 'user', 'content': user}],
            'options': {k: policy[k] for k in ('temperature', 'seed', 'num_ctx', 'num_predict')},
        })
        if (result.get('done') is not True or result.get('done_reason') != 'stop'
                or result.get('model') != policy['model']):
            raise ValueError('llm_incomplete_or_wrong_model_response')
        message = result.get('message') or {}
        if message.get('tool_calls') or message.get('thinking'):
            raise ValueError('llm_unexpected_tools_or_thinking')
        text = message.get('content')
        if message.get('role') != 'assistant' or not isinstance(text, str) or len(text) > 12000:
            raise ValueError('llm_local_invalid_content')
        for key in ('prompt_eval_count', 'eval_count'):
            if type(result.get(key)) is not int or result[key] < 0:
                raise ValueError('llm_usage_missing')
        identity()  # A changed local tag invalidates the response.
        return {'text': text, 'tool_calls': 0, 'runtime_version': version,
                'model_digest': policy['model_digest'], 'quantization': policy['quantization'],
                'inference_options': {k: policy[k] for k in
                                      ('temperature', 'seed', 'num_ctx', 'num_predict', 'think')},
                'usage': {'input_tokens': result['prompt_eval_count'],
                          'output_tokens': result['eval_count'], 'cached_input_tokens': 0},
                'timings_ns': {k: result.get(k) for k in
                              ('total_duration', 'load_duration', 'prompt_eval_duration', 'eval_duration')},
                'cost_usd': 0, 'cost_status': 'LOCAL_NO_API_FEE_EXCLUDES_ELECTRICITY_HARDWARE'}


def make_client(policy):
    if policy['provider'] == 'ollama_local':
        return LocalClient()
    if policy['provider'] == 'codex_exec':
        from .codex_client import CodexClient
        return CodexClient()
    raise ValueError('llm_unknown_provider')
