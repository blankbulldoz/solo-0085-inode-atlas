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

from .cabinet import (BUDGET_RATIO, SWITCH_COUNT, cabinet_attribution_document,
                      cabinet_load_document, cabinet_partition_document)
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
    yield 'cabinet', cabinet_checks(server)


def raw_json(server, path, query):
    code, data = exchange(server, path, query=query)
    expect(code == 200, f'{path} {query} 返回 {code}：{data[:200]!r}')
    return len(data), json.loads(data)


def assert_same_metrics(full_footprint, light, scope):
    for key in ('scope', 'paths', 'groups', 'logical', 'allocated', 'exclusive', 'conflicts', 'partial'):
        expect(light[key] == full_footprint[key],
               f'{scope} 的轻量摘要 {key}={light.get(key)!r} 与完整详情 {full_footprint.get(key)!r} 不一致')
    expect([(gap['path'], gap['code']) for gap in light['gaps']]
           == [(gap['path'], gap['code']) for gap in full_footprint['gaps']],
           f'{scope} 的缺口集合与完整详情不一致')
    expect(light['footprint'] == full_footprint, f'{scope} 的嵌套 footprint 必须与完整详情同形同源')


def cabinet_checks(server):
    # 1) 负载：32 个直属机柜目录，每目录 128 本名文件 + 128 邻目录链接名。
    load = cabinet_load_document()
    expect(len(load['entries']) == 1 + 32 + 32 * 256, '机柜负载条目数应为 8225')
    load_receipt = request(server, '/api/captures', body=load, status=201)
    load_id = load_receipt['id']
    expect(request(server, '/api/captures', body=load)['created'] is False, '机柜负载重复导入须幂等')

    full_bytes = light_bytes = 0
    switch_scopes = [f'cabinet-{i:02d}' for i in range(1, SWITCH_COUNT + 1)]
    for scope in switch_scopes:
        full_len, full = raw_json(server, '/api/footprint', {'id': load_id, 'scope': scope})
        light_len, light = raw_json(server, '/api/cabinet', {'id': load_id, 'scope': scope})
        full_bytes += full_len
        light_bytes += light_len
        assert_same_metrics(full['footprint'], light, scope)
        expect(light['capture']['id'] == load_id and light['jump']['id'] == load_id
               and light['jump']['scope'] == scope and light['jump']['href'].endswith(f'scope={scope}'),
               f'{scope} 的跳转身份必须携带同一采集与目录')
        expect('files' not in light and 'directories' not in light and 'children' not in light,
               '轻量切换响应不得携带文件明细或整份导航')
    # 别名入口与主入口等价。
    alias_len, alias = raw_json(server, '/api/cabinet-summary',
                                {'id': load_id, 'scope': 'cabinet-01'})
    expect(alias['allocated'] == '1048576' and alias['capture']['id'] == load_id, 'cabinet-summary 别名须可用')

    board_len, board = raw_json(server, '/api/cabinet-board', {'id': load_id})
    board_scopes = [row['scope'] for row in board['cabinets']]
    expect(board['count'] == 32 and board_scopes == [f'cabinet-{i:02d}' for i in range(1, 33)],
           '机柜列表须恰好包含 32 个直属目录且按路径稳定排序')
    expect(board['capture']['id'] == load_id and all(set(row) == {'scope', 'name'} for row in board['cabinets']),
           '机柜列表只含身份与名字，不携带度量明细')

    ratio = light_bytes / full_bytes
    session_ratio = (light_bytes + board_len) / full_bytes
    expect(ratio <= BUDGET_RATIO,
           f'16 次切换轻量累计 {light_bytes}B 超过完整详情 {full_bytes}B 的 20%（实际 {ratio:.3f}）')
    expect(session_ratio <= BUDGET_RATIO,
           f'含机柜列表的切换会话 {light_bytes + board_len}B 超过预算（实际 {session_ratio:.3f}）')

    # 页面与脚本资产须把机柜视图接到生产入口。
    code, html = exchange(server, '/')
    expect(code == 200 and '机柜巡览' in html.decode(), '工作台页面须包含机柜巡览视图')
    code, cabinet_js = exchange(server, '/cabinet.js')
    expect(code == 200 and b'atlas:capture-changed' in cabinet_js and b'AbortController' in cabinet_js,
           'cabinet.js 须具备采集变更事件与在途请求中止守卫')
    code, cabinet_page = exchange(server, '/cabinet')
    expect(code == 200 and '机柜巡览' in cabinet_page.decode(), '/cabinet 须提供同一工作台入口')

    # 2) 归属核验场景：前缀近邻兄弟 / 跨目录共享组 / 单目录阻断缺口。
    attr = cabinet_attribution_document()
    attr_id = request(server, '/api/captures', body=attr, status=201)['id']

    def cabinet(id_, scope):
        _, payload = raw_json(server, '/api/cabinet', {'id': id_, 'scope': scope})
        _, full = raw_json(server, '/api/footprint', {'id': id_, 'scope': scope})
        assert_same_metrics(full['footprint'], payload, scope)
        return payload

    pref01 = cabinet(attr_id, 'pref-01')
    pref010 = cabinet(attr_id, 'pref-010')
    pref_backup = cabinet(attr_id, 'pref-01-backup')
    pref02 = cabinet(attr_id, 'pref-02')
    expect((pref01['logical'], pref01['allocated'], pref01['exclusive']) == ('1000', '4096', '4096'),
           'pref-01 只能按分段精确归属自身文件，不得吞入前缀近邻')
    expect((pref010['logical'], pref010['allocated'], pref010['exclusive']) == ('10000', '8192', '8192'),
           'pref-010 是独立兄弟目录')
    expect((pref_backup['logical'], pref_backup['allocated'], pref_backup['exclusive'])
           == ('100000', '65536', '65536'), 'pref-01-backup 是独立兄弟目录')
    expect((pref02['logical'], pref02['allocated'], pref02['exclusive']) == ('2000', '4096', '4096'),
           'pref-02 是独立兄弟目录')

    share_a = cabinet(attr_id, 'share-a')
    share_b = cabinet(attr_id, 'share-b')
    expect(share_a['allocated'] == '10485760' and share_a['logical'] == '5000000'
           and share_a['exclusive'] == '0' and not share_a['partial'],
           '跨目录共享组在单目录视图中按 inode 去重计一次分配，其余名字在邻目录故排他为 0')
    expect(share_b['allocated'] == '10485760' and share_b['exclusive'] == '0',
           '共享组另一目录的归属数字须一致且不重复放大')
    trace = request(server, '/api/trace', query={'id': attr_id, 'path': 'share-a/Shared.bin'})
    expect(set(trace['paths']) == {'share-a/Shared.bin', 'share-b/Shared-copy.bin'}
           and trace['unseen_links'] == '0' and trace['conflict'] is False,
           '链接追踪须列出跨目录共享组的全部已知名字')
    joint = request(server, '/api/reclaim', body={'id': attr_id, 'scopes': ['share-a', 'share-b']})
    lone = request(server, '/api/reclaim', body={'id': attr_id, 'scopes': ['share-a']})
    expect(joint['bytes']['candidate'] == '10485760', '联合选中两个共享目录才解锁整组排他量')
    expect(lone['bytes']['retained'] == '10485760' and lone['bytes']['candidate'] == '0',
           '只选一个目录时共享组须归为保留原因')

    solo = cabinet(attr_id, 'solo-ok')
    expect(solo['exclusive'] == '2048' and not solo['partial'], '组内名字齐全的自洽目录应有排他量')

    gap_only = cabinet(attr_id, 'gap-only')
    expect(gap_only['partial'] is True and len(gap_only['gaps']) == 1
           and gap_only['gaps'][0]['path'] == 'gap-only' and gap_only['gaps'][0]['code'] == 'unreadable',
           '阻断缺口必须归属到 gap-only 自身')
    gapped_files = cabinet(attr_id, 'gapped-with-files')
    expect(gapped_files['partial'] is True
           and any(g['path'] == 'gapped-with-files/deep' and g['code'] == 'depth_limit'
                   for g in gapped_files['gaps'])
           and gapped_files['allocated'] == '4096' and gapped_files['exclusive'] == '0',
           '目录内深度缺口须随该目录呈现，分配仍可见而排他被阻断')
    clean = cabinet(attr_id, 'gapped-clean')
    expect(clean['partial'] is False and clean['gaps'] == [] and clean['exclusive'] == '8192',
           '无缺口的兄弟目录不得被其他目录的缺口牵连')
    # 显式确认所有干净目录的缺口列表为空（上面已逐个取过，这里再做集合断言）。
    for scope in ('pref-01', 'pref-010', 'pref-01-backup', 'pref-02', 'share-a', 'share-b', 'solo-ok', 'gapped-clean'):
        _, payload = raw_json(server, '/api/cabinet', {'id': attr_id, 'scope': scope})
        expect(payload['gaps'] == [] and payload['partial'] is False, f'{scope} 不应出现别家缺口')

    # 3) 两个不同分区（不同采集/设备/源/根）下的同名子目录。
    part_a = cabinet_partition_document('a', 9101, 1111, 8)
    part_b = cabinet_partition_document('b', 9102, 22222, 64)
    id_a = request(server, '/api/captures', body=part_a, status=201)['id']
    id_b = request(server, '/api/captures', body=part_b, status=201)['id']
    view_a = cabinet(id_a, 'same-cab')
    view_b = cabinet(id_b, 'same-cab')
    expect(view_a['capture']['id'] == id_a and view_b['capture']['id'] == id_b,
           '同名目录在不同分区采集下必须回显各自采集编号')
    expect(view_a['capture']['device'] == '9101' and view_b['capture']['device'] == '9102',
           '同名目录的设备归属必须不同')
    expect((view_a['logical'], view_a['allocated']) == ('1111', '4096')
           and (view_b['logical'], view_b['allocated']) == ('22222', '32768'),
           '同名目录的度量必须各自归属，不得串号')
    board_a = raw_json(server, '/api/cabinet-board', {'id': id_a})[1]
    board_b = raw_json(server, '/api/cabinet-board', {'id': id_b})[1]
    expect([c['scope'] for c in board_a['cabinets']] == ['same-cab']
           and board_a['capture']['id'] == id_a
           and [c['scope'] for c in board_b['cabinets']] == ['same-cab']
           and board_b['capture']['id'] == id_b, '两个分区的机柜列表须各自指向自己的采集')

    # 4) 并发：切换请求与新采集导入同时发生，每个响应的身份都必须自洽。
    part_c = cabinet_partition_document('c', 9103, 3333, 16)
    imported = {}
    identity_errors = []
    burst = []
    attr_scopes = ['pref-01', 'pref-010', 'pref-01-backup', 'pref-02', 'share-a', 'share-b',
                   'solo-ok', 'gap-only', 'gapped-with-files', 'gapped-clean']

    def switch_once(index, cid, scope):
        try:
            code, data = exchange(server, '/api/cabinet', query={'id': cid, 'scope': scope})
            if code != 200:
                identity_errors.append(f'HTTP {code} for {cid[:8]} {scope}: {data[:120]!r}')
                return
            payload = json.loads(data)
            if payload.get('capture', {}).get('id') != cid or payload.get('scope') != scope:
                identity_errors.append(f'身份串号：请求 {cid[:8]}/{scope}，响应 {payload.get("capture", {}).get("id", "")[:8]}/{payload.get("scope")}')
            burst.append((cid, scope, payload['allocated']))
        except Exception as error:  # noqa: BLE001 - 核验需要收集全部并发错误
            identity_errors.append(repr(error))

    threads = []
    for index in range(48):
        if index % 2 == 0:
            cid, scope = load_id, switch_scopes[index % SWITCH_COUNT]
        else:
            cid, scope = attr_id, attr_scopes[index % len(attr_scopes)]
        threads.append(Thread(target=switch_once, args=(index, cid, scope)))

    def import_concurrent():
        receipt = request(server, '/api/captures', body=part_c, status=201)
        imported['id'] = receipt['id']

    importer = Thread(target=import_concurrent)
    for thread in threads:
        thread.start()
    importer.start()
    importer.join()
    for thread in threads:
        thread.join()
    expect(not identity_errors, '并发切换/导入期间出现身份或请求错误：' + '；'.join(identity_errors[:5]))
    expect(len(burst) == 48, f'并发切换应全部得到响应，实际 {len(burst)}')
    expect(imported.get('id'), '并发导入的新采集须登记成功')
    view_c = cabinet(imported['id'], 'same-cab')
    expect(view_c['capture']['device'] == '9103' and view_c['allocated'] == '8192',
           '并发导入完成后，新采集的同名目录视图必须属于新采集')
    # 旧采集在新采集导入后仍可按原编号取到完全一致的摘要。
    again = cabinet(load_id, 'cabinet-07')
    expect(again['allocated'] == '1048576' and again['capture']['id'] == load_id,
           '导入新采集不得改变或遮蔽既有采集')

    return {'switches': SWITCH_COUNT, 'cabinets': 32, 'load_entries': len(load['entries']),
            'full_bytes': full_bytes, 'light_bytes': light_bytes, 'board_bytes': board_len,
            'ratio': round(ratio, 4), 'session_ratio': round(session_ratio, 4),
            'budget_ratio': BUDGET_RATIO, 'aliases': True, 'scenario_checks': True,
            'partition_captures': 3, 'concurrent_switches': len(burst)}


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
