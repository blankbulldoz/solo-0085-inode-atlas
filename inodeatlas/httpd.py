import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .encoding import encode
from .faults import Invalid, Missing
from .fields import record
from .samples import load_open_sample, load_samples
from .transport import query_path, read_document, route
from .webassets import ASSETS, asset, page

LOOPBACK = '127.0.0.1'


class DeskServer(ThreadingHTTPServer):
    def __init__(self, port, desk):
        self.desk = desk
        super().__init__((LOOPBACK, port), Handler)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(20)
        super().setup()

    def do_GET(self):
        self.handle_request(self.get_route)

    def do_POST(self):
        self.handle_request(self.post_route)

    def handle_request(self, route_handler):
        port = self.server.server_port
        hosts = {f'{LOOPBACK}:{port}', f'localhost:{port}'}
        host = self.headers.get('Host')
        origin = self.headers.get('Origin')
        if host not in hosts or (origin and origin != f'http://{host}'):
            self.reply_json({'error': '仅允许本机同源访问'}, 403)
            return
        try:
            route_handler(*route(self.path))
        except Invalid as error:
            self.reply_json({'error': str(error)}, 400)
        except Missing as error:
            self.reply_json({'error': str(error)}, 404)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception:
            logging.exception('工作台请求失败')
            self.reply_json({'error': '工作台无法完成请求，请检查服务日志'}, 500)

    def get_route(self, path, query):
        desk = self.server.desk
        identity, scope = query.get('id', ''), query_path(query, 'scope', '.')
        if path == '/':
            self.reply(page(), 'text/html; charset=utf-8')
        elif path in ASSETS:
            kind, contents = asset(path)
            self.reply(contents, kind)
        elif path == '/api/captures':
            self.reply_json(desk.catalog.history(include=query.get('include')))
        elif path == '/api/footprint':
            self.reply_json(desk.inspect(identity, scope))
        elif path == '/api/trace':
            self.reply_json(desk.trace(identity, query_path(query, 'path')))
        elif path == '/api/contrast':
            self.reply_json(desk.contrast(query.get('before', ''), query.get('after', ''), scope))
        elif path == '/api/manifests':
            self.reply_json(desk.catalog.manifests())
        elif path == '/api/reconcile':
            self.reply_json(desk.reconcile(query.get('capture', ''), query.get('manifest', '')))
        elif path == '/api/manifest-evidence':
            self.attachment(desk.catalog.raw_manifest(query.get('id', '')),
                            f'atlas-open-{query.get("id", "")[:12]}.json')
        elif path == '/api/evidence':
            self.attachment(desk.catalog.raw(identity), f'atlas-{identity[:12]}.json')
        elif path == '/api/receipt':
            self.attachment(desk.receipt(identity, scope), f'atlas-scope-{identity[:12]}.json')
        else:
            raise Missing('找不到该页面或操作')

    def post_route(self, path, query):
        desk = self.server.desk
        if path == '/api/captures':
            result = desk.catalog.import_capture(read_document(self))
            self.reply_json(result, 201 if result['created'] else 200)
        elif path == '/api/manifests':
            result = desk.catalog.import_manifest(read_document(self))
            self.reply_json(result, 201 if result['created'] else 200)
        elif path == '/api/demo':
            record(read_document(self), '')
            self.reply_json(load_samples(desk.catalog))
        elif path == '/api/demo-open':
            record(read_document(self), '')
            self.reply_json(load_open_sample(desk.catalog))
        elif path == '/api/reclaim':
            document = record(read_document(self), 'id scopes')
            self.reply_json(desk.plan(document['id'], document['scopes']))
        else:
            raise Missing('找不到该操作')

    def reply_json(self, data, status=200):
        self.reply(encode(data), 'application/json; charset=utf-8', status)

    def attachment(self, contents, name):
        self.reply(contents, 'application/json; charset=utf-8', name=name)

    def reply(self, data, content_type, status=200, name=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; object-src 'none'")
        if name:
            self.send_header('Content-Disposition', f'attachment; filename="{name}"')
        self.end_headers()
        self.wfile.write(data)
