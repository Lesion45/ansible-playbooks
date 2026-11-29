#!/usr/bin/env python3
"""Check an ALREADY deployed lab stack. Does not start or stop containers."""
import argparse
import json
import ssl
import urllib.request


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='https://localhost:8443')
    args = parser.parse_args()
    base = args.url.rstrip('/')
    # The assignment uses a self-signed certificate on the private lab stack.
    context = ssl._create_unverified_context()

    def call(path, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(base + path, data=data, headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=10, context=context) as response:
            return response.status, json.load(response)

    code, health = call('/health')
    assert code == 200 and health == {'status': 'ok', 'db': True}, health
    print('PASS: gateway -> backend -> PostgreSQL readiness')
    code, created = call('/api/notes', {'title': 'Smoke test', 'body': 'Created through TLS gateway'})
    assert code == 201 and isinstance(created['id'], int), created
    code, note = call('/api/notes/' + str(created['id']))
    assert code == 200 and note['title'] == 'Smoke test', note
    code, notes = call('/api/notes')
    assert code == 200 and any(n['id'] == created['id'] for n in notes), notes
    print('PASS: create, get and list a persisted note (id=%s)' % created['id'])
    with urllib.request.urlopen(base + '/', timeout=10, context=context) as response:
        assert response.status == 200 and b'id="app"' in response.read()
    print('PASS: frontend HTML through TLS gateway')


if __name__ == '__main__':
    main()
