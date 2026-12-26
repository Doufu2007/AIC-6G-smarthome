"""Call a deployed Huawei Cloud AgentArts workflow or multi-agent app.

Supports standard JSON responses, Markdown code-fenced JSON strings, Server-Sent
Events (``text/event-stream``) frames, dot-separated object/array result paths
(e.g. ``outputs.proposal`` or ``choices.0.message.content``), and automatic
fallback probing when the default ``proposal`` path is wrapped by the platform.
"""
from __future__ import annotations

import copy
import math
from concurrent.futures import wait, FIRST_EXCEPTION
import json
import re
import threading
import time
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request
from uuid import uuid4

from deadline import request_response, BoundedCallPool, DeadlineExceeded

_READS = BoundedCallPool(8, name='inspection-care')
_READ_SETS = threading.BoundedSemaphore(4)
READ_QUERIES = (
    '只检查入户门磁和客厅温度，报告状态，不执行操作。',
    '仅解释SOS超时无人确认的照护预案，不通知，不操作设备。',
)


def validated_snapshot(combined):
    """Return minimal, typed telemetry for the fixed read-only scenario."""
    report = _readonly_answer(json.dumps(combined))
    if report.get('agent_role') != 'inspection-care':
        raise ValueError('unexpected report role')
    care = report['care']
    refs = care.get('rule_refs')
    rows = report.get('checklist', {}).get('observations')
    rid = report.get('read_id')
    if (not isinstance(rows, list) or len(rows) != 2 or not all(isinstance(r, dict) for r in rows)
            or not isinstance(rid, str) or not re.fullmatch('[0-9a-f]{10}', rid)
            or not isinstance(refs, list) or 'SOP-002' not in refs
            or care.get('read_id') or care.get('tools_used') or care.get('checklist', {}).get('observations')):
        raise ValueError('incomplete inspection or care report')
    states = {r.get('entity_id'): r.get('state') for r in rows}
    door = states.get('binary_sensor.front_door')
    temp = states.get('sensor.living_temperature')
    if door not in ('on', 'off') or type(temp) not in (str, int, float) or not math.isfinite(float(temp)):
        raise ValueError('unavailable or invalid observation')
    return dict(door=door, temperature=float(temp), rule='SOP-002')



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
_PAYLOAD_MARKERS = frozenset(('result_kind', 'status', 'proposal_id', 'actions', 'schema_version', 'intent'))
_CANDIDATE_REFERENCE = re.compile(r'c_[a-f0-9]{16}')
_SERVICE_NAME = re.compile(r'[a-z_]+\.[a-z_]+')
_TRACE_ID = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._:/=-]{0,127}')
_PROVIDER_TRACE_HEADERS = ('x-hw-agentarts-trace-id', 'x-hw-trace-id', 'x-request-id')
_HOUSEHOLD_CANDIDATE_LIMIT = 32


def build_household_context(devices):
    """Create a scoped, short-lived cloud view and its local reference map."""
    candidates, references, seen = [], {}, set()
    for device in devices:
        entity_id = device['entity_id']
        if entity_id in seen:
            continue
        if len(candidates) == _HOUSEHOLD_CANDIDATE_LIMIT:
            raise ValueError('too many scoped household candidates')
        seen.add(entity_id)
        reference = 'c_' + uuid4().hex[:16]
        candidates.append({
            'ref': reference,
            'room': device['room'],
            'name': device['name'],
            'kind': device['kind'],
            'capabilities': list(device.get('supported_services', ())),
        })
        references[reference] = entity_id
    return {'schema_version': 1, 'candidates': candidates}, references


def _validate_household_context(value):
    if (not isinstance(value, dict) or set(value) != {'schema_version', 'candidates'}
            or type(value['schema_version']) is not int or value['schema_version'] != 1
            or not isinstance(value['candidates'], list)
            or len(value['candidates']) > _HOUSEHOLD_CANDIDATE_LIMIT):
        raise ValueError('invalid household context schema')
    seen = set()
    for candidate in value['candidates']:
        if (not isinstance(candidate, dict)
                or set(candidate) != {'ref', 'room', 'name', 'kind', 'capabilities'}
                or not all(isinstance(candidate[key], str) and 0 < len(candidate[key]) <= 96
                           for key in ('ref', 'room', 'name', 'kind'))
                or not _CANDIDATE_REFERENCE.fullmatch(candidate['ref'])
                or candidate['ref'] in seen
                or not isinstance(candidate['capabilities'], list)
                or len(candidate['capabilities']) > 24
                or not all(isinstance(service, str) and 0 < len(service) <= 96 and _SERVICE_NAME.fullmatch(service)
                           for service in candidate['capabilities'])):
            raise ValueError('invalid household context candidate')
        seen.add(candidate['ref'])


def cloud_provenance(trace):
    """Expose observed transport fields separately from model-supplied output."""
    if not isinstance(trace, dict):
        return {}
    status = trace.get('http_status')
    if (trace.get('status') != 'ok' or trace.get('transport') != 'https_response'
            or type(status) is not int or not 200 <= status < 300):
        return {}
    return {
        'transport': 'https_response',
        'http_status': status,
        'provider_trace_id': trace.get('provider_trace_id'),
        'provider_trace_header': trace.get('provider_trace_header'),
        'workflow_mode': trace.get('workflow_mode'),
        'response_format': trace.get('response_format'),
    }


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


def _readonly_answer(text):
    """Handle the low-code runtime's corrected reports, never competing proposals."""
    blocks = _CODE_FENCE.findall(text)
    values = [json.loads(part) for part in blocks or [text]]
    if not all(isinstance(v, dict) for v in values):
        raise ValueError('expected a structured workflow answer')
    if len(values) > 1:
        for v in values:
            if (v.get('result_kind') != 'read_only_report' or v.get('actions') != []
                    or v.get('agent_role') != 'inspection-agent' or not v.get('read_id')):
                raise ValueError('ambiguous workflow answers')
    for value in values:
        if value.get('agent_role') == 'inspection-care':
            inspection = value.get('inspection')
            care = value.get('care')
            if (not isinstance(inspection, dict) or not isinstance(care, dict)
                    or inspection.get('agent_role') not in ('check_agent', 'inspection-agent')
                    or care.get('agent_role') != 'care-copilot-agent'
                    or any(obj.get('result_kind') != 'read_only_report' for obj in (inspection, care))
                    or value.get('result_kind', 'read_only_report') != 'read_only_report'
                    or not value.get('read_id') or inspection.get('read_id') != value['read_id']
                    or any(obj.get('actions') != [] for obj in (value, inspection, care))):
                raise ValueError('inconsistent combined report')
            value['inspection'] = _readonly_answer(json.dumps(inspection))
            value['care'] = _readonly_answer(json.dumps(care))
            if 'checklist' in value and value['checklist'] != value['inspection'].get('checklist'):
                raise ValueError('conflicting combined checklist')
            value['result_kind'] = 'read_only_report'
            value['checklist'] = value['inspection']['checklist']
        if value.get('result_kind') != 'read_only_report':
            continue
        tables = [value, value.get('check', {}), value.get('checklist', {})]
        if any(not isinstance(t, dict) or t.get('actions', []) != [] for t in tables):
            raise ValueError('invalid read-only response')
        observations = [t[k] for t in tables for k in ('observations', 'check.observations')
                        if k in t and (k == 'observations' or t[k] is not None)]
        if observations:
            if not isinstance(observations[0], list) or any(x != observations[0] for x in observations):
                raise ValueError('conflicting observations')
            value.setdefault('checklist', {})['observations'] = observations[0]
            value.pop('observations', None)
            alias = value.get('check')
            if alias is not None and set(alias) <= {'observations', 'check.observations', 'scope'}:
                if 'scope' in alias and alias['scope'] != [
                        row.get('entity_id') for row in observations[0] if isinstance(row, dict)]:
                    raise ValueError('inconsistent inspection scope')
                value.pop('check')
            value.pop('check.observations', None)
        if 'actions' not in value and value.get('checklist', {}).get('actions') == []:
            value['actions'] = []
    if any(v != values[-1] for v in values):
        raise ValueError('conflicting workflow answers')
    return values[-1]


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

    names = [e.get('event') for e in events]
    if 'error' in names:
        raise ValueError('AgentArts reported an SSE error')
    if any(k in names for k in ('task_start', 'workflow_started', 'workflow_finished', 'workflow_end')):
        if names[-1] != 'end':
            raise ValueError('incomplete SSE response')
        if 'workflow_finished' in names:
            data = next(e['data'] for e in reversed(events) if e.get('event') == 'workflow_finished')
            if data.get('status', {}).get('desc') != 'succeeded':
                raise ValueError('workflow failed')
            answer = data['outputs']['responseContent']
        elif 'workflow_end' in names and names[-2] == 'task_end':
            answer = next(e['data']['answer'] for e in reversed(events) if e.get('event') == 'workflow_end')
        else:
            raise ValueError('missing final workflow result')
        return _readonly_answer(answer)
    for event in reversed(events):
        if set(event) & (_PAYLOAD_MARKERS | {'proposal', 'outputs', 'data'}):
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
    def __init__(self, url, key, *, result_path='proposal', timeout=None, mode='gateway'):
        endpoint = urlsplit(url)
        if endpoint.scheme != 'https' or not endpoint.hostname or endpoint.username or endpoint.password:
            raise ValueError('AgentArts workflow URL must be HTTPS')
        if not key:
            raise ValueError('AgentArts runtime key is required')
        if timeout is None:
            timeout = 120 if mode == 'agent' else 20
        if type(timeout) not in (int, float) or not 0 < timeout <= 300:
            raise ValueError('AgentArts timeout must be within 0..300 seconds')
        if mode not in ('gateway', 'household', 'agent'):
            raise ValueError('AgentArts workflow mode must be gateway, household or agent')
        self.url, self.key, self.timeout = url, key, timeout
        self.mode = mode
        self.endpoint_host = endpoint.hostname
        self.result_path = [seg for seg in result_path.split('.') if seg] if result_path else []
        self._local = threading.local()

    @property
    def last_trace(self):
        return copy.deepcopy(getattr(self._local, 'trace', {}))

    def parallel_inspection_care(self, *, budget=None):
        return self.inspection_care(parallel=True, budget=budget)

    def inspection_care(self, *, parallel, budget=None):
        """Use one deadline for two read-only calls. Never retry or return partial results."""
        self._local.trace = {}
        if self.mode != 'agent':
            raise ValueError('agent mode required')
        budget = self.timeout if budget is None else budget
        if type(parallel) is not bool:
            raise ValueError('explicit scheduling mode required')
        if type(budget) not in (int, float) or not 0 < budget <= 300:
            raise ValueError('invalid joint budget')
        end = time.monotonic() + budget

        def query(prompt):
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise DeadlineExceeded('joint deadline')
            answer = self(prompt, '', _timeout=min(remaining, self.timeout))
            return answer, self.last_trace

        if not _READ_SETS.acquire(blocking=False):
            raise DeadlineExceeded('joint query capacity exhausted')
        futures = []
        try:
            if parallel:
                for prompt in READ_QUERIES:
                    futures.append(_READS.submit(query, prompt))
                done, pending = wait(futures, timeout=max(0, end-time.monotonic()),
                                     return_when=FIRST_EXCEPTION)
                for f in done:
                    f.result()
                if pending:
                    raise DeadlineExceeded('joint deadline')
                (inspection, first), (care, second) = [f.result() for f in futures]
            else:
                (inspection, first), (care, second) = [query(p) for p in READ_QUERIES]
        finally:
            for f in futures:
                f.cancel()
            _READ_SETS.release()
            self._local.trace = {}
        if time.monotonic() >= end:
            raise DeadlineExceeded('joint deadline')
        combined = _readonly_answer(json.dumps({
            'agent_role': 'inspection-care', 'actions': [], 'inspection': inspection,
            'care': care, 'read_id': inspection.get('read_id'),
        }))
        validated_snapshot(combined)
        self._local.trace = {'inspection': first, 'care': second}
        return combined

    def __call__(self, text, context, *, home_context=None, _timeout=None):
        session_id = uuid4().hex
        started = time.perf_counter()
        trace = {
            'session_id': session_id,
            'endpoint_host': self.endpoint_host,
            'result_path': '.'.join(self.result_path),
            'workflow_mode': self.mode,
        }
        self._local.trace = trace
        try:
            inputs = {'query': text, 'context': context}
            if self.mode == 'household':
                if context or home_context is None:
                    raise ValueError('household context required and legacy callback disabled')
                _validate_household_context(home_context)
                inputs['home_context'] = json.dumps(home_context, ensure_ascii=False, separators=(',', ':'))
            elif home_context is not None:
                raise ValueError('household context requires household workflow mode')
            if self.mode == 'agent' and context:
                raise ValueError('agent mode accepts only a query')
            body = {'query': text} if self.mode == 'agent' else {'inputs': inputs}
            request = Request(self.url, method='POST', headers={
                'Content-Type': 'application/json',
                'Authorization': 'Bearer ' + self.key,
                'x-hw-agentarts-session-id': session_id,
            }, data=json.dumps(body, ensure_ascii=False).encode('utf-8'))
            status, headers, reason, raw_bytes = request_response(request, self.timeout if _timeout is None else _timeout)
            trace.update(transport='https_response', http_status=status)
            received_headers = {name.lower(): value for name, value in headers.items()}
            for name in _PROVIDER_TRACE_HEADERS:
                value = received_headers.get(name, '')
                if isinstance(value, str) and _TRACE_ID.fullmatch(value) and self.key not in value:
                    trace.update(provider_trace_id=value, provider_trace_header=name)
                    break
            if not 200 <= status < 300:
                raise HTTPError(request.full_url, status, reason, headers, BytesIO(raw_bytes))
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
