export const $ = (id) => document.getElementById(id);

export function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

export function exact(value) {
  return BigInt(value).toLocaleString('zh-CN') + ' 字节';
}

export function bytes(value) {
  const raw = BigInt(value);
  const size = raw < 0n ? -raw : raw;
  const scale = [[1099511627776n, 'TiB'], [1073741824n, 'GiB'], [1048576n, 'MiB'], [1024n, 'KiB']];
  for (const [unit, label] of scale) {
    if (size >= unit) {
      const tenths = (size * 10n + unit / 2n) / unit;
      return `${raw < 0n ? '−' : ''}${tenths / 10n}.${tenths % 10n} ${label}`;
    }
  }
  return exact(raw);
}

export function measure(tag, value) {
  const result = node(tag, bytes(value), 'amount');
  result.title = exact(value);
  return result;
}

export function options(select, choices, selected) {
  select.replaceChildren(...choices.map(([value, label]) => {
    const option = node('option', label);
    option.value = value;
    return option;
  }));
  if (choices.some(([value]) => value === selected)) select.value = selected;
  select.disabled = choices.length === 0;
}

export const gapLabels = {device_boundary: '其他设备已跳过', unreadable: '读取失败', changed: '采集期间变化',
  depth_limit: '达到深度上限', entry_limit: '达到条目上限', path_limit: '路径超过上限', directory_alias: '目录别名未重复采集'};

export function gapLabel(code) {
  return gapLabels[code] ?? code;
}

export function gapBlocking(code) {
  return code !== 'device_boundary';
}

export function coverageText(result) {
  const details = result.gaps.map(({path, code}) => `${path} · ${gapLabel(code)}`);
  return [result.partial ? '部分观测' : '范围内无阻断缺口', ...details].join('  /  ');
}

export function table(headers, rows) {
  const element = node('table');
  const head = node('thead');
  const heading = node('tr');
  for (const value of headers) {
    const column = node('th', value);
    column.scope = 'col';
    heading.append(column);
  }
  head.append(heading);
  element.append(head);
  const body = node('tbody');
  body.replaceChildren(...rows);
  element.append(body);
  const wrapper = node('div', undefined, 'table-scroll');
  wrapper.append(element);
  return wrapper;
}

export function row(...cells) {
  const element = node('tr');
  for (const cell of cells) {
    const column = node('td');
    column.append(cell);
    element.append(column);
  }
  return element;
}
