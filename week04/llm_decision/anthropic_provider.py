"""Anthropic Messages transport. No tools, retries, redirects or alternate models.

Protocol reference: https://platform.claude.com/docs/en/build-with-claude/structured-outputs
Only the wire schema is simplified; callers validate against the original Pydantic model.
"""
from copy import deepcopy
import json
from urllib import error, request
from riskcollector.llm import NoRedirect
from riskcollector.store import canonical

API_URL = 'https://api.anthropic.com/v1/messages'
API_VERSION = '2026-10-21'
MAX_RESPONSE_BYTES = 2_000_000
LOCAL_CONSTRAINTS = {'minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum',
                     'multipleOf', 'minLength', 'maxLength', 'maxItems', 'uniqueItems'}
FORMATS = {'date-time', 'time', 'date', 'duration', 'email', 'hostname', 'uri', 'ipv4', 'ipv6', 'uuid'}


def wire_schema(schema):
    """Move unsupported bounds to descriptions, retaining enums and source ID constraints."""
    result = deepcopy(schema)
    def visit(node):
        if isinstance(node, dict):
            removed = {key: node.pop(key) for key in LOCAL_CONSTRAINTS if key in node}
            if node.get('minItems', 0) not in (0, 1):
                removed['minItems'] = node.pop('minItems')
            if 'format' in node and node['format'] not in FORMATS:
                removed['format'] = node.pop('format')
            if removed:
                node['description'] = (node.get('description', '')+' Locally enforced constraints: '+canonical(removed)).strip()
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)
    visit(result)
    return result


def call_anthropic(payload, api_key, *, timeout):
    if not api_key or timeout <= 0:
        raise ValueError('Anthropic credentials and positive time budget required')
    req = request.Request(API_URL, data=canonical(payload).encode('utf-8'), method='POST', headers={
        'x-api-key': api_key, 'anthropic-version': API_VERSION, 'Content-Type': 'application/json'})
    try:
        response = request.build_opener(NoRedirect()).open(req, timeout=timeout)
    except error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read(MAX_RESPONSE_BYTES+1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError('Anthropic response too large')
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeError):
            body = {'type': 'invalid_json_response'}
        return response.code, body


def response_text(status, response):
    if (not 200 <= status < 300 or not isinstance(response, dict) or response.get('type') != 'message' or
            response.get('role') != 'assistant' or response.get('stop_reason') != 'end_turn' or
            not isinstance(response.get('model'), str) or not response['model']):
        raise RuntimeError('Anthropic response unavailable, refused or incomplete')
    blocks = response.get('content')
    if not isinstance(blocks, list) or not blocks:
        raise ValueError('Anthropic text content missing')
    if any(not isinstance(b, dict) or b.get('type') not in {'text', 'thinking', 'redacted_thinking'} for b in blocks):
        raise RuntimeError('Unexpected Anthropic tool or content block')
    texts = [b.get('text') for b in blocks if b.get('type') == 'text']
    if not texts or any(not isinstance(t, str) for t in texts):
        raise ValueError('Anthropic text content missing')
    return ''.join(texts)
