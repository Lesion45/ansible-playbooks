#!/usr/bin/env python3
"""Smoke/CRUD and canary checks for the self-signed TLS training stack."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import ssl
import time
import urllib.error
import urllib.request


def request(base, path, body=None):
    payload = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=payload, headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=10, context=ssl._create_unverified_context()) as response:
        data = response.read()
        return response.status, response.headers, data


def check_health(base, tag):
    code, headers, body = request(base, '/health')
    health = json.loads(body)
    if code != 200 or health.get('status') != 'ok' or health.get('db') is not True:
        raise RuntimeError('Application or database is not ready')
    if tag and headers.get('X-App-Version') != tag:
        raise RuntimeError('The responding backend does not match the expected image tag')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', required=True)
    parser.add_argument('--expected-tag', default='')
    parser.add_argument('--requests', type=int, default=1)
    parser.add_argument('--min-success', type=int)
    parser.add_argument('--crud', action='store_true')
    args = parser.parse_args()
    base = args.url.rstrip('/')
    if args.requests < 1:
        parser.error('--requests must be positive')
    minimum = args.min_success if args.min_success is not None else args.requests
    if not 1 <= minimum <= args.requests:
        parser.error('--min-success must be between 1 and --requests')
    for attempt in range(30):
        try:
            check_health(base, args.expected_tag)
            break
        except (OSError, ValueError, RuntimeError):
            if attempt == 29:
                raise
            time.sleep(2)
    def probe(_):
        try:
            check_health(base, args.expected_tag)
            return True
        except (OSError, ValueError, RuntimeError):
            return False
    with ThreadPoolExecutor(max_workers=min(10, args.requests)) as pool:
        successes = sum(pool.map(probe, range(args.requests)))
    print(f'Health requests passed: {successes}/{args.requests}, required: {minimum}')
    if successes < minimum:
        raise SystemExit(1)
    code, _, body = request(base, '/')
    if code != 200 or b'id="app"' not in body:
        raise RuntimeError('Frontend is unavailable')
    if args.crud:
        title = f'CI smoke {args.expected_tag or "manual"}'
        code, _, body = request(base, '/api/notes', {'title': title, 'body': 'Created by smoke test'})
        if code != 201:
            raise RuntimeError('Create note did not return 201')
        note_id = json.loads(body)['id']
        _, _, body = request(base, f'/api/notes/{note_id}')
        if json.loads(body).get('title') != title:
            raise RuntimeError('Created note cannot be read')
        _, _, body = request(base, '/api/notes')
        if not any(n['id'] == note_id for n in json.loads(body)):
            raise RuntimeError('Created note is missing from list')
        print(f'CRUD passed, note id: {note_id}')
    print(f'Smoke passed for {base}, backend tag: {args.expected_tag or "not checked"}')


if __name__ == '__main__':
    main()
