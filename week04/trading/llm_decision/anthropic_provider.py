"""Claude Messages 전송. 호출자가 원본 Pydantic 모델로 결과를 다시 검증한다.

2026-11-09 확인한 공식 규격:
https://platform.claude.com/docs/en/api/migration-2026-10-21
https://platform.claude.com/docs/en/models/sonnet-5-5/migration-guide
https://platform.claude.com/docs/en/build-with-claude/structured-outputs
https://platform.claude.com/docs/en/models/sonnet-5-5/overview
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
import math
from queue import Empty, Queue
import re
from threading import Event, Thread
import time
from urllib import error, request


API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2026-10-21"
DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_MAX_OUTPUT_TOKENS = 4096
MAX_OUTPUT_TOKENS = 16384
MAX_TIMEOUT_SECONDS = 120
MAX_RESPONSE_BYTES = 2_000_000
MAX_REQUEST_BYTES = 1_000_000
_FORMATS = {"date-time", "time", "date", "duration", "email", "hostname", "uri", "ipv4", "ipv6", "uuid"}
_CONSTRAINTS = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
                "minLength", "maxLength", "maxItems", "uniqueItems", "minProperties", "maxProperties", "pattern"}


class AnthropicProviderError(RuntimeError):
    """고정 오류 코드만 공개한다. HTTP 본문·헤더·인증값은 보관하지 않는다."""

    def __init__(self, code: str):
        self.code = code
        super().__init__("anthropic:" + code)


@dataclass(frozen=True)
class AnthropicResult:
    output: dict
    model: str
    usage: dict
    latency_seconds: float
    estimated_cost_usd: float | None


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def prepare_schema(schema: dict) -> dict:
    """원본을 보존하고 미지원 제약을 설명으로 이동한다. 로컬 검증은 필수다."""
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise AnthropicProviderError("invalid_schema")
    result = deepcopy(schema)

    def visit(node):
        if not isinstance(node, dict):
            raise AnthropicProviderError("invalid_schema")
        removed = {}
        for key in _CONSTRAINTS:
            if key in node:
                removed[key] = node.pop(key)
        if "minItems" in node and node["minItems"] not in (0, 1):
            removed["minItems"] = node.pop("minItems")
        if "format" in node and node["format"] not in _FORMATS:
            removed["format"] = node.pop("format")
        if removed:
            node["description"] = (str(node.get("description", "")) + " Constraints validated by the caller: " + _json(removed)).strip()
        if node.get("type") == "object" or "properties" in node:
            if node.get("additionalProperties", False) is not False:
                raise AnthropicProviderError("unsupported_schema")
            node["additionalProperties"] = False
        if "$ref" in node and (not isinstance(node["$ref"], str) or not node["$ref"].startswith("#/$defs/")):
            raise AnthropicProviderError("unsupported_schema")
        if any(k in node for k in ("prefixItems", "oneOf", "not", "if", "then", "else", "contains")):
            raise AnthropicProviderError("unsupported_schema")
        for key in ("properties", "$defs", "definitions"):
            for child in node.get(key, {}).values():
                visit(child)
        if "items" in node:
            visit(node["items"])
        for key in ("anyOf", "allOf"):
            for child in node.get(key, []):
                visit(child)

    visit(result)
    return result


def _usage(raw):
    if not isinstance(raw, dict):
        raise AnthropicProviderError("invalid_usage")
    clean = {}
    for key in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"):
        value = raw.get(key, 0 if key.startswith("cache_") else None)
        if type(value) is not int or value < 0:
            raise AnthropicProviderError("invalid_usage")
        clean[key] = value
    detail = raw.get("cache_creation")
    if detail is not None:
        if not isinstance(detail, dict):
            raise AnthropicProviderError("invalid_usage")
        clean["cache_creation"] = {}
        for key in ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens"):
            value = detail.get(key, 0)
            if type(value) is not int or value < 0:
                raise AnthropicProviderError("invalid_usage")
            clean["cache_creation"][key] = value
        if sum(clean["cache_creation"].values()) != clean["cache_creation_input_tokens"]:
            raise AnthropicProviderError("invalid_usage")
    return clean


def _estimate_cost(model, usage):
    # 표준 직접 API 요금의 추정치다. 알 수 없는 모델/캐시 쓰기 TTL은 0으로 간주하지 않는다.
    if not re.fullmatch(r"claude-sonnet-5-5(?:-\d{8})?", model):
        return None
    detail = usage.get("cache_creation", {})
    if usage["cache_creation_input_tokens"] and not detail:
        return None
    return round((usage["input_tokens"] * 2 + usage["output_tokens"] * 10
                  + usage["cache_read_input_tokens"] * 0.10
                  + detail.get("ephemeral_5m_input_tokens", 0) * 2.50
                  + detail.get("ephemeral_1h_input_tokens", 0) * 4) / 1_000_000, 10)


def _reject_constant(value):
    raise ValueError("invalid_json_constant")


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate_json_key")
        value[key] = item
    return value


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non_finite_json_number")
    return number


def _parse(raw):
    return json.loads(raw, parse_constant=_reject_constant, parse_float=_finite_float,
                      object_pairs_hook=_unique_object)


def _decode(raw, model, started):
    try:
        body = _parse(raw)
        if not isinstance(body, dict) or body.get("type") != "message" or body.get("role") != "assistant":
            raise AnthropicProviderError("invalid_response")
        if body.get("stop_reason") != "end_turn":
            raise AnthropicProviderError("incomplete_response")
        actual_model = body.get("model")
        if not isinstance(actual_model, str) or not re.fullmatch(re.escape(model) + r"(?:-\d{8})?", actual_model):
            raise AnthropicProviderError("model_mismatch")
        content = body.get("content")
        if not isinstance(content, list) or not content:
            raise AnthropicProviderError("invalid_content")
        # between_tools + 도구 미사용 계약에서는 텍스트만 허용한다.
        if any(not isinstance(block, dict) or block.get("type") != "text" or
               not isinstance(block.get("text"), str) for block in content):
            raise AnthropicProviderError("unexpected_content")
        output = _parse("".join(block["text"] for block in content))
        if not isinstance(output, dict):
            raise AnthropicProviderError("invalid_output")
        usage = _usage(body.get("usage"))
        return AnthropicResult(output, actual_model, usage, time.monotonic() - started, _estimate_cost(actual_model, usage))
    except AnthropicProviderError:
        raise
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise AnthropicProviderError("invalid_json") from None


def _http_error(status):
    if 300 <= status < 400:
        return "redirect_blocked"
    if status in (401, 403):
        return "authentication_failed"
    if status == 429:
        return "rate_limited"
    return "server_error" if status >= 500 else "http_error"


def complete_messages(*, api_key: str, system: str, payload: dict, schema: dict,
                      model: str = DEFAULT_MODEL, timeout: float,
                      max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
                      effort: str = "low") -> AnthropicResult:
    """한 번만 전송한다. 전체 호출 대기를 제한하며 늦은 응답은 폐기한다.

    서버에 도달한 요청은 timeout 이후에도 과금될 수 있다. urllib의 소켓 timeout은
    전체 시간 제한이 아니므로 daemon worker와 별도 deadline을 사용한다. 실패한
    요청을 재전송하지 않는다. 호출자는 반환 output에 원본 모델 검증을 적용한다.
    """
    if not isinstance(api_key, str) or not re.fullmatch(r"[!-~]{1,4096}", api_key):
        raise AnthropicProviderError("invalid_credentials")
    if not isinstance(model, str) or not re.fullmatch(r"claude-[a-z0-9][a-z0-9.-]{0,100}", model):
        raise AnthropicProviderError("invalid_model")
    if not re.fullmatch(r"claude-sonnet-5-5(?:-\d{8})?", model):
        # between_tools 호환성을 확인한 모델군만 사용한다.
        raise AnthropicProviderError("unsupported_model")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= MAX_TIMEOUT_SECONDS:
        raise AnthropicProviderError("invalid_timeout")
    if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= MAX_OUTPUT_TOKENS:
        raise AnthropicProviderError("invalid_token_limit")
    if effort not in ("low", "medium", "high"):
        raise AnthropicProviderError("invalid_effort")
    if not isinstance(system, str) or not system.strip() or not isinstance(payload, dict):
        raise AnthropicProviderError("invalid_input")
    started = time.monotonic()
    deadline = started + timeout
    try:
        body = {"model": model, "system": system, "messages": [{"role": "user", "content": _json(payload)}],
                "max_tokens": max_output_tokens, "stream": False, "thinking": {"type": "between_tools"},
                "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": prepare_schema(schema)}}}
        data = _json(body).encode("utf-8")
    except AnthropicProviderError:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError, AttributeError):
        raise AnthropicProviderError("invalid_input") from None
    if len(data) > MAX_REQUEST_BYTES:
        raise AnthropicProviderError("request_too_large")
    if api_key.encode("utf-8") in data:
        raise AnthropicProviderError("credential_in_input")
    result_queue = Queue(maxsize=1)
    cancelled = Event()

    def worker():
        try:
            remaining = deadline - time.monotonic()
            if cancelled.is_set() or remaining <= 0:
                raise AnthropicProviderError("timeout")
            req = request.Request(API_URL, data=data, method="POST", headers={
                "x-api-key": api_key, "anthropic-version": API_VERSION,
                "content-type": "application/json", "accept": "application/json"})
            # 리다이렉트는 전부 막아 인증값이 다른 주소로 전송되지 않게 한다.
            with request.build_opener(_NoRedirect()).open(req, timeout=remaining) as response:
                status = response.getcode()
                if status != 200:
                    raise AnthropicProviderError(_http_error(status))
                if response.geturl() != API_URL:
                    raise AnthropicProviderError("redirect_blocked")
                chunks, size = [], 0
                while True:
                    if cancelled.is_set() or time.monotonic() >= deadline:
                        raise AnthropicProviderError("timeout")
                    chunk = response.read1(min(65536, MAX_RESPONSE_BYTES + 1 - size))
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_RESPONSE_BYTES:
                        raise AnthropicProviderError("response_too_large")
                    chunks.append(chunk)
                value = _decode(b"".join(chunks), model, started)
                if cancelled.is_set() or time.monotonic() >= deadline:
                    raise AnthropicProviderError("timeout")
                result_queue.put((value, None))
        except error.HTTPError as exc:
            code = _http_error(exc.code)
            try:
                exc.close()
            except Exception:
                pass
            result_queue.put((None, code))
        except (TimeoutError,):
            result_queue.put((None, "timeout"))
        except AnthropicProviderError as exc:
            result_queue.put((None, exc.code))
        except Exception:
            # 인증값을 포함할 수 있는 원래 예외나 응답 원문을 전달하지 않는다.
            result_queue.put((None, "transport_error"))

    Thread(target=worker, name="claude-messages", daemon=True).start()
    try:
        value, failure = result_queue.get(timeout=max(0, deadline - time.monotonic()))
    except Empty:
        cancelled.set()
        raise AnthropicProviderError("timeout") from None
    if failure:
        raise AnthropicProviderError(failure) from None
    if time.monotonic() >= deadline:
        cancelled.set()
        raise AnthropicProviderError("timeout")
    return value
