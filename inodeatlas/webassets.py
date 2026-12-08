from pathlib import Path

ROOT = Path(__file__).parent / 'web'
ASSETS = {'/ui.css': ('text/css; charset=utf-8', 'static/desk.css'),
          '/desk.js': ('text/javascript; charset=utf-8', 'static/desk.js'),
          '/widgets.js': ('text/javascript; charset=utf-8', 'static/widgets.js'),
          '/link-table.js': ('text/javascript; charset=utf-8', 'static/link-table.js'),
          '/reconcile.js': ('text/javascript; charset=utf-8', 'static/reconcile.js'),
          '/requests.js': ('text/javascript; charset=utf-8', 'static/requests.js')}


def page():
    template = (ROOT / 'pages/desk.html').read_text()
    for panel in ('overview', 'planning', 'comparison', 'reconcile'):
        template = template.replace(f'<!-- {panel} -->', (ROOT / f'pages/{panel}.html').read_text())
    return template.encode()


def asset(url):
    content_type, path = ASSETS[url]
    return content_type, (ROOT / path).read_bytes()
