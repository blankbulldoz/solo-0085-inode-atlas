import argparse
import re
import sys
from pathlib import Path

from .catalog import Catalog
from .encoding import MAX_BODY, decode, encode
from .faults import Invalid, Missing
from .httpd import DeskServer
from .scanner import observe
from .service import SpaceDesk


def add_joint_parser(sub):
    joint = sub.add_parser('joint', aliases=['reconcile'],
                           help='联立同一快照的两份分区采集，生成并冻结联合试算单')
    joint.add_argument('--catalog', default='.inode-atlas/captures.sqlite3', help='采集目录数据库')
    joint.add_argument('--snapshot', required=False, help='两份分区共同的快照标识')
    joint.add_argument('--part', action='append', default=[], metavar='采集编号:挂接范围',
                       help='分区采集编号与其在统一快照根下的挂接路径，需给出两份，例如 abc123…:stage')
    joint.add_argument('--left', metavar='采集编号:挂接范围', help='第一份分区（如 stage）')
    joint.add_argument('--right', metavar='采集编号:挂接范围', help='第二份分区（如 hold）')
    joint.add_argument('--get', metavar='联合单编号', help='重开已存档的联合试算单')
    joint.add_argument('--list', action='store_true', help='列出已存档联合试算单')
    return joint


def parser():
    command = argparse.ArgumentParser(description='盘迹 · 文件系统空间工作台')
    sub = command.add_subparsers(dest='command', required=True)
    collect = sub.add_parser('collect', help='采集目录元数据并输出 JSON')
    collect.add_argument('root', metavar='目录')
    collect.add_argument('--source', required=True, help='同一个采集来源使用固定标识')
    collect.add_argument('--snapshot', default=None, help='本次采集所属只读快照的共同标识')
    collect.add_argument('--limit', type=int, default=20000, help='最多观察的条目')
    collect.add_argument('--depth', type=int, default=96, help='最多下降的目录层数')
    serve = sub.add_parser('serve', help='运行本机工作台')
    serve.add_argument('--port', type=int, default=8768, help='本机端口')
    serve.add_argument('--catalog', default='.inode-atlas/captures.sqlite3', help='采集目录数据库')
    ingest = sub.add_parser('ingest', help='从文件导入采集')
    ingest.add_argument('file', metavar='证据文件')
    ingest.add_argument('--catalog', default='.inode-atlas/captures.sqlite3', help='采集目录数据库')
    add_joint_parser(sub)
    return command


def parse_part_spec(spec):
    if not isinstance(spec, str) or ':' not in spec:
        raise Invalid('分区参数须为「采集编号:挂接范围」或「证据文件路径:挂接范围」形式')
    reference, mount = spec.split(':', 1)
    if not reference or not mount:
        raise Invalid('分区参数须为「采集编号:挂接范围」或「证据文件路径:挂接范围」形式')
    if re.fullmatch(r'[0-9a-f]{64}', reference):
        return {'id': reference, 'mount': mount}
    evidence = Path(reference)
    if evidence.is_file():
        return {'document': decode(evidence.read_bytes()[:MAX_BODY + 1]), 'mount': mount}
    raise Invalid(f'分区采集编号无效或证据文件不存在：{reference}')


def run_joint(args):
    catalog = Catalog(args.catalog)
    if args.list:
        print(encode(catalog.joint_history()).decode())
        return 0
    if args.get:
        print(encode(catalog.joint_read(args.get)).decode())
        return 0
    if not args.snapshot:
        raise Invalid('生成联合试算须用 --snapshot 声明两份分区共同的快照标识')
    specs = list(args.part)
    if args.left:
        specs.append(args.left)
    if args.right:
        specs.append(args.right)
    parts = [parse_part_spec(spec) for spec in specs]
    if len(parts) != 2:
        raise Invalid('联合试算需要恰好两份分区，可用两个 --part 或 --left/--right 指定')
    report, _receipt = SpaceDesk(catalog).joint_create(
        {'snapshot': args.snapshot, 'parts': parts})
    print(encode(report).decode())
    return 0


def run(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == 'collect':
            capture = observe(args.root, args.source, args.limit, args.depth, args.snapshot)
            print(capture.wire().decode())
        elif args.command == 'ingest':
            with open(args.file, 'rb') as evidence:
                document = decode(evidence.read(MAX_BODY + 1))
            print(encode(Catalog(args.catalog).import_capture(document)).decode())
        elif args.command in ('joint', 'reconcile'):
            return run_joint(args)
        else:
            with DeskServer(args.port, SpaceDesk(Catalog(args.catalog))) as server:
                print(f'盘迹已启动 · http://127.0.0.1:{server.server_port}', flush=True)
                server.serve_forever()
    except (Invalid, Missing, OSError, ValueError, OverflowError) as error:
        print(f'无法完成操作：{error}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    return 0
