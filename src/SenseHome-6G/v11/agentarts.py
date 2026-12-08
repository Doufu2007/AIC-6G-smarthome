"""Call a deployed Huawei Cloud AgentArts workflow or multi-agent app.

Supports standard JSON responses, Markdown code-fenced JSON strings, Server-Sent
Events (``text/event-stream``) frames, dot-separated object/array result paths
(e.g. ``outputs.proposal`` or ``choices.0.message.content``), and automatic
fallback probing when the default ``proposal`` path is wrapped by the platform.
"""
from __future__ import annotations

import copy
import json
import re
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request
from uuid import uuid4

from deadline import request_bytes


_CODE_FENCE = re.compile(r'```(?:json)?\s*([\s\S]*?)\s*```', re.IGNORECASE)
_FALLBACK_PATHS: tuple[tuple[str, ...], ...] = (
    ('outputs', 'proposal'),
    ('data', 'outputs', 'proposal'),
    ('data', 'proposal'),
    ('result', 'proposal'),
    ('outputs',),
    ('data',),
    (),
)
_PAYLOAD_MARKERS = frozenset(('result_kind', 'status', 'proposal_id', 'actions'))


def _parse_json_loose(raw: str | bytes):
    """Parse JSON from raw bytes/str, stripping optional Markdown fences or wrapper prose."""
    text = raw.decode('utf-8') if isinstance(raw, (bytes, bytearray)) else str(raw)
    stripped = text.strip()
    if not stripped:
        raise ValueError('empty AgentArts response')
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass
    fence = _CODE_FENCE.search(stripped)
    if fence:
        try:
            return json.loads(fence.group(1).strip())
        except json.JSONDecodeError:
            pass
    start = stripped.find('{')
    if start != -1:
        decoder = json.JSONDecoder()
        try:
            obj, _ = decoder.raw_decode(stripped, start)
            return obj
        except json.JSONDecodeError:
            pass
    raise ValueError('AgentArts response is not valid JSON')


def _parse_sse_response(raw_text: str):
    """Extract the final JSON object or assembled delta text from an SSE stream."""
    events = []
    chunks = []
    for line in raw_text.splitlines():
        item = line.strip()
        if not item.startswith('data:'):
            continue
        data = item[5:].strip()
        if not data or data == '[DONE]':
            continue
        try:
            parsed = json.loads(data)
        except json.JSONDecodeError:
            chunks.append(data)
            continue
        if isinstance(parsed, dict):
            events.append(parsed)
            for key in ('delta', 'content', 'answer', 'text'):
                val = parsed.get(key)
                if isinstance(val, str):
                    chunks.append(val)
            choices = parsed.get('choices')
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                delta = choices[0].get('delta') or choices[0].get('message') or {}
                if isinstance(delta, dict) and isinstance(delta.get('content'), str):
                    chunks.append(delta['content'])
        elif isinstance(parsed, str):
            chunks.append(parsed)

    for event in reversed(events):
        if any(k in event for k in ('proposal', 'outputs', 'result_kind', 'status', 'data')):
            return event
    if chunks:
        return _parse_json_loose(''.join(chunks))
    if events:
        return events[-1]
    raise ValueError('empty AgentArts SSE stream')


def _parse_response_bytes(raw: bytes) -> tuple[object, str]:
    text = raw.decode('utf-8')
    stripped = text.lstrip()
    if stripped.startswith(('data:', 'event:')):
        return _parse_sse_response(text), 'sse'
    return _parse_json_loose(text), 'json'


def _walk_path(root, segments: list[str] | tuple[str, ...]):
    current = root
    for segment in segments:
        if isinstance(current, str):
            current = _parse_json_loose(current)
        if isinstance(current, list) and segment.isdigit():
            current = current[int(segment)]
        elif isinstance(current, dict) and segment in current:
            current = current[segment]
        else:
            raise KeyError(segment)
    if isinstance(current, str):
        current = _parse_json_loose(current)
    if not isinstance(current, dict):
        raise ValueError('unexpected AgentArts result')
    return current


def extract_agentarts_result(root, result_path: list[str]) -> tuple[dict, str]:
    """Extract a structured dict using ``result_path`` with safe fallbacks for default ``proposal``."""
    try:
        return _walk_path(root, result_path), '.'.join(result_path)
    except (KeyError, IndexError, ValueError, TypeError):
        if result_path != ['proposal']:
            raise
    for candidate_path in _FALLBACK_PATHS:
        try:
            value = _walk_path(root, candidate_path)
        except (KeyError, IndexError, ValueError, TypeError):
            continue
        if set(value) & _PAYLOAD_MARKERS:
            return value, '.'.join(candidate_path)
    raise KeyError('proposal')


class AgentArtsWorkflow:
    def __init__(self, url, key, *, result_path='proposal', timeout=20):
        endpoint = urlsplit(url)
        if endpoint.scheme != 'https' or not endpoint.hostname or endpoint.username or endpoint.password:
            raise ValueError('AgentArts workflow URL must be HTTPS')
        if not key:
            raise ValueError('AgentArts runtime key is required')
        if type(timeout) not in (int, float) or not 0 < timeout <= 300:
            raise ValueError('AgentArts timeout must be within 0..300 seconds')
        self.url, self.key, self.timeout = url, key, timeout
        self.endpoint_host = endpoint.hostname
        self.result_path = [seg for seg in result_path.split('.') if seg] if result_path else []
        self._local = threading.local()

    @property
    def last_trace(self):
        return copy.deepcopy(getattr(self._local, 'trace', {}))

    def __call__(self, text, context):
        session_id = uuid4().hex
        started = time.perf_counter()
        trace = {
            'session_id': session_id,
            'endpoint_host': self.endpoint_host,
            'result_path': '.'.join(self.result_path),
        }
        self._local.trace = trace
        request = Request(self.url, method='POST', headers={
            'Content-Type': 'application/json',
            'Authorization': 'Bearer ' + self.key,
            'x-hw-agentarts-session-id': session_id,
        }, data=json.dumps({'inputs': {'query': text, 'context': context}}, ensure_ascii=False).encode('utf-8'))
        try:
            raw_bytes = request_bytes(request, self.timeout)
            parsed, fmt = _parse_response_bytes(raw_bytes)
            trace['response_format'] = fmt
            result, resolved = extract_agentarts_result(parsed, self.result_path)
            trace['resolved_path'] = resolved
            trace['status'] = 'ok'
            return result
        except HTTPError as exc:
            trace['status'] = 'error'
            trace['http_status'] = exc.code
            trace['error_type'] = f'HTTPError({exc.code})'
            raise
        except Exception as exc:
            trace['status'] = 'error'
            trace['error_type'] = type(exc).__name__
            raise
        finally:
            trace['elapsed_ms'] = round((time.perf_counter() - started) * 1000, 2)
