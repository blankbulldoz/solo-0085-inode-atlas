import {request} from '/requests.js';
import {$, bytes, exact, node, options, row, table} from '/widgets.js';

const BLOCKER_TEXT = {
  snapshot_mismatch: '快照身份不一致：两份分区不属同一快照（例如其中一份换成了同路径的另一快照）',
  coverage_gap: '采集覆盖缺口：深度、条目上限或读取失败使挂接范围内的分支未被完整观测',
  observation_conflict: '观测事实冲突：相同覆盖路径或同一 inode 组的元数据互相矛盾',
  device_mismatch: '挂接设备不一致：跨区硬链接无法在同一卷上归并',
};

const STATE_TEXT = {
  candidate: '符合候选条件',
  retained: '存在未选中的已知链接',
  unseen: '仍有未观测链接',
  conflicting: '同组观测冲突',
  partial: '范围存在阻断缺口',
};

const GAP_TEXT = {
  device_boundary: '其他设备已跳过',
  unreadable: '读取失败',
  changed: '采集期间变化',
  depth_limit: '达到深度上限',
  entry_limit: '达到条目上限',
  path_limit: '路径超过上限',
  directory_alias: '目录别名未重复采集',
};

let records = [];
let current = null;

function notice(text = '') { $('notice').textContent = text; }
function report(error) { notice(error instanceof Error ? error.message : String(error)); }

function captureLabel(capture) {
  const day = capture.ended ? capture.ended.slice(0, 10) : '';
  const time = capture.ended ? capture.ended.slice(11, 19) : '';
  const snap = capture.snapshot ? ` · 快照 ${capture.snapshot}` : '';
  return `${capture.source} · ${day} ${time} UTC · ${capture.id.slice(0, 7)}${snap}`;
}

function evidenceLink(captureId, text) {
  const link = node('a', text ?? captureId.slice(0, 7), 'source-badge');
  link.href = `/api/evidence?id=${encodeURIComponent(captureId)}`;
  link.target = '_blank';
  link.rel = 'noopener';
  link.title = `打开原采集证据 ${captureId}`;
  return link;
}

function blockerCard(blocker) {
  const card = node('div', undefined, `blocker blocker-${blocker.code}`);
  card.append(node('h3', `${blocker.label}（${blocker.code}）`));
  card.append(node('p', blocker.message));
  const details = blocker.details ?? {};
  if (Array.isArray(details.gaps) && details.gaps.length) {
    card.append(table(['统一路径', '缺口', '来源分区'], details.gaps.map((gap) => row(
      node('code', gap.path), GAP_TEXT[gap.code] ?? gap.code,
      `${gap.mount} · ${gap.capture_id.slice(0, 7)}`))));
  }
  if (Array.isArray(details.mismatches) && details.mismatches.length) {
    card.append(table(['分区', '挂接范围', '采集编号', '声明快照', '请求快照'],
      details.mismatches.map((item) => row(
        `#${item.part}`, item.mount,
        evidenceLink(item.capture_id),
        node('code', item.declared_snapshot), node('code', item.requested_snapshot)))));
  }
  if (Array.isArray(details.groups) && details.groups.length) {
    card.append(table(['设备 / inode', '路径', '保守分配'], details.groups.map((group) => row(
      `${group.device} / ${group.inode}`, node('div', group.paths.join('、'), 'path-list'),
      bytes(group.allocated)))));
  }
  if (Array.isArray(details.path_collisions) && details.path_collisions.length) {
    card.append(table(['冲突统一路径', '观测'], details.path_collisions.map((item) => row(
      node('code', item.path),
      node('div', item.observations.map((obs) =>
        `${obs.kind} ino=${obs.inode} blocks=${obs.blocks} nlink=${obs.nlink}`).join(' ｜ '), 'path-list')))));
  }
  if (Array.isArray(details.devices)) {
    card.append(node('p', `根设备号：${details.devices.join(' / ')}`));
  }
  return card;
}

function sourceCard(part) {
  const card = node('div', undefined, 'source-card');
  const head = node('div', undefined, 'source-card-head');
  head.append(node('strong', `分区 ${part.index + 1} · 挂接「${part.mount}」`));
  head.append(evidenceLink(part.capture_id, '原始证据 ↗'));
  card.append(head);
  card.append(node('p', `${part.source} · ${part.root}`));
  card.append(node('p', `设备 ${part.device} · ${part.started.slice(0, 19)} → ${part.ended.slice(11, 19)} UTC · ${part.entries} 条观测 / ${part.gaps} 缺口`));
  card.append(node('p', part.snapshot ? `快照标识：${part.snapshot}` : '快照标识：采集未绑定（格式 1，由请求声明）',
    part.snapshot ? 'snapshot-bound' : 'snapshot-unbound'));
  return card;
}

function groupTable(report) {
  return table(['统一路径（可追原采集）', '分配量（组内去重）', '链接/名数', '状态'],
    report.groups.map((group) => {
      const paths = node('div', undefined, 'path-list joint-paths');
      for (const item of group.path_evidence) {
        const line = node('div', 'joint-path-line');
        line.append(node('code', item.path));
        line.append(document.createTextNode(' '));
        line.append(evidenceLink(item.capture_id, `${item.source}·${item.capture_id.slice(0, 7)}`));
        const local = node('small', `采集内路径 ${item.local_path}`);
        line.append(local);
        paths.append(line);
      }
      const linkCount = node('span', `${group.nlink} / ${group.name_count}`);
      if (group.conflict) linkCount.className = 'warn-text';
      return row(paths, measureCell(group.allocated), linkCount,
        node('span', STATE_TEXT[group.state] ?? group.state, group.conflict ? 'warn-text' : ''));
    }));
}

function measureCell(value) {
  const cell = node('span', bytes(value), 'amount');
  cell.title = exact(value);
  return cell;
}

function renderJoint(report) {
  current = report;
  $('joint-download').href = `/api/joint-receipt?id=${encodeURIComponent(report.id)}`;
  $('joint-download').hidden = false;
  const fragment = document.createDocumentFragment();

  const banner = node('div', undefined, `joint-banner ${report.status}`);
  banner.append(node('strong', report.status === 'complete' ? '联合试算完整 · 可作为联立清理依据' : '证据不足 · 不能给出完整可清理结论'));
  banner.append(node('p', report.conclusion));
  fragment.append(banner);

  if (report.blockers.length) {
    const blockerWrap = node('div', undefined, 'blockers');
    blockerWrap.replaceChildren(...report.blockers.map(blockerCard));
    fragment.append(blockerWrap);
  }
  for (const warning of report.warnings ?? []) {
    fragment.append(node('p', `提示：${warning.message}`, 'coverage'));
  }

  const sources = node('div', undefined, 'joint-sources');
  sources.replaceChildren(...report.parts.map(sourceCard));
  fragment.append(sources);

  const metrics = node('div', undefined, 'metrics joint-metrics');
  const metric = (label, value, title) => {
    const box = node('div');
    box.append(node('span', label));
    const strong = node('strong', value);
    if (title) strong.title = title;
    box.append(strong);
    return box;
  };
  metrics.append(
    metric('联合候选分配量', bytes(report.bytes.candidate), exact(report.bytes.candidate)),
    metric('已观测分配量（去重）', bytes(report.metrics.allocated), exact(report.metrics.allocated)),
    metric('逐路径逻辑量', bytes(report.metrics.logical), exact(report.metrics.logical)),
    metric('跨区链接组', String(report.metrics.cross_zone_groups)),
  );
  fragment.append(metrics);

  const breakdown = node('div', undefined, 'joint-breakdown');
  breakdown.append(node('p', '分类计量（与单采集试算同一口径；阻断时候选不构成完整结论）'));
  breakdown.append(table(['类别', '分配量'], Object.entries(report.bytes).map(([key, value]) =>
    row(STATE_TEXT[key] ?? key, measureCell(value)))));
  fragment.append(breakdown);

  if (report.gaps.length) {
    const gapWrap = node('div', undefined, 'joint-gaps');
    gapWrap.append(node('h3', '相交与边界缺口（已按挂接范围平移）'));
    gapWrap.append(table(['统一路径', '代码', '分区'], report.gaps.map((gap) => row(
      node('code', gap.path), `${gap.code}（${GAP_TEXT[gap.code] ?? gap.code}）`,
      `${gap.mount} · ${gap.capture_id.slice(0, 7)}`))));
    fragment.append(gapWrap);
  }

  fragment.append(node('h3', '受影响 inode 组'));
  fragment.append(groupTable(report));
  fragment.append(node('p', '字节量以两份采集的元数据为准；内核打开引用、文件系统共享区段、保留快照与卷端容量均不在本估计证据范围内。两份原始采集可通过源卡片的「原始证据」独立打开。', 'coverage'));

  $('joint-output').replaceChildren(fragment);
}

async function loadCaptures() {
  const all = await request('/api/captures');
  const choices = all.map((capture) => [capture.id, captureLabel(capture)]);
  options($('joint-c0'), choices, choices[0]?.[0]);
  options($('joint-c1'), choices, choices[1]?.[0] ?? choices[0]?.[0]);
  return all;
}

async function loadRecords(selectId) {
  records = await request('/api/joints');
  const choices = [['', '选择联合单…'], ...records.map((record) => [
    record.id,
    `${record.snapshot} · ${record.status} · ${record.id.slice(0, 7)} · ${record.created.slice(0, 19).replace('T', ' ')}`])];
  options($('joint-records'), choices, selectId ?? '');
}

$('joint-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const snapshot = $('joint-snapshot').value.trim();
  const body = {
    snapshot,
    parts: [
      {id: $('joint-c0').value, mount: $('joint-m0').value.trim()},
      {id: $('joint-c1').value, mount: $('joint-m1').value.trim()},
    ],
  };
  if (!body.parts[0].id || !body.parts[1].id) {
    notice('请先导入两份分区采集并在下拉框中分别选择。');
    return;
  }
  $('joint-output').replaceChildren(node('p', '正在合并已存档证据…', 'coverage'));
  try {
    const report = await request('/api/joint', {json: body});
    renderJoint(report);
    await loadRecords(report.id);
    notice(report.complete ? '联合试算已生成并冻结。' : `联合试算已生成，但证据不足：${report.blocker_codes.join('、')}`);
  } catch (error) {
    $('joint-output').replaceChildren();
    report(error);
  }
});

$('joint-open').addEventListener('click', async () => {
  const id = $('joint-records').value;
  if (!id) return;
  try {
    const report = await request('/api/joint', {query: {id}});
    renderJoint(report);
    notice('已重开冻结的联合单，两个源采集身份可在源卡片中复查。');
  } catch (error) { report(error); }
});

loadCaptures().catch(report);
loadRecords().catch(report);
