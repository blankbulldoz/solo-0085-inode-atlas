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

from .acceptance import SPLIT, MERGED, SingleReadVault, acceptance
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


FILLER_COUNT = 122
FILLER_SIZE = 4096
GROUP_SIZE = 8192
GROUP_BLOCKS = 16


def build_archive_trees(root):
    """两棵临时目录：一组被拆的硬链接、一组合错的独立文件、一组仍共享的名字。"""
    primary, replica = root / 'primary', root / 'replica'
    for tree in (primary, replica):
        (tree / 'split').mkdir(parents=True)
        (tree / 'merged').mkdir()
        (tree / 'shared').mkdir()
        (tree / 'fill').mkdir()
    payload = b'L' * GROUP_SIZE
    (primary / 'split' / 'a.bin').write_bytes(payload)
    os.link(primary / 'split' / 'a.bin', primary / 'split' / 'b.bin')
    (replica / 'split' / 'a.bin').write_bytes(payload)
    (replica / 'split' / 'b.bin').write_bytes(payload)
    (primary / 'merged' / 'x.bin').write_bytes(payload)
    (primary / 'merged' / 'y.bin').write_bytes(payload)
    (replica / 'merged' / 'x.bin').write_bytes(payload)
    os.link(replica / 'merged' / 'x.bin', replica / 'merged' / 'y.bin')
    (primary / 'shared' / 'keep-a.bin').write_bytes(payload)
    os.link(primary / 'shared' / 'keep-a.bin', primary / 'shared' / 'keep-b.bin')
    (replica / 'shared' / 'keep-a.bin').write_bytes(payload)
    os.link(replica / 'shared' / 'keep-a.bin', replica / 'shared' / 'keep-b.bin')
    for index in range(FILLER_COUNT):
        name = f'{index:03d}.dat'
        (primary / 'fill' / name).write_bytes(b'F' * FILLER_SIZE)
        (replica / 'fill' / name).write_bytes(b'F' * FILLER_SIZE)
    return primary, replica


def collect_tree(tree, source, *, device=None):
    document = command_document(
        [sys.executable, '-m', 'inodeatlas', 'collect', str(tree), '--source', source])
    if device is not None:
        document['device'] = device
        for entry in document['entries']:
            if entry['kind'] != 'symlink':
                entry['dev'] = device
    return document


def logical_totals(document):
    return sum(entry['size'] for entry in document['entries'] if entry['kind'] == 'file')


def acceptance_workflow(work):
    """真实临时目录采集两份不同根、不同设备号的副本并验收共享关系。"""
    primary, replica = build_archive_trees(work / 'archive')
    left_doc = collect_tree(primary, 'archive-primary', device=42)
    right_doc = collect_tree(replica, 'archive-replica', device=97)
    expect(len({entry['path'] for entry in left_doc['entries']})
           == len({entry['path'] for entry in right_doc['entries']})
           == FILLER_COUNT + 11, '两份采集的相对名字集合应一致')
    expect(logical_totals(left_doc) == logical_totals(right_doc), '逻辑长度总量必须完全相同')
    paths_a = {entry['path']: entry for entry in left_doc['entries']}
    paths_b = {entry['path']: entry for entry in right_doc['entries']}
    expect(paths_a['split/a.bin']['ino'] == paths_a['split/b.bin']['ino'], '原件中被拆组当前应共享')
    expect(paths_b['split/a.bin']['ino'] != paths_b['split/b.bin']['ino'], '副本中被拆组应已拆开')
    expect(paths_a['merged/x.bin']['ino'] != paths_a['merged/y.bin']['ino'], '原件中合错组当前应独立')
    expect(paths_b['merged/x.bin']['ino'] == paths_b['merged/y.bin']['ino'], '副本中合错组应已合并')
    expect(paths_a['shared/keep-a.bin']['ino'] == paths_a['shared/keep-b.bin']['ino'], '共享组原件应同 inode')
    expect(paths_b['shared/keep-a.bin']['ino'] == paths_b['shared/keep-b.bin']['ino'], '共享组副本应同 inode')
    expect(left_doc['device'] != right_doc['device'], '两份采集须声明不同设备')

    left_path, right_path = work / 'primary.json', work / 'replica.json'
    left_path.write_text(json.dumps(left_doc), encoding='utf-8')
    right_path.write_text(json.dumps(right_doc), encoding='utf-8')
    raw = command_document([sys.executable, '-m', 'inodeatlas', 'accept',
                            str(left_path), str(right_path)])
    check_core_verdict(raw, left_doc, right_doc)
    wire = json.dumps(raw, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode()
    expect(len(wire) <= 8192, f'验收正文须不超过 8 KiB，实际 {len(wire)} 字节')
    yield 'acceptance', {'verdict': raw['verdict'], 'bytes': len(wire),
                         'split': raw['scope']['split_groups'],
                         'merged': raw['scope']['merged_groups'],
                         'delta': raw['allocated_bytes']['delta']}
    return left_doc, right_doc, raw

def check_core_verdict(raw, left_doc, right_doc):
    expect(raw['verdict'] == 'changed', '存在拆组与合错时结论应为 changed')
    expect(raw['logical_bytes']['equal'] and raw['logical_bytes']['left']
           == raw['logical_bytes']['right'], '逻辑总量相同须明确呈现')
    expect(raw['scope']['split_groups'] == 1 and raw['scope']['merged_groups'] == 1,
           '须各识别一组拆开与合并')
    expect(raw['scope']['preserved_groups'] == 1, '仍共享的一组须计入保持')
    anomalies = {row['change']: row for row in raw['sharing_anomalies']}
    expect(anomalies[SPLIT]['names'] == ['split/a.bin', 'split/b.bin'],
          '被拆硬链接须指出具体相对名字')
    expect(anomalies[MERGED]['names'] == ['merged/x.bin', 'merged/y.bin'],
          '合错的独立文件须指出具体相对名字')
    delta = int(raw['allocated_bytes']['delta'])
    sharing = int(raw['allocated_bytes']['from_sharing_changes'])
    other = int(raw['allocated_bytes']['from_other_facts'])
    expect(delta == 0 and sharing == 0 and other == 0,
           '拆组增加与合错减少相抵后总差额应为零，且共享变化与其他事实分别交待')
    split_row = anomalies[SPLIT]
    merged_row = anomalies[MERGED]
    split_delta = row_delta(left_doc, right_doc, split_row['names'])
    merged_delta = row_delta(left_doc, right_doc, merged_row['names'])
    expect(split_delta == GROUP_BLOCKS * 512 and merged_delta == -GROUP_BLOCKS * 512,
           '被拆组应多占一份分配，合错组应释放一份分配')
    expect(not raw['missing_names'] and not raw['kind_swaps']
           and not raw['insufficient_evidence'], '干净副本不应出现缺失或证据不足')


def row_delta(left_doc, right_doc, names):
    """按连通块内名字对应的组分配量，独立复算一次真实分配差额。"""
    from .capture import parse_capture
    from .acceptance import partition, group_allocated

    left, right = parse_capture(left_doc), parse_capture(right_doc)
    left_part, right_part = partition(left, names), partition(right, names)
    before = sum(group_allocated(left, identity) for identity in left_part)
    after = sum(group_allocated(right, identity) for identity in right_part)
    return after - before


def acceptance_evidence_workflow(left_doc, right_doc):
    """缺失、阻断缺口、符号链接互换、设备边界与单读约束的分支。"""
    from .capture import parse_capture

    missing_doc = json.loads(json.dumps(right_doc))
    missing_doc['entries'] = [entry for entry in missing_doc['entries']
                              if entry['path'] != 'fill/007.dat']
    gap_doc = json.loads(json.dumps(right_doc))
    gap_doc['entries'] = [entry for entry in gap_doc['entries']
                          if not entry['path'].startswith('fill/010')]
    gap_doc['gaps'].append({'path': 'fill/010.dat', 'code': 'unreadable'})
    swap_doc = json.loads(json.dumps(right_doc))
    target = next(entry for entry in swap_doc['entries'] if entry['path'] == 'fill/021.dat')
    target['kind'] = 'symlink'
    target['blocks'] = 0
    boundary_doc = json.loads(json.dumps(right_doc))
    outside = next(entry for entry in boundary_doc['entries'] if entry['path'] == 'fill/032.dat')
    outside['dev'] = boundary_doc['device'] + 1
    boundary_doc['gaps'].append({'path': 'fill/032.dat', 'code': 'device_boundary'})

    def run_variant(document):
        return acceptance(SingleReadVault(parse_capture(left_doc)),
                          SingleReadVault(parse_capture(document)))

    missing = run_variant(missing_doc)
    expect(missing['verdict'] == 'incomplete'
           and missing['missing_names'] == [{'path': 'fill/007.dat', 'side': 'left'}],
           '确定缺失的相对名字须单独列出，并标注名字仍出现在哪一侧')
    extra_doc = json.loads(json.dumps(right_doc))
    extra_doc['entries'] = [entry for entry in extra_doc['entries']
                            if entry['path'] != 'fill/008.dat']
    extra = acceptance(SingleReadVault(parse_capture(left_doc)),
                       SingleReadVault(parse_capture(extra_doc)))
    expect(extra['missing_names'] == [{'path': 'fill/008.dat', 'side': 'left'}],
           '两个方向的名字缺失都须能定位')
    right_only_doc = json.loads(json.dumps(left_doc))
    right_only_doc['entries'] = [entry for entry in right_only_doc['entries']
                                 if entry['path'] != 'fill/009.dat']
    right_only = acceptance(SingleReadVault(parse_capture(right_only_doc)),
                            SingleReadVault(parse_capture(right_doc)))
    expect(right_only['missing_names'] == [{'path': 'fill/009.dat', 'side': 'right'}],
           '名字仅在右侧出现时须标注为 right')
    gap = run_variant(gap_doc)
    record = next(row for row in gap['insufficient_evidence'] if row['path'] == 'fill/010.dat')
    expect(record['gaps'] == [{'side': 'right', 'path': 'fill/010.dat', 'code': 'unreadable'}],
           '阻断缺口覆盖的名字须归入证据不足并携带缺口见证')
    expect(gap['verdict'] == 'incomplete' and not any(
        row['path'] == 'fill/010.dat' for row in gap['missing_names']),
           '证据不足不得与确定缺失混报')
    swap = run_variant(swap_doc)
    expect(swap['kind_swaps'] == [{'path': 'fill/021.dat', 'left_kind': 'file',
                                   'right_kind': 'symlink'}],
           '符号链接与普通文件互换须作为确定差异')
    boundary = run_variant(boundary_doc)
    expect(boundary['verdict'] == 'changed' and not boundary['insufficient_evidence']
           and not boundary['kind_swaps'], '设备边界不是阻断缺口，仍可得出确定判断')
    expect(boundary['boundary_names'] == [
        {'path': 'fill/032.dat',
         'gaps': [{'side': 'right', 'path': 'fill/032.dat', 'code': 'device_boundary'}]}],
        '跨设备名字须携带设备边界见证且不进入共享比对')
    expect(boundary['scope']['compared_file_names']
           == gap['scope']['compared_file_names'], '设备边界与阻断缺口都使该名字退出共享比对')

    reused_left = SingleReadVault(parse_capture(left_doc))
    reused_right = SingleReadVault(parse_capture(right_doc))
    acceptance(reused_left, reused_right)
    try:
        reused_left.read()
    except RuntimeError:
        pass
    else:
        raise RuntimeError('单读容器必须拒绝第二次整读')

    preserved_doc = correct_replica_with_renumbered_inodes(right_doc)
    preserved = acceptance(SingleReadVault(parse_capture(left_doc)),
                           SingleReadVault(parse_capture(preserved_doc)))
    groups = preserved['scope']
    block_delta = (groups['left_file_groups']) * 8 * 512
    expect(preserved['verdict'] == 'preserved' and not preserved['sharing_anomalies']
           and groups['preserved_groups'] == 2,
           'inode 重编号但共享关系保持的正确副本须判定为 preserved')
    expect(preserved['logical_bytes']['equal'], '正确副本的逻辑长度总量仍须相等')
    expect(int(preserved['allocated_bytes']['from_sharing_changes']) == 0
           and int(preserved['allocated_bytes']['from_other_facts']) == block_delta
           and int(preserved['allocated_bytes']['delta']) == block_delta,
           '本地块数差异须归入其他事实，与共享关系变化分开交待')
    yield 'acceptance-evidence', {'missing': len(missing['missing_names']),
                                  'insufficient': len(gap['insufficient_evidence']),
                                  'swaps': len(swap['kind_swaps']),
                                  'boundary_verdict': boundary['verdict'],
                                  'preserved_verdict': preserved['verdict']}


def correct_replica_with_renumbered_inodes(right_doc):
    """把副本恢复成与原件一致的共享拓扑，但全部重排 inode 并增加本地块数。"""
    document = json.loads(json.dumps(right_doc))

    def find(path):
        return next(entry for entry in document['entries'] if entry['path'] == path)

    split_a, split_b = find('split/a.bin'), find('split/b.bin')
    split_b['ino'] = split_a['ino']
    split_a['nlink'] = split_b['nlink'] = 2
    merged_x, merged_y = find('merged/x.bin'), find('merged/y.bin')
    merged_y['ino'] = merged_x['ino'] + 500
    merged_x['nlink'] = merged_y['nlink'] = 1
    keep_a, keep_b = find('shared/keep-a.bin'), find('shared/keep-b.bin')
    keep_b['ino'] = keep_a['ino']
    keep_a['nlink'] = keep_b['nlink'] = 2
    for entry in document['entries']:
        if entry['kind'] == 'file':
            entry['blocks'] += 8
    return document


def run_workflows(work):
    observed, sparse = collect(work / 'observed')
    yield 'collect', {'entries': len(observed['entries']), 'sparse_size': sparse['size'], 'blocks': sparse['blocks']}
    left_doc, right_doc, verdict = yield from acceptance_workflow(work)
    yield from acceptance_evidence_workflow(left_doc, right_doc)
    with DeskServer(0, SpaceDesk(Catalog(work / 'desk.sqlite3'))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield from web_flows(server, observed, work, left_doc, right_doc, verdict)
        finally:
            server.shutdown()
            thread.join()


def web_flows(server, observed, work, left_doc, right_doc, cli_verdict):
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
    yield from acceptance_web_flow(server, left_doc, right_doc, cli_verdict)


def acceptance_web_flow(server, left_doc, right_doc, cli_verdict):
    """通过 HTTP 验收，并演练并行同名副本导入与原身份复算。"""
    left_receipt = request(server, '/api/captures', body=left_doc, status=201)
    right_receipt = request(server, '/api/captures', body=right_doc, status=201)
    left_id, right_id = left_receipt['id'], right_receipt['id']
    expect(left_id != right_id, '不同根不同设备的采集身份必须不同')

    # 协作窗口并行导入另一份同名副本：内容不同则身份不同，且不串换在验身份。
    parallel_doc = json.loads(json.dumps(right_doc))
    parallel_doc['source'] = right_doc['source']
    parallel_root = parallel_doc['root']
    parallel_doc['root'] = parallel_root + '-parallel'
    parallel_receipt = request(server, '/api/captures', body=parallel_doc, status=201)
    expect(parallel_receipt['id'] not in (left_id, right_id), '并行同名副本不得顶替既有采集身份')

    verdict = request(server, '/api/acceptance', body={'left': left_id, 'right': right_id})
    expect(verdict['identities'] == {'left': left_id, 'right': right_id}, '验收结论须绑定原采集身份')
    again = request(server, '/api/acceptance', body={'left': left_id, 'right': right_id})
    expect(verdict == again, '同一对身份重复验收须得到相同判断')
    expect(verdict['verdict'] == cli_verdict['verdict']
           and verdict['sharing_anomalies'] == cli_verdict['sharing_anomalies']
           and verdict['allocated_bytes'] == cli_verdict['allocated_bytes'],
           'HTTP 与命令行入口须得到一致的共享关系结论')
    request(server, '/api/acceptance', body={'left': left_id, 'right': left_id}, status=400)
    request(server, '/api/acceptance', body={'left': left_id, 'right': parallel_receipt['id']}, status=200)
    request(server, '/api/acceptance',
            body={'left': left_id, 'right': '0' * 64}, status=404)
    yield 'acceptance-web', {'verdict': verdict['verdict'],
                             'parallel_identity': parallel_receipt['id'] != right_id,
                             'replay_stable': True}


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
