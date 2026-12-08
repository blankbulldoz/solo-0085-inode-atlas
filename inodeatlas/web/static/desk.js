import {endpoint, request} from '/requests.js';
import {$, bytes, coverageText, exact, measure, node, options, row, table} from '/widgets.js';
import {renderTrace, renderPlan} from '/link-table.js';
import {mountCabinet} from '/cabinet.js';

let captures = [];
let revision = 0;
let scopeRevision = 0;
let traceRevision = 0;
let planRevision = 0;
let contrastRevision = 0;

function notice(text = '') { $('notice').textContent = text; }
function report(error) { notice(error instanceof Error ? error.message : String(error)); }
function label(capture) { return `${capture.source} · ${capture.ended.slice(0, 10)} ${capture.ended.slice(11, 19)} UTC · ${capture.id.slice(0, 7)}`; }

async function refresh(selected, initialScope = '.') {
  captures = await request('/api/captures', selected ? {query: {include: selected}} : {});
  const choices = captures.map((capture) => [capture.id, label(capture)]);
  const activeId = captures.some((capture) => capture.id === selected)
    ? selected
    : ($('active').value || captures[0]?.id);
  options($('active'), choices, activeId);
  options($('before'), choices, choices.at(1)?.[0]);
  options($('after'), choices, activeId);
  $('welcome').hidden = Boolean(captures.length);
  if (captures.length) await openCapture(initialScope);
}

async function openCapture(initialScope = '.') {
  revision++;
  planRevision++;
  $('workspace').hidden = true;
  $('plan-output').replaceChildren();
  $('trace-view').replaceChildren();
  const id = $('active').value;
  // 通知机柜巡览按新采集重建列表；事件携带的 scope 是深链目标（可为根）。
  document.dispatchEvent(new CustomEvent('atlas:capture-changed', {detail: {id, scope: initialScope}}));
  await openScope(initialScope, true);
}

// 机柜摘要里的「切回完整证据」：把全局采集选择与完整目录范围都定位到
// 跳转身份携带的 (id, scope)，并把该身份写入地址栏，保证可分享、可复核。
async function openFullEvidence(id, scope) {
  if ($('active').value !== id) $('active').value = id;
  revision++;
  planRevision++;
  $('workspace').hidden = false;
  await openScope(scope, false);
  history.replaceState(null, '', endpoint('/', {id, scope}));
  $('overview-title')?.scrollIntoView({behavior: 'smooth', block: 'start'});
}

async function openScope(scope, resetPicks = false) {
  const token = ++scopeRevision;
  const current = revision;
  const id = $('active').value;
  const result = await request('/api/footprint', {query: {id, scope}});
  if (token !== scopeRevision || current !== revision) return;
  const capture = captures.find((record) => record.id === id);
  $('origin').textContent = `${capture.root}  ·  设备 ${capture.device}  ·  ${capture.entries} 条观测`;
  options($('scope'), result.directories.map((path) => [path, path === '.' ? '根目录 /' : path]), scope);
  $('export').href = endpoint('/api/evidence', {id});
  $('receipt').href = endpoint('/api/receipt', {id, scope});
  for (const key of ['logical', 'allocated', 'exclusive']) {
    $(key).textContent = bytes(result.footprint[key]);
    $(key).title = exact(result.footprint[key]);
  }
  $('coverage').textContent = coverageText(result.footprint);
  $('coverage').classList.toggle('warn', result.footprint.partial);
  $('children').replaceChildren(...result.children.map((child) => {
    const button = node('button', child.scope, 'text-action');
    button.addEventListener('click', () => openScope(child.scope).catch(report));
    return row(button, measure('span', child.logical), measure('span', child.allocated),
      measure('span', child.exclusive), child.partial ? '部分观测' : '可核查');
  }));
  if (!result.children.length) $('children').append(row('没有同设备子目录', '—', '—', '—', '—'));
  options($('trace-file'), [['', '选择文件'], ...result.files.map((path) => [path, path])]);
  $('trace-file').disabled = result.files.length === 0;
  $('trace-view').replaceChildren();
  traceRevision++;
  if (resetPicks) {
    $('plan-picks').replaceChildren(...result.directories.map((path) => {
      const field = node('label');
      const input = node('input');
      input.type = 'checkbox';
      input.value = path;
      field.append(input, node('span', path === '.' ? '根目录 /' : path));
      return field;
    }));
  }
  $('workspace').hidden = false;
}

$('demo').addEventListener('click', async () => {
  try {
    const receipts = await request('/api/demo', {json: {}});
    await refresh(receipts.at(-1).id);
    notice('两份演示证据已就绪。');
  } catch (error) { report(error); }
});
$('file').addEventListener('change', async () => {
  const file = $('file').files[0];
  if (!file) return;
  try {
    const result = await request('/api/captures', {file});
    await refresh(result.id);
    notice(result.created ? '采集证据已登记。' : '已有相同证据，已定位到原记录。');
  } catch (error) { report(error); }
  finally { $('file').value = ''; }
});
$('active').addEventListener('change', () => openCapture().catch(report));
$('scope').addEventListener('change', () => openScope($('scope').value).catch(report));
$('trace-file').addEventListener('change', async () => {
  const path = $('trace-file').value;
  const token = ++traceRevision;
  const current = revision;
  $('trace-view').replaceChildren();
  if (!path) return;
  try {
    const group = await request('/api/trace', {query: {id: $('active').value, path}});
    if (token === traceRevision && current === revision) $('trace-view').append(renderTrace(group));
  } catch (error) { report(error); }
});
$('plan-picks').addEventListener('change', () => {
  planRevision++;
  $('plan-output').replaceChildren();
});
$('plan-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const token = ++planRevision;
  const scopes = [...$('plan-picks').querySelectorAll('input:checked')].map((input) => input.value);
  $('plan-output').replaceChildren();
  try {
    const result = await request('/api/reclaim', {json: {id: $('active').value, scopes}});
    if (token === planRevision) $('plan-output').replaceChildren(renderPlan(result));
  } catch (error) { if (token === planRevision) report(error); }
});
$('contrast-form').addEventListener('input', () => {
  contrastRevision++;
  $('contrast-output').replaceChildren();
});
$('contrast-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const token = ++contrastRevision;
  $('contrast-output').replaceChildren();
  try {
    const result = await request('/api/contrast', {query: {
      before: $('before').value, after: $('after').value, scope: $('contrast-scope').value,
    }});
    if (token !== contrastRevision) return;
    const change = {added: '新增', removed: '消失', changed: '变化'};
    const description = (label, key) => `${label} ${bytes(result.delta[key])}`;
    const details = [description('逻辑量', 'logical'), description('分配量', 'allocated'), description('排他量', 'exclusive')];
    $('contrast-output').append(node('p', `${result.partial ? '部分观测 · ' : ''}${details.join('　/　')}`, 'coverage'));
    if (result.partial) $('contrast-output').append(node('p', `较早 ${coverageText(result.before)}　/　较晚 ${coverageText(result.after)}`));
    if (result.changes.length) $('contrast-output').append(table(['路径', '观测变化'], result.changes.map((entry) => row(entry.path, change[entry.change]))));
    else $('contrast-output').append(node('p', '没有路径变化。'));
  } catch (error) { if (token === contrastRevision) report(error); }
});

// 深链 /?id=<采集编号>&scope=<目录>：机柜视图的「完整证据」跳转身份。
const deepParams = new URLSearchParams(location.search);
const deepId = deepParams.get('id') || undefined;
const deepScope = deepParams.get('scope') || '.';
mountCabinet({openFullEvidence});
refresh(deepId, deepScope).catch(report);
