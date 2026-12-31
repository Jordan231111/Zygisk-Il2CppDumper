"""The browser uses bounded pages from one local index and fixed read-only routes."""
import copy
import http.client
import json
import pathlib
import queue
import tempfile
import threading
import unittest
import urllib.parse

from reporting.query import Report
from reporting.viewer import create_server
from tests.test_reporting import fixture, key


class ViewerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = pathlib.Path(temporary.name) / 'input.jsonl'
        rows = fixture()
        base = rows[3]
        fields = []
        for index in range(151):
            field = copy.deepcopy(base)
            field['id'] = f'field-{index}'
            field['name'] = f'Field {index:03d}'
            field['key'] = key(field['owner_key'], 'field', field['name'])
            fields.append(field)
        fields[0]['name'] = '<img src=x onerror=alert(1)>'
        fields[0]['key'] = key(fields[0]['owner_key'], 'field', fields[0]['name'])
        rows = [*rows[:3], *fields, rows[-1]]
        rows[-1]['counts']['fields'] = 151
        self.source.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        self.original = self.source.read_bytes()
        ready = queue.Queue()

        def serve():
            with Report(self.source) as report:
                server, url = create_server(report)
                ready.put((server, url))
                try:
                    server.serve_forever(poll_interval=0.01)
                finally:
                    server.server_close()
        self.thread = threading.Thread(target=serve)
        self.thread.start()
        self.server, url = ready.get(timeout=10)
        self.url = urllib.parse.urlsplit(url)
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.thread.join(timeout=10)
        self.assertFalse(self.thread.is_alive())
        self.assertEqual(self.source.read_bytes(), self.original)

    def get(self, route='', headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.url.port, timeout=5)
        try:
            connection.request('GET', self.url.path + route, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def test_assets_and_local_headers(self):
        code, headers, body = self.get()
        self.assertEqual(code, 200)
        self.assertIn(b'Declaration browser', body)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
        self.assertEqual(self.get('app.js')[0], 200)
        self.assertEqual(self.get('../reporting/core.py')[0], 404)

    def test_pagination_and_literal_search(self):
        first = json.loads(self.get('api/search?member=field&limit=50')[2])
        second = json.loads(self.get('api/search?member=field&limit=50&offset=50')[2])
        self.assertEqual(first['matched'], 151)
        self.assertEqual(first['items'][0]['namespace'], 'Example')
        self.assertEqual(len(first['items']), 50)
        self.assertFalse({r['id'] for r in first['items']} & {r['id'] for r in second['items']})
        matched = json.loads(self.get('api/search?search=' + urllib.parse.quote('Field 150'))[2])
        self.assertEqual(matched['matched'], 1)

    def test_record_content_is_json_data(self):
        code, headers, body = self.get('api/record?id=field-0')
        self.assertEqual(code, 200)
        self.assertTrue(headers['Content-Type'].startswith('application/json'))
        self.assertEqual(json.loads(body)['name'], '<img src=x onerror=alert(1)>')
        script = self.get('app.js')[2].decode()
        self.assertNotIn('innerHTML', script)
        self.assertIn('textContent', script)

    def test_bounds_and_duplicate_options(self):
        for query in ('limit=101', 'offset=-1', 'limit=1&limit=2', 'unknown=x'):
            with self.subTest(query=query):
                self.assertEqual(self.get('api/search?' + query)[0], 400)

    def test_foreign_hosts_and_origins_are_rejected(self):
        self.assertEqual(self.get('api/summary', {'Host': 'example.test'})[0], 403)
        self.assertEqual(self.get('api/summary', {'Origin': 'https://example.test'})[0], 403)


if __name__ == '__main__':
    unittest.main()
