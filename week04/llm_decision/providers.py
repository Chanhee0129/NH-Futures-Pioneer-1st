"""Responses, Codex and Anthropic transports; no NH secrets/account state in prompts."""
import json
import os
from riskcollector.llm import settings, call_openai
from riskcollector.store import canonical, redact
from .decision_schema import strict_json_schema


class ConfiguredProvider:
    def __init__(self, logger, config=None, *, timeout=35):
        self.config = dict(settings() if config is None else config)
        if config is None:
            for name in ('ANTHROPIC_API_KEY', 'ANTHROPIC_MODEL'):
                if name in os.environ:
                    self.config[name] = os.environ[name]
        self.name = os.getenv('WEEK04_LLM_PROVIDER', self.config.get('WEEK04_LLM_PROVIDER',
                              self.config.get('RISK_LLM_PROVIDER', 'openai')))
        if self.name not in {'openai', 'codex_cli', 'anthropic'}:
            raise ValueError('Use openai, codex_cli or anthropic; mock must be selected explicitly')
        if self.name == 'codex_cli':
            from riskcollector.codex_provider import model_settings
            self.model_version = model_settings(self.config)['model']
        elif self.name == 'anthropic':
            self.model_version = self.config.get('ANTHROPIC_MODEL')
        else:
            self.model_version = self.config.get('OPENAI_MODEL')
        if not self.model_version:
            raise ValueError('Explicit configured model version required')
        self.model_version = self.name + ':' + self.model_version
        self.log, self.timeout = logger, timeout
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
            if self.name == 'codex_cli':
                from riskcollector.codex_provider import prepare_request, call_codex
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
            elif self.name == 'anthropic':
                from .anthropic_provider import call_anthropic, wire_schema, response_text
                if not self.config.get('ANTHROPIC_API_KEY'):
                    raise RuntimeError('ANTHROPIC_API_KEY missing')
                req = {'model': self.config['ANTHROPIC_MODEL'], 'max_tokens': 6000,
                    'system': system, 'messages': [{'role': 'user', 'content': canonical(safe)}],
                    'output_config': {'format': {'type': 'json_schema', 'schema': wire_schema(schema)}}}
                status, response = call_anthropic(req, self.config['ANTHROPIC_API_KEY'], timeout=deadline)
                if isinstance(response, dict):
                    self.log.write('provider_status', {'request_id': request_id, 'http_status': status,
                        'stop_reason': response.get('stop_reason'), 'model_returned': response.get('model'),
                        'usage': response.get('usage')})
                text = response_text(status, response)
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
            if self.name == 'anthropic':
                # The API schema omits unsupported length/numeric bounds. Enforce
                # the original contract before exposing the response to the bridge.
                result = output_model.model_validate(result).model_dump(mode='json')
            self.log.write('model_response', {'request_id': request_id, 'result': result,
                'usage': response.get('usage'), 'model_returned': response.get('model'),
                'model_identity_basis': response.get('model_identity_basis', 'server_response')})
            return result
        except Exception as exc:
            # Never log exception text/HTTP headers or credential-bearing request objects.
            self.log.write('model_error', {'request_id': request_id, 'error_type': type(exc).__name__})
            raise
