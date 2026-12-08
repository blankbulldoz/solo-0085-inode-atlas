import {endpoint, request} from '/requests.js';
import {$, bytes, exact, node, options, row, table} from '/widgets.js';

const matchLabels = {
  generation: '代次标识互证', facts: '事实互证（无代次标识）', identity: '仅设备号/inode 配对', unmatched: '采集无此 inode',
};
const statusLabels = {confirmed: '已确认孤儿', review: '待核'};
const reasonLabels = {
  scan_gap: '扫描漏项', window_apart: '观测窗口错开', inode_reuse: 'inode 可能复用',
};

function reasonChips(group, reasonText) {
  const wrap = node('div', undefined, 'reason-list');
  if (!group.reasons.length) {
    wrap.append(node('span', '证据齐备，分配量计入确认合计', 'chip ok'));
    return wrap;
  }
  for (const code of group.reasons) {
    const chip = node('span', reasonLabels[code] ?? code, 'chip warn');
    chip.title = reasonText[code] ?? code;
    wrap.append(chip);
  }
  return wrap;
}

function holderBlock(group) {
  const lines = group.holders.map((holder) => {
    const text = `${holder.process}（pid ${holder.pid}）· fd ${holder.fds.join('、')} · 观测窗 ${holder.window[0].slice(11, 19)}–${holder.window[1].slice(11, 19)} UTC`;
    return node('li', text);
  });
  const list = node('ul', undefined, 'path-list');
  list.replaceChildren(...lines);
  return list;
}

function renderResult(result) {
  const fragment = document.createDocumentFragment();
  const totals = node('div', undefined, 'metrics');
  totals.replaceChildren(
    metric('确认孤儿分配量（只计一次）', result.bytes.confirmed, false),
    metric('待核分配量（不计入确认）', result.bytes.review, true),
    metric('有名字的打开句柄（已在目录用量）', String(result.named_handles), false, true),
  );
  fragment.append(totals);

  const reasonLine = Object.entries(result.review_reasons)
    .filter(([, count]) => count > 0)
    .map(([code, count]) => `${reasonLabels[code] ?? code} ${count} 组`)
    .join('　/　');
  fragment.append(node('p', reasonLine ? `待核原因：${reasonLine}` : '没有待核组，所有失去名字的引用都有完整证据。',
    reasonLine ? 'coverage warn' : 'coverage'));
  fragment.append(node('p', `采集窗 ${result.scan_window[0].slice(11, 19)}–${result.scan_window[1].slice(11, 19)} UTC　/　清单窗 ${result.manifest_window[0].slice(11, 19)}–${result.manifest_window[1].slice(11, 19)} UTC`,
    'coverage'));

  if (!result.groups.length) {
    fragment.append(node('p', '清单里没有失去名字仍被持有的打开条目。'));
    return fragment;
  }
  const rows = result.groups.map((group) => {
    const identity = node('div', `设备 ${group.device} / inode ${group.inode}`, 'path-list');
    identity.append(node('small', `匹配依据：${matchLabels[group.match] ?? group.match} · ${group.basis}`));
    if (group.scan_paths) identity.append(node('small', `采集仍见名字：${group.scan_paths.join('、')}`));
    if (group.named_paths && group.named_paths.length) {
      identity.append(node('small', `同组仍有名字的句柄：${group.named_paths.join('、')}（不重复计量）`));
    }
    const status = node('span', statusLabels[group.status], group.status === 'confirmed' ? 'chip ok' : 'chip warn');
    const amount = node('span', bytes(group.allocated));
    amount.title = exact(group.allocated);
    return row(identity, holderBlock(group), amount, status, reasonChips(group, result.reason_text));
  });
  fragment.append(table(['孤儿 inode / 匹配依据', '持有者（按分配量排序，先联系靠前的）', '分配量', '结论', '待核原因'], rows));
  return fragment;
}

function metric(label, value, warn, plain) {
  const box = node('div');
  box.append(node('span', label));
  const strong = node('strong', plain ? value : bytes(value));
  if (!plain) strong.title = exact(value);
  if (warn) strong.classList.add('warn-text');
  box.append(strong);
  return box;
}

export async function mountReconcile(getCaptureId) {
  const loadManifests = async (selected) => {
    const manifests = await request('/api/manifests');
    options($('open-manifest'), manifests.map((m) => [m.id, `${m.source} · ${m.ended.slice(0, 10)} · ${m.handles} 条 · ${m.id.slice(0, 7)}`]), selected);
  };
  await loadManifests();

  $('open-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const output = $('open-output');
    output.replaceChildren();
    try {
      const result = await request('/api/reconcile', {
        query: {capture: getCaptureId(), manifest: $('open-manifest').value},
      });
      $('open-export').href = endpoint('/api/manifest-evidence', {id: $('open-manifest').value});
      $('open-export').hidden = false;
      output.replaceChildren(renderResult(result));
    } catch (error) {
      output.append(node('p', error.message, 'coverage warn'));
    }
  });

  $('open-file').addEventListener('change', async () => {
    const file = $('open-file').files[0];
    if (!file) return;
    try {
      const receipt = await request('/api/manifests', {file});
      await loadManifests(receipt.id);
      $('open-output').replaceChildren(node('p', receipt.created ? '打开观测清单已登记，可开始对账。' : '相同清单已存在，已定位到原记录。', 'coverage'));
    } catch (error) {
      $('open-output').replaceChildren(node('p', error.message, 'coverage warn'));
    } finally {
      $('open-file').value = '';
    }
  });

  return loadManifests;
}
