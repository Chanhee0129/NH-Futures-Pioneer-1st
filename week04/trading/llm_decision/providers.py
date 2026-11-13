"""공통 판단 형식을 Claude·Responses·Codex 전송기에 연결한다."""
import json
import threading
from week04.trading.riskcollector.llm import call_openai
from .environment import llm_settings, provider_name
from week04.trading.riskcollector.store import canonical, redact
from .decision_schema import strict_json_schema


class ConfiguredProvider:
    def __init__(self, logger, config=None, *, timeout=35):
        self.config = dict(llm_settings() if config is None else config)
        self.name = provider_name(self.config)
        if self.name not in {'anthropic', 'openai', 'codex_cli'}:
            raise ValueError('지원하는 모델 제공자는 anthropic, openai, codex_cli입니다.')
        if self.name == 'codex_cli':
            from week04.trading.riskcollector.codex_provider import model_settings
            self.model_version = model_settings(self.config)['model']
        elif self.name == 'anthropic':
            from .anthropic_provider import DEFAULT_MODEL
            self.model_version = self.config.get('ANTHROPIC_MODEL') or DEFAULT_MODEL
            self.effort = self.config.get('ANTHROPIC_EFFORT') or 'low'
            try:
                self.max_output_tokens = int(self.config.get('ANTHROPIC_MAX_OUTPUT_TOKENS') or '4096')
            except (TypeError, ValueError):
                raise ValueError('ANTHROPIC_MAX_OUTPUT_TOKENS는 정수여야 합니다.') from None
            if not 1 <= self.max_output_tokens <= 16384 or self.effort not in {'low', 'medium', 'high'}:
                raise ValueError('Claude 출력 한도 또는 추론 수준 설정을 확인하세요.')
            if not self.config.get('ANTHROPIC_API_KEY', '').strip():
                raise ValueError('ANTHROPIC_API_KEY가 비어 있습니다. week04/.env에 입력하세요.')
        else:
            self.model_version = self.config.get('OPENAI_MODEL')
        if not self.model_version:
            raise ValueError('Explicit configured model version required')
        self.model_version = self.name + ':' + self.model_version
        self.log, self.timeout = logger, timeout
        self._usage_lock = threading.Lock()
        self._usage = {'reported_calls': 0, 'input_tokens': 0, 'output_tokens': 0,
                       'estimated_cost_usd': 0.0, 'unpriced_calls': 0}
        self.log.store.secrets = tuple(dict.fromkeys((*self.log.store.secrets,
            *(v for k, v in self.config.items() if any(s in k.upper() for s in ('KEY', 'SECRET', 'TOKEN'))))))

    def complete(self, stage, system, payload, output_model, *, timeout=None):
        deadline = min(self.timeout, timeout if timeout is not None else self.timeout)
        if deadline <= 0:
            raise TimeoutError('Candidate deadline elapsed')
        safe = redact(payload, self.log.store.secrets)
        # No silently omitted mandatory documents: record a technical failure instead.
        if len(canonical(safe)) > 180_000:
            raise ValueError('Evidence exceeds prompt budget; curate verified excerpts first')
        messages = [{'role': 'system', 'content': system}, {'role': 'user', 'content': canonical(safe)}]
        schema = strict_json_schema(output_model)
        request_id = self.log.write('model_request', {'stage': stage, 'provider': self.name,
            'model_version': self.model_version, 'input': safe, 'schema_hash': __import__('hashlib').sha256(
                canonical(schema).encode()).hexdigest()})
        try:
            if self.name == 'anthropic':
                from .anthropic_provider import complete_messages
                result = complete_messages(api_key=self.config['ANTHROPIC_API_KEY'], system=system,
                    payload=safe, schema=schema, model=self.config.get('ANTHROPIC_MODEL') or self.model_version.split(':', 1)[1],
                    timeout=deadline, max_output_tokens=self.max_output_tokens, effort=self.effort)
                self._record_usage(result.usage, result.estimated_cost_usd)
                self.log.write('model_response', {'request_id': request_id, 'result': result.output,
                    'usage': result.usage, 'model_returned': result.model,
                    'model_identity_basis': 'server_response', 'latency_seconds': result.latency_seconds,
                    'estimated_cost_usd': result.estimated_cost_usd})
                # 서버의 구조화 출력과 별도로 기존 Pydantic 계약을 검사한다.
                return output_model.model_validate(result.output).model_dump(mode='json')
            elif self.name == 'codex_cli':
                from week04.trading.riskcollector.codex_provider import prepare_request, call_codex
                req = prepare_request(messages, schema, self.config, self.log.store.root, timeout=deadline)
                response = call_codex(req)
                self.log.write('provider_status', {'request_id': request_id,
                    'status': response.get('status'), 'exit_code': response.get('exit_code'),
                    'unexpected_item_types': response.get('unexpected_item_types'),
                    'invalid_jsonl_lines': response.get('invalid_jsonl_lines'),
                    'final_file_matches_event': response.get('final_file_matches_event'),
                    'errors': [e.get('message') for e in response.get('events', []) if e.get('type') == 'error']})
                if response.get('status') != 'completed':
                    raise RuntimeError('Codex response ' + str(response.get('status')))
                text = response['final_text']
            else:
                if not self.config.get('OPENAI_API_KEY'):
                    raise RuntimeError('OPENAI_API_KEY missing')
                req = {'model': self.config['OPENAI_MODEL'], 'store': False, 'input': messages,
                    'max_output_tokens': 6000, 'text': {'format': {'type': 'json_schema',
                        'name': stage, 'strict': True, 'schema': schema}}}
                status, response = call_openai(req, self.config['OPENAI_API_KEY'], timeout=deadline)
                if not 200 <= status < 300 or response.get('status') != 'completed':
                    raise RuntimeError('OpenAI response unavailable or incomplete')
                contents = [part for item in response.get('output', []) for part in item.get('content', [])]
                if any(part.get('type') == 'refusal' for part in contents):
                    raise RuntimeError('Model refused')
                text = ''.join(part.get('text', '') for part in contents if part.get('type') == 'output_text')
            result = json.loads(text)
            self.log.write('model_response', {'request_id': request_id, 'result': result,
                'usage': response.get('usage'), 'model_returned': response.get('model'),
                'model_identity_basis': response.get('model_identity_basis', 'server_response')})
            return result
        except Exception as exc:
            # Never log exception text/HTTP headers or credential-bearing request objects.
            from .anthropic_provider import AnthropicProviderError
            self.log.write('model_error', {'request_id': request_id, 'error_type': type(exc).__name__,
                                          'error_code': exc.code if isinstance(exc, AnthropicProviderError) else None})
            raise

    def _record_usage(self, usage, cost):
        with self._usage_lock:
            self._usage['reported_calls'] += 1
            for key in ('input_tokens', 'output_tokens'):
                self._usage[key] += usage.get(key, 0)
            if cost is None:
                self._usage['unpriced_calls'] += 1
            else:
                self._usage['estimated_cost_usd'] += cost

    def usage_summary(self):
        with self._usage_lock:
            return {**self._usage, 'estimated_cost_usd': round(self._usage['estimated_cost_usd'], 8),
                    'scope': 'reported_anthropic_responses', 'currency': 'USD',
                    'notice': '응답에서 확인한 사용량 기준 추정치이며 미수신 응답 비용·세금은 포함하지 않습니다.'}
