#!/usr/bin/env python3
"""Read-only deployment smoke test for the SenseHome demo/MCP gateway."""

from __future__ import annotations

import argparse
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


EXPECTED_TOOLS = {
    'sensehome_list_devices',
    'sensehome_get_device_state',
    'sensehome_get_household_rules',
    'sensehome_get_care_incidents',
    'sensehome_get_sensing_status',
    'sensehome_validate_proposal',
}
class RejectRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


DIRECT_OPENER = build_opener(ProxyHandler({}), RejectRedirectHandler())
PROXY_OPENER = build_opener(RejectRedirectHandler())


def validate_base_url(base_url: str, *, allow_local_http: bool = False) -> str:
    parsed = urlsplit(base_url)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('base URL must not contain credentials, query, or fragment')
    if parsed.path not in ('', '/'):
        raise ValueError('base URL must point to the gateway origin without a path')
    if not parsed.hostname:
        raise ValueError('base URL must include a host')
    is_loopback = parsed.hostname.lower() in {'localhost', '127.0.0.1', '::1'}
    if parsed.scheme != 'https' and not (allow_local_http and is_loopback and parsed.scheme == 'http'):
        raise ValueError('remote gateway URL must use HTTPS')
    return f'{parsed.scheme}://{parsed.netloc}'


def request_json(url, *, method='GET', body=None, token=None, timeout=10):
    headers = {'Accept': 'application/json'}
    data = None
    if body is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
    if token is not None:
        headers['Authorization'] = f'Bearer {token}'
    request = Request(url, data=data, headers=headers, method=method)
    try:
        parsed_host = urlsplit(url).hostname
        opener = DIRECT_OPENER if parsed_host and parsed_host.lower() in {'localhost', '127.0.0.1', '::1'} else PROXY_OPENER
        response_context = opener.open(request, timeout=timeout)
        with response_context as response:
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                return response.status, {'_error': 'response_too_large'}
            try:
                return response.status, json.loads(raw.decode('utf-8'))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return response.status, {'_error': 'invalid_json'}
    except HTTPError as error:
        try:
            payload = json.loads(error.read(2_000_001).decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = {'_error': 'invalid_json'}
        return error.code, payload
    except (URLError, TimeoutError, OSError) as error:
        # Never print a request/header or exception text that could include credentials.
        raise RuntimeError(f'connection failed ({type(error).__name__})') from None


def validate_tools(payload):
    try:
        tools = payload['result']['tools']
        names = [tool['name'] for tool in tools]
    except (KeyError, TypeError):
        raise ValueError('MCP tools/list response has an unexpected shape') from None
    if len(names) != len(EXPECTED_TOOLS) or set(names) != EXPECTED_TOOLS:
        raise ValueError('MCP tool list differs from the expected six non-execution tools')
    lowered = [name.lower() for name in names]
    if any(any(term in name for term in ('confirm', 'execute', 'actuate')) for name in lowered):
        raise ValueError('MCP exposes a prohibited execution-like tool')
    return sorted(names)


def tool_result_payload(payload):
    try:
        result = payload['result']
        if result.get('isError') is True:
            raise ValueError('MCP read-only tool call returned an error')
        structured = result.get('structuredContent')
        if isinstance(structured, dict):
            return structured
        for item in result.get('content', []):
            if item.get('type') == 'text':
                try:
                    parsed = json.loads(item['text'])
                except (KeyError, TypeError, json.JSONDecodeError):
                    continue
                if isinstance(parsed, dict):
                    return parsed
    except (KeyError, TypeError, AttributeError):
        pass
    raise ValueError('MCP tools/call response has no structured device result')


def verify_gateway(base_url, tool_key, operator_key, *, requester=request_json, timeout=10, allow_local_http=False):
    base_url = validate_base_url(base_url, allow_local_http=allow_local_http)
    if not tool_key or not operator_key or tool_key == operator_key:
        raise ValueError('distinct SENSEHOME_TOOL_KEY and SENSEHOME_OPERATOR_KEY are required')

    status, health = requester(f'{base_url}/healthz', timeout=timeout)
    if status != 200 or health != {'status': 'ok'}:
        raise ValueError(f'health check failed (HTTP {status})')

    status, _ = requester(f'{base_url}/api/v1/devices', timeout=timeout)
    if status != 401:
        raise ValueError(f'anonymous access check expected HTTP 401, received {status}')

    status, initialized = requester(
        f'{base_url}/mcp', method='POST', token=tool_key, timeout=timeout,
        body={
            'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
            'params': {
                'protocolVersion': '2025-03-26',
                'capabilities': {},
                'clientInfo': {'name': 'sensehome-deployment-check', 'version': '1'},
            },
        },
    )
    if status != 200 or 'result' not in initialized or 'error' in initialized:
        raise ValueError(f'MCP initialize failed (HTTP {status})')

    status, listed = requester(
        f'{base_url}/mcp', method='POST', token=tool_key, timeout=timeout,
        body={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}},
    )
    if status != 200:
        raise ValueError(f'MCP tools/list failed (HTTP {status})')
    tool_names = validate_tools(listed)

    status, called = requester(
        f'{base_url}/mcp', method='POST', token=tool_key, timeout=timeout,
        body={
            'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
            'params': {'name': 'sensehome_list_devices', 'arguments': {'limit': 2}},
        },
    )
    if status != 200:
        raise ValueError(f'MCP read-only device query failed (HTTP {status})')
    devices = tool_result_payload(called)
    if devices.get('mode') != 'software-demo':
        raise ValueError('gateway is not using the expected isolated software-demo backend')
    if not isinstance(devices.get('items'), list) or len(devices['items']) > 2:
        raise ValueError('device query returned an unexpected item list')

    status, _ = requester(
        f'{base_url}/mcp', method='POST', token=operator_key, timeout=timeout,
        body={'jsonrpc': '2.0', 'id': 4, 'method': 'tools/list', 'params': {}},
    )
    if status != 403:
        raise ValueError(f'operator/MCP separation expected HTTP 403, received {status}')

    return {
        'base_url': base_url,
        'health': 'ok',
        'anonymous_access': 'denied',
        'mcp_initialize': 'ok',
        'tool_count': len(tool_names),
        'tools': tool_names,
        'read_only_device_query': 'ok',
        'backend_mode': devices['mode'],
        'operator_mcp_access': 'denied',
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description='Read-only smoke test for a SenseHome software-demo gateway')
    parser.add_argument('--base-url', required=True, help='HTTPS gateway origin, e.g. https://demo.example.com')
    parser.add_argument('--timeout', type=float, default=10, help='Per-request timeout in seconds (default: 10)')
    parser.add_argument('--allow-local-http', action='store_true', help='Permit HTTP only for loopback smoke tests')
    args = parser.parse_args(argv)
    if not 0 < args.timeout <= 60:
        parser.error('--timeout must be within (0, 60]')
    tool_key = os.environ.get('SENSEHOME_TOOL_KEY')
    operator_key = os.environ.get('SENSEHOME_OPERATOR_KEY')
    try:
        result = verify_gateway(
            args.base_url, tool_key, operator_key,
            timeout=args.timeout, allow_local_http=args.allow_local_http,
        )
    except (ValueError, RuntimeError) as error:
        print(f'FAIL: {error}', file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
