import {endpoint, request} from '/requests.js';
import {$, bytes, exact, gapBlocking, gapLabel, node} from '/widgets.js';

/*
 * 机柜巡览控制器。
 *
 * 身份规则（与后端回显双重校验）：
 *  - 每次采集切换或目录切换都取单调令牌；
 *  - 新请求会中止上一个仍在途的摘要请求；
 *  - 响应只有在令牌最新、且回显的 capture.id / scope 与当前所选完全一致时才渲染。
 * 因此并发导入新采集、或快速在 A→B→A 之间切换时，屏幕上的指标、缺口和
 * 「完整证据」跳转身份永远属于最后选择的采集与目录。
 */

let boardToken = 0;
let viewToken = 0;
let boardReady = false;
let currentId = null;
let currentScope = null;
let currentCapture = null;
let summaryController = null;
// 每个机柜各自的缺口状态（仅记录已查看过的目录），导轨圆点按目录归属显示。
const railGapStatus = new Map();

function reportError(error) {
  if (error && error.name === 'AbortError') return;
  const coverage = $('cab-coverage');
  coverage.textContent = `机柜摘要加载失败：${error instanceof Error ? error.message : String(error)}`;
  coverage.classList.add('warn');
  $('cab-gaps').replaceChildren();
}

function setMetric(id, value) {
  const element = $(id);
  element.textContent = bytes(value);
  element.title = exact(value);
}

function renderIdentity(capture, scope) {
  const box = $('cabinet-identity');
  box.replaceChildren();
  box.dataset.captureId = capture?.id ?? currentId ?? '';
  box.dataset.scope = scope ?? '';
  if (!capture) {
    box.append(node('span', '正在切换采集…', 'cab-id-chip muted'));
    return;
  }
  const chips = [
    ['采集来源', capture.source],
    ['根目录', capture.root],
    ['根设备', String(capture.device)],
    ['采集编号', capture.id],
    ['当前目录', scope ?? '—'],
  ];
  for (const [label, value] of chips) {
    const chip = node('span', undefined, 'cab-id-chip');
    chip.append(node('b', label), node('code', value));
    box.append(chip);
  }
}

function renderRail(cabinets) {
  const rail = $('cabinet-rail');
  rail.replaceChildren();
  for (const cabinet of cabinets) {
    const button = node('button', undefined, 'cabinet-tab');
    button.type = 'button';
    button.role = 'tab';
    button.dataset.scope = cabinet.scope;
    button.setAttribute('aria-selected', 'false');
    const label = node('span', cabinet.name, 'cab-tab-name');
    const dot = node('span', undefined, 'cab-dot');
    dot.title = '该目录存在相交缺口（查看摘要）';
    dot.hidden = true;
    button.append(label, dot);
    rail.append(button);
  }
  if (!cabinets.length) {
    rail.append(node('p', '该采集根下没有同设备直属目录。', 'cab-rail-empty'));
  }
}

function markRail(scope) {
  for (const button of $('cabinet-rail').querySelectorAll('button.cabinet-tab')) {
    const active = button.dataset.scope === scope;
    button.classList.toggle('active', active);
    button.setAttribute('aria-selected', active ? 'true' : 'false');
    const dot = button.querySelector('.cab-dot');
    if (dot) dot.hidden = !railGapStatus.get(button.dataset.scope);
  }
}

function renderGaps(view) {
  const wrap = $('cab-gaps');
  wrap.replaceChildren();
  if (!view.gaps.length) {
    wrap.append(node('p', '本目录范围内没有相交缺口。', 'cab-gap-ok'));
    return;
  }
  const list = node('ul', undefined, 'cab-gap-list');
  for (const gap of view.gaps) {
    const blocking = gapBlocking(gap.code);
    const item = node('li', undefined, `cab-gap-item ${blocking ? 'blocking' : 'boundary'}`);
    item.append(node('code', gap.path));
    item.append(node('span', gapLabel(gap.code), 'cab-gap-code'));
    item.append(node('span', blocking ? '阻断缺口' : '设备边界（不阻断）',
      blocking ? 'chip warn' : 'chip ok'));
    list.append(item);
  }
  wrap.append(list);
}

function renderView(view) {
  const panel = $('cabinet-panel');
  panel.dataset.captureId = view.capture.id;
  panel.dataset.scope = view.scope;
  renderIdentity(view.capture, view.scope);
  setMetric('cab-logical', view.logical);
  setMetric('cab-allocated', view.allocated);
  setMetric('cab-exclusive', view.exclusive);

  const blockingCount = view.gaps.filter((gap) => gapBlocking(gap.code)).length;
  const coverage = $('cab-coverage');
  coverage.textContent = view.partial
    ? `覆盖结论：部分观测 —— 本目录范围相交 ${blockingCount} 个阻断缺口，排他量按口径暂不累计阻断组。`
    : '覆盖结论：完整可核查 —— 本目录范围无阻断缺口。';
  coverage.classList.toggle('warn', Boolean(view.partial));
  renderGaps(view);

  const note = $('cab-note');
  if (Number(view.conflicts) > 0) {
    note.textContent = `同 inode 组事实冲突 ${view.conflicts} 组，已按组内最小观测分配保守计入已观测分配。`;
    note.className = 'cabinet-note warn-text';
  } else {
    note.textContent = '摘要与「目录用量」完整详情由同一套口径计算；明细与整份导航不在本响应中。';
    note.className = 'cabinet-note';
  }

  const link = $('cabinet-full-link');
  link.href = view.jump.href;
  link.dataset.captureId = view.jump.id;
  link.dataset.scope = view.jump.scope;
  link.hidden = false;
  railGapStatus.set(view.scope, Boolean(view.partial));
  markRail(view.scope);
}

async function loadBoard(id, preferredScope) {
  const token = ++boardToken;
  boardReady = false;
  currentId = id;
  currentScope = null;
  currentCapture = null;
  railGapStatus.clear();
  if (summaryController) {
    summaryController.abort();
    summaryController = null;
  }
  const panel = $('cabinet-panel');
  panel.hidden = false;
  panel.dataset.captureId = id;
  panel.dataset.scope = '';
  renderIdentity({id}, null);
  $('cab-coverage').classList.remove('warn');
  $('cab-coverage').textContent = '正在加载机柜目录列表…';
  $('cab-gaps').replaceChildren();
  for (const metricId of ['cab-logical', 'cab-allocated', 'cab-exclusive']) $(metricId).textContent = '—';
  const link = $('cabinet-full-link');
  link.hidden = true;
  link.href = endpoint('/', {id, scope: '.'});
  link.dataset.captureId = id;
  link.dataset.scope = '.';

  let board;
  try {
    board = await request('/api/cabinet-board', {query: {id}});
  } catch (error) {
    if (token !== boardToken || error.name === 'AbortError') return;
    currentId = null;
    reportError(error);
    return;
  }
  if (token !== boardToken || board.capture?.id !== id) return; // 已有更新的采集选择
  boardReady = true;
  currentCapture = board.capture;
  renderRail(board.cabinets);
  const wanted = board.cabinets.some((cabinet) => cabinet.scope === preferredScope)
    ? preferredScope
    : (board.cabinets[0]?.scope ?? null);
  if (wanted) await selectCabinet(wanted);
  else {
    $('cab-coverage').textContent = '该采集根下没有直属同设备目录。';
  }
}

async function selectCabinet(scope) {
  const id = currentId;
  if (!id || !boardReady) return;
  const token = ++viewToken;
  if (summaryController) summaryController.abort();
  const controller = new AbortController();
  summaryController = controller;
  currentScope = scope;
  $('cabinet-panel').dataset.scope = scope;
  // 选择即刻生效：身份行与跳转链接先指向所选 (采集, 目录)，响应到达后再用回显校验。
  renderIdentity(currentCapture ?? {id}, scope);
  const pendingLink = $('cabinet-full-link');
  pendingLink.href = endpoint('/', {id, scope});
  pendingLink.dataset.captureId = id;
  pendingLink.dataset.scope = scope;
  pendingLink.hidden = false;
  markRail(scope);
  for (const metricId of ['cab-logical', 'cab-allocated', 'cab-exclusive']) $(metricId).textContent = '—';
  const coverage = $('cab-coverage');
  coverage.classList.remove('warn');
  coverage.textContent = `正在切换到 ${scope} …`;
  $('cab-gaps').replaceChildren();

  let view;
  try {
    view = await request('/api/cabinet', {query: {id, scope}, signal: controller.signal});
  } catch (error) {
    if (error.name === 'AbortError' || token !== viewToken) return;
    reportError(error);
    return;
  }
  // 三重身份校验：令牌最新、请求未被中止、响应回显与当前选择完全一致。
  if (token !== viewToken || controller.signal.aborted) return;
  if (!view.capture || view.capture.id !== currentId || view.scope !== currentScope) return;
  renderView(view);
}

export function mountCabinet({openFullEvidence} = {}) {
  document.addEventListener('atlas:capture-changed', (event) => {
    const {id, scope = '.'} = event.detail ?? {};
    if (!id) return;
    loadBoard(id, scope).catch(reportError);
  });

  $('cabinet-rail').addEventListener('click', (event) => {
    const button = event.target.closest?.('button.cabinet-tab[data-scope]');
    if (!button || !$('cabinet-rail').contains(button)) return;
    selectCabinet(button.dataset.scope).catch(reportError);
  });

  $('cabinet-full-link').addEventListener('click', (event) => {
    // 带修饰键的点击保留浏览器原生行为（新标签打开跳转链接）。
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
    event.preventDefault();
    if (currentId && currentScope && typeof openFullEvidence === 'function') {
      openFullEvidence(currentId, currentScope);
    }
  });
}
