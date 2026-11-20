"""Pure HTTP formatting and local request-boundary helpers.

The adapter owns sessions, routes and I/O. These functions preserve its
existing local-only address rules and response representation.
"""
import json


def encode_json_response(value):
    return json.dumps(value, ensure_ascii=False).encode()


def local_host_matches(host, port):
    return host == f'127.0.0.1:{port}'


def local_origin_matches(origin, port):
    return origin == f'http://127.0.0.1:{port}'
