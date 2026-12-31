"""A local, paginated report browser backed by the validated working index."""
import http.server
import json
import pathlib
import secrets
import sqlite3
import urllib.parse

from . import core
from .query import Report, Selection, encode

ASSETS = pathlib.Path(__file__).with_name('web')
MAX_RESPONSE = 4 * 1024 * 1024


class LocalServer(http.server.HTTPServer):
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(5)
        return connection, address


def create_server(report, port=0):
    core.require(type(port) is int and 0 <= port <= 65535, 'option', 'viewer port')
    token = secrets.token_urlsafe(24)

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *unused):
            pass  # Query strings and declaration names stay out of server logs.

        def reply(self, code, payload, content_type='application/json; charset=utf-8'):
            if isinstance(payload, dict):
                payload = encode(payload).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            try:
                self.get()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except (core.ReportError, ValueError, sqlite3.Error) as error:
                self.reply(400, dict(error=str(error)))

        def get(self):
            host = f'127.0.0.1:{self.server.server_port}'
            if self.headers.get('Host') != host or self.headers.get('Origin') not in (None, 'http://' + host):
                self.reply(403, dict(error='local origin required'))
                return
            parsed = urllib.parse.urlsplit(self.path)
            prefix = '/' + token + '/'
            if not parsed.path.startswith(prefix):
                self.reply(404, dict(error='unknown report session'))
                return
            path = parsed.path[len(prefix):]
            assets = {'': ('index.html', 'text/html; charset=utf-8'),
                      'app.js': ('app.js', 'text/javascript; charset=utf-8'),
                      'style.css': ('style.css', 'text/css; charset=utf-8')}
            if path in assets:
                name, mime = assets[path]
                self.reply(200, (ASSETS / name).read_bytes(), mime)
                return
            parameters = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, max_num_fields=16)
            core.require(all(len(values) == 1 for values in parameters.values()), 'option', 'duplicate query option')
            values = {key: value[0] for key, value in parameters.items()}
            if path == 'api/summary':
                self.reply(200, dict(status=report.summary['status'], counts=report.summary['counts'],
                                     records=report.summary['records'], integrity=report.summary['integrity']))
            elif path == 'api/search':
                allowed = set(Selection.__dataclass_fields__) | {'offset', 'limit'}
                core.require(set(values) <= allowed, 'option', 'unknown query option')
                offset, limit = int(values.pop('offset', '0')), int(values.pop('limit', '50'))
                core.require(0 <= offset <= core.MAX_BYTES and 1 <= limit <= 100, 'option', 'pagination bounds')
                if 'warnings' in values:
                    core.require(values['warnings'] in ('true', 'false'), 'option', 'warning filter')
                    values['warnings'] = values['warnings'] == 'true'
                core.require(all(type(value) is bool or len(value) <= 16384 for value in values.values()), 'option', 'query length')
                selection = report.select(Selection(**values))
                rows = report.db.execute('''SELECT r.id,r.kind,substr(r.name,1,512),substr(coalesce(t.namespace,r.namespace),1,512),
                        length(r.name)>512 FROM records r JOIN selected s USING(id)
                        JOIN normalized n USING(id)
                        LEFT JOIN records t ON t.id=CASE WHEN r.kind='type' THEN r.id ELSE r.owner END AND t.kind='type'
                        WHERE s.context=0
                        ORDER BY r.kind,r.name,n.stable_id LIMIT ? OFFSET ?''', (limit, offset))
                items = [dict(id=identity, kind=kind, name=name, namespace=space, truncated=bool(truncated))
                         for identity, kind, name, space, truncated in rows]
                self.reply(200, dict(items=items, matched=selection['selected']-selection['context'],
                                     context=selection['context'], offset=offset, limit=limit))
            elif path == 'api/record':
                core.require(set(values) == {'id'} and len(values['id']) <= 512, 'option', 'record id')
                record = report.record(values['id'])
                payload = encode(record).encode()
                if len(payload) > MAX_RESPONSE:
                    self.reply(413, dict(error='Record exceeds the browser detail limit; use the CLI to export it.'))
                else:
                    self.reply(200, payload)
            else:
                self.reply(404, dict(error='unknown viewer route'))

    server = LocalServer(('127.0.0.1', port), Handler)
    return server, f'http://127.0.0.1:{server.server_port}/{token}/'


def serve(source, port=0):
    with Report(source) as report:
        server, url = create_server(report, port)
        try:
            print(f'Local report viewer: {url}', flush=True)
            server.serve_forever(poll_interval=0.2)
        finally:
            server.server_close()
