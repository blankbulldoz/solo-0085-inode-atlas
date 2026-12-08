import argparse
import sys

from .acceptance import acceptance, vault_from_catalog, vault_from_file
from .catalog import Catalog
from .encoding import MAX_BODY, decode, encode
from .faults import Invalid, Missing
from .httpd import DeskServer
from .scanner import observe
from .service import SpaceDesk


def parser():
    command = argparse.ArgumentParser(description='盘迹 · 文件系统空间工作台')
    sub = command.add_subparsers(dest='command', required=True)
    collect = sub.add_parser('collect', help='采集目录元数据并输出 JSON')
    collect.add_argument('root', metavar='目录')
    collect.add_argument('--source', required=True, help='同一个采集来源使用固定标识')
    collect.add_argument('--limit', type=int, default=20000, help='最多观察的条目')
    collect.add_argument('--depth', type=int, default=96, help='最多下降的目录层数')
    serve = sub.add_parser('serve', help='运行本机工作台')
    serve.add_argument('--port', type=int, default=8768, help='本机端口')
    serve.add_argument('--catalog', default='.inode-atlas/captures.sqlite3', help='采集目录数据库')
    ingest = sub.add_parser('ingest', help='从文件导入采集')
    ingest.add_argument('file', metavar='证据文件')
    ingest.add_argument('--catalog', default='.inode-atlas/captures.sqlite3', help='采集目录数据库')
    accept = sub.add_parser('accept', help='按相对名字验收两份归档副本的共享关系')
    accept.add_argument('left', metavar='左侧采集')
    accept.add_argument('right', metavar='右侧采集')
    accept.add_argument('--catalog', help='参数按采集编号解释时使用的采集目录数据库')
    return command


def _vault(argument, catalog):
    if catalog is not None:
        return vault_from_catalog(catalog, argument)
    return vault_from_file(argument)


def run(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == 'collect':
            capture = observe(args.root, args.source, args.limit, args.depth)
            print(capture.wire().decode())
        elif args.command == 'ingest':
            with open(args.file, 'rb') as evidence:
                document = decode(evidence.read(MAX_BODY + 1))
            print(encode(Catalog(args.catalog).import_capture(document)).decode())
        elif args.command == 'accept':
            catalog = Catalog(args.catalog) if args.catalog else None
            verdict = acceptance(_vault(args.left, catalog), _vault(args.right, catalog))
            print(encode(verdict).decode())
        else:
            with DeskServer(args.port, SpaceDesk(Catalog(args.catalog))) as server:
                print(f'盘迹已启动 · http://127.0.0.1:{server.server_port}', flush=True)
                server.serve_forever()
    except (Invalid, Missing, OSError, ValueError, OverflowError, RuntimeError) as error:
        print(f'无法完成操作：{error}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    return 0
