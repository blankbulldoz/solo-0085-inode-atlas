"""在临时目录演练工作台公开入口，输出可复核的证据摘要。"""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .catalog import Catalog
from .httpd import DeskServer
from .service import SpaceDesk


def exchange(server, path, *, query=None, body=None):
    if query:
        path += '?' + urlencode(query)
    url = f'http://127.0.0.1:{server.server_port}{path}'
    contents = None if body is None else json.dumps(body).encode()
    request = Request(url, data=contents, headers={'Content-Type': 'application/json'} if contents else {})
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except HTTPError as error:
        with error:
            return error.code, error.read()


def request(server, path, *, status=200, **kwargs):
    code, data = exchange(server, path, **kwargs)
    if code != status:
        raise RuntimeError(f'{path} 返回 {code}，预期 {status}：{data!r}')
    return json.loads(data)


def expect(condition, description):
    if not condition:
        raise RuntimeError(description)


def command_document(command):
    return json.loads(subprocess.run(command, capture_output=True, check=True).stdout)


def collect(root):
    left, right = root / 'east', root / 'west'
    left.mkdir(parents=True)
    right.mkdir()
    (left / 'segment').write_bytes(b'A' * 8192)
    os.link(left / 'segment', right / 'reference')
    (left / 'shortcut').symlink_to(right, target_is_directory=True)
    with (right / 'sparse').open('wb') as file:
        file.seek(1024 * 1024)
        file.write(b'.')
    cmd = [sys.executable, '-m', 'inodeatlas', 'collect', str(root), '--source', 'atlas-local']
    observed = command_document(cmd)
    clipped = command_document(cmd + ['--depth', '0'])
    paths = {entry['path']: entry for entry in observed['entries']}
    expect(paths['east/segment']['ino'] == paths['west/reference']['ino'], '硬链接身份应相同')
    expect(paths['east/shortcut']['kind'] == 'symlink' and len(paths) == 7, '符号链接不得进入遍历')
    expect(paths['west/sparse']['size'] == 1_048_577, '稀疏文件逻辑长度须保留')
    expect(clipped['gaps'] == [{'path': '.', 'code': 'depth_limit'}], '深度上限须留下根缺口')
    return observed, paths['west/sparse']


def run_workflows(work):
    observed, sparse = collect(work / 'observed')
    yield 'collect', {'entries': len(observed['entries']), 'sparse_size': sparse['size'], 'blocks': sparse['blocks']}
    with DeskServer(0, SpaceDesk(Catalog(work / 'desk.sqlite3'))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield from web_flows(server, observed, work)
        finally:
            server.shutdown()
            thread.join()


def web_flows(server, observed, work):
    receipt = request(server, '/api/captures', body=observed, status=201)
    duplicate = request(server, '/api/captures', body=observed)
    broken = {**observed, 'entries': observed['entries'][1:]}
    request(server, '/api/captures', body=broken, status=400)
    history = request(server, '/api/captures')
    expect(duplicate == {**receipt, 'created': False} and len(history) == 1, '应幂等拒绝无效证据')
    yield 'import', {'history': len(history), 'duplicate': duplicate['created']}
    demos = request(server, '/api/demo', body={})
    code, html = exchange(server, '/')
    expect(code == 200 and '目录用量' in html.decode() and len(demos) == 2, '演示须与 HTML 工作台相连')
    expect(all(not row['created'] for row in request(server, '/api/demo', body={})), '演示装载必须幂等')
    yield 'demo', {'captures': len(demos), 'html': len(html)}
    before, after = (row['id'] for row in demos)
    result = request(server, '/api/footprint', query={'id': after})
    total = result['footprint']
    expect(total['partial'] and total['exclusive'] == '0' and int(total['logical']) > int(total['allocated']),
           '逻辑量、分配量及部分观测需体现不同口径')
    request(server, '/api/footprint', query={'id': after, 'scope': 'mounted'}, status=400)
    yield 'browse', total
    ranking = [row['scope'] for row in result['children']]
    expect(ranking == ['staging', 'retained', 'scratch'], '按排他量排序并限制同设备子目录')
    yield 'rank', {'scopes': ranking}
    trace = request(server, '/api/trace', query={'id': after, 'path': 'scratch/index.bin'})
    request(server, '/api/trace', query={'id': after, 'path': 'scratch/shortcut'}, status=400)
    expect(trace['unseen_links'] == '1', '未观测的根外链接必须保留')
    yield 'trace', trace
    plan = request(server, '/api/reclaim', body={'id': after, 'scopes': ['staging', 'retained', 'retained/week-48']})
    lone = request(server, '/api/reclaim', body={'id': after, 'scopes': ['staging']})
    expect(plan['bytes']['candidate'] == '100663296' and lone['bytes']['retained'] == '26214400',
           '联合选择须识别跨目录的最后一组链接')
    expect(len(plan['roots']) == 2, '重叠范围须归并')
    yield 'plan', plan['bytes']
    drift = request(server, '/api/contrast', query={'before': before, 'after': after})
    request(server, '/api/contrast', query={'before': receipt['id'], 'after': after}, status=400)
    expect(drift['partial'] and drift['delta']['allocated'] == '16777216', '差分须处理不可比较证据和缺口')
    yield 'contrast', {'delta': drift['delta'], 'changes': len(drift['changes'])}
    scope = request(server, '/api/receipt', query={'id': after, 'scope': 'retained'})
    expect(scope['capture_id'] == after and scope['assessment']['bytes']['candidate'] == '2097152', '审阅单须可核对同一采集口径')
    yield 'receipt', {'scope': scope['footprint']['scope'], 'candidate': scope['assessment']['bytes']['candidate']}
    status, raw = exchange(server, '/api/evidence', query={'id': after})
    path = work / 'transfer.json'
    path.write_bytes(raw)
    transfer = command_document([sys.executable, '-m', 'inodeatlas', 'ingest', str(path),
                                 '--catalog', str(work / 'receiver.sqlite3')])
    expect(status == 200 and transfer['id'] == after and transfer['created'], '导出证据须在独立工作台恢复同一编号')
    yield 'transfer', transfer
    yield from pack_flows(server, work, before, after)


def pack_flows(server, work, before, after):
    status, raw_before = exchange(server, '/api/evidence', query={'id': before})
    _, raw_after = exchange(server, '/api/evidence', query={'id': after})
    expect(status == 200, '原始导出正文须可用')
    originals = [json.loads(raw_before), json.loads(raw_after)]
    status, pack = exchange(server, '/api/pack', query={'before': before, 'after': after})
    expect(status == 200, '脱敏对照包须可下载')
    budget = len(raw_before) + len(raw_after) + 1024
    expect(len(pack) <= budget, '脱敏对照包不得比两份原始导出正文累计多 1 KiB')
    document = json.loads(pack)
    expect(document['kind'] == 'atlas-contrast-pack' and len(document['captures']) == 2, '对照包须携带两份采集')
    text = pack.decode()
    sensitive = {doc['source'] for doc in originals} | {doc['root'] for doc in originals}
    sensitive |= {part for doc in originals for entry in doc['entries']
                  for part in entry['path'].split('/') if part != '.'}
    sensitive |= {part for doc in originals for gap in doc['gaps'] for part in gap['path'].split('/') if part != '.'}
    leaked = [word for word in sensitive if json.dumps(word, ensure_ascii=True)[1:-1] in text]
    expect(not leaked, f'对照包不得出现原机器标识、原根路径或原路径组件：{leaked}')
    for aliased, original in zip(document['captures'], originals):
        paths = [entry['path'] for entry in aliased['entries']]
        expect(len(paths) == len(set(paths)) == len(original['entries']), '化名后路径须一一对应且保持可比')
    groups = {}
    for entry in document['captures'][1]['entries']:
        if entry['kind'] == 'file':
            groups.setdefault((entry['dev'], entry['ino']), []).append(entry)
    shared = [entries for entries in groups.values() if len(entries) == 2 and entries[0]['nlink'] == 2
              and len({entry['path'].rpartition('/')[0] for entry in entries}) == 2]
    expect(len(shared) == 1, '对照包须保留跨两目录的共同组')
    common_path = shared[0][0]['path']
    second = document['captures'][1]['entries']
    staging_alias = next(path for path in {entry['path'] for entry in second if entry['kind'] == 'directory'}
                         if sum(1 for entry in second
                                if entry['kind'] == 'file' and entry['path'].rpartition('/')[0] == path) == 6)
    wants = {identity: {'footprint': request(server, '/api/footprint', query={'id': identity})['footprint'],
                        'plan': request(server, '/api/reclaim', body={'id': identity, 'scopes': ['.']})}
             for identity in (before, after)}
    want_drift = request(server, '/api/contrast', query={'before': before, 'after': after})
    want_staging = request(server, '/api/footprint', query={'id': after, 'scope': 'staging'})['footprint']
    with DeskServer(0, SpaceDesk(Catalog(work / 'review.sqlite3'))) as receiver:
        thread = Thread(target=receiver.serve_forever, daemon=True)
        thread.start()
        try:
            first = request(receiver, '/api/captures', body=document, status=201)
            expect(first['created'] and len(first['captures']) == 2
                   and all(row['created'] for row in first['captures']), '空工作台须接收对照包的两份证据')
            again = request(receiver, '/api/captures', body=document)
            expect(not again['created'] and len(request(receiver, '/api/captures')) == 2, '重复接收不得新增证据条目')
            twin = dict(zip((before, after), (row['id'] for row in first['captures'])))
            for original, alias in twin.items():
                want, got = wants[original]['footprint'], request(receiver, '/api/footprint', query={'id': alias})['footprint']
                expect(all(got[key] == want[key] for key in
                           ('paths', 'groups', 'logical', 'allocated', 'exclusive', 'conflicts', 'partial'))
                       and len(got['gaps']) == len(want['gaps']), '接收端复算的范围内逻辑量与覆盖须一致')
                want, got = wants[original]['plan'], request(receiver, '/api/reclaim', body={'id': alias, 'scopes': ['.']})
                expect(got['bytes'] == want['bytes'] and got['partial'] == want['partial']
                       and len(got['groups']) == len(want['groups']), '接收端复算的排他试算须一致')
            got_drift = request(receiver, '/api/contrast', query={'before': twin[before], 'after': twin[after]})
            expect(got_drift['delta'] == want_drift['delta'] and got_drift['partial'] == want_drift['partial']
                   and len(got_drift['changes']) == len(want_drift['changes']), '接收端复算的分配差与路径变化须一致')
            trace = request(receiver, '/api/trace', query={'id': twin[after], 'path': common_path})
            expect(len(trace['paths']) == 2 and trace['unseen_links'] == '0' and not trace['conflict']
                   and trace['allocated'] == '9437184'
                   and len({path.rpartition('/')[0] for path in trace['paths']}) == 2, '共同组须在接收端完整可追')
            got_scope = request(receiver, '/api/footprint', query={'id': twin[after], 'scope': staging_alias})
            expect(len(got_scope['files']) == 6 and len(set(got_scope['files'])) == 6,
                   '两个 Unicode 名字须保持可区分')
            expect(all(got_scope['footprint'][key] == want_staging[key]
                       for key in ('logical', 'allocated', 'exclusive', 'partial')), '子目录口径须一致')
        finally:
            receiver.shutdown()
            thread.join()
    extra = json.loads(raw_after)
    extra['started'], extra['ended'] = '2026-12-08T02:00:00Z', '2026-12-08T02:00:30Z'
    posted = request(server, '/api/captures', body=extra, status=201)
    expect(posted['created'], '同来源的新采集须可登记')
    status, repeat = exchange(server, '/api/pack', query={'before': before, 'after': after})
    expect(status == 200 and repeat == pack, '同来源新采集不得改变已选对照包')
    expect(request(server, '/api/contrast', query={'before': before, 'after': after}) == want_drift,
           '已选原件的对照结果不得更换')
    with DeskServer(0, SpaceDesk(Catalog(work / 'review.sqlite3'))) as restarted:
        thread = Thread(target=restarted.serve_forever, daemon=True)
        thread.start()
        try:
            again = request(restarted, '/api/captures', body=document)
            expect(not again['created'] and len(request(restarted, '/api/captures')) == 2,
                   '接收端重启后重复接收不得新增证据条目')
        finally:
            restarted.shutdown()
            thread.join()
    yield 'pack', {'bytes': len(pack), 'budget': budget, 'captures': len(first['captures'])}


def main(argv):
    selected = argv[0] if argv else 'all'
    emitted = False
    with TemporaryDirectory(prefix='inode-atlas-') as location:
        for name, output in run_workflows(Path(location)):
            if selected in (name, 'all'):
                print(json.dumps({'workflow': name, **output}, ensure_ascii=True))
                emitted = True
            if selected == name:
                return 0
    if not emitted:
        print('未知核验工作流', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
