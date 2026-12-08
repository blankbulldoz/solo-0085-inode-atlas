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
from .samples import open_manifest_sample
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


def open_reconcile(server, capture_id, work):
    manifest = open_manifest_sample().document()
    receipt = request(server, '/api/manifests', body=manifest, status=201)
    duplicate = request(server, '/api/manifests', body=manifest)
    expect(duplicate == {**receipt, 'created': False} and len(request(server, '/api/manifests')) == 1,
           '打开观测清单须幂等登记')
    # 畸形清单：时间窗倒挂必须拒绝，且不产生历史。
    broken = {**manifest, 'handles': [{**manifest['handles'][0],
                                       'started': '2026-12-07T09:00:00+00:00',
                                       'ended': '2026-12-07T08:00:00+00:00'}]}
    request(server, '/api/manifests', body=broken, status=400)
    # 来源不一致的清单必须在对账时拒绝。
    foreign = {**manifest, 'source': 'atlas-other-host'}
    foreign_receipt = request(server, '/api/manifests', body=foreign, status=201)
    request(server, '/api/reconcile', query={'capture': capture_id, 'manifest': foreign_receipt['id']}, status=400)

    result = request(server, '/api/reconcile', query={'capture': capture_id, 'manifest': receipt['id']})
    expect(result['named_handles'] == 1, '有名字的打开句柄应定位到目录且不重复计量')
    expect(result['bytes']['confirmed'] == '1048576', '确认孤儿分配量只计一次且取最小观测')
    expect(result['review_reasons']['window_apart'] == 1, '错开的观测窗须保留可追原因')
    expect(result['review_reasons']['inode_reuse'] == 2, '缺代次与事实矛盾须分别标 inode 复用待核')
    confirmed = next(group for group in result['groups'] if group['status'] == 'confirmed')
    expect(len(confirmed['holders']) == 2 and confirmed['holders'][0]['process'] == 'index-worker',
           '同文件多持有者须归并，并按分配量给出联系顺序')
    # 确认量与待核量不重叠：每个孤儿 inode 只出现一次。
    identities = [group['inode'] for group in result['groups']]
    expect(len(identities) == len(set(identities)), '同一 inode 不得重复计量')
    code, exported = exchange(server, '/api/manifest-evidence', query={'id': receipt['id']})
    out = work / 'open.json'
    out.write_bytes(exported)
    roundtrip = command_document([sys.executable, '-m', 'inodeatlas', 'ingest-open', str(out),
                                  '--catalog', str(work / 'receiver.sqlite3')])
    expect(code == 200 and roundtrip['id'] == receipt['id'], '打开清单导出后须在独立工作台恢复同一编号')
    return {'confirmed': result['bytes']['confirmed'], 'review': result['bytes']['review'],
            'reasons': result['review_reasons'], 'groups': len(result['groups'])}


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
    expect(plan['bytes']['candidate'] == '88080384' and lone['bytes']['retained'] == '16777216',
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
    yield 'reconcile', open_reconcile(server, after, work)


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
