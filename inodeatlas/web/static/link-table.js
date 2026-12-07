import {bytes, coverageText, node, row, table} from '/widgets.js';

const states = {
  candidate: '符合候选条件', retained: '存在未选中的已知链接', unseen: '仍有未观测链接',
  conflicting: '同一 inode 的观测冲突', partial: '范围存在阻断缺口',
};

export function renderTrace(group) {
  const fragment = document.createDocumentFragment();
  fragment.append(node('p', `设备 ${group.device} / inode ${group.inode} · ${bytes(group.allocated)} · 声明链接 ${group.nlink}`));
  const list = node('ul', undefined, 'path-list');
  list.replaceChildren(...group.paths.map((path) => node('li', path)));
  fragment.append(list);
  if (group.unseen_links !== '0') fragment.append(node('p', `未观测链接 ${group.unseen_links} 个`, 'coverage'));
  if (group.conflict) fragment.append(node('p', '同组元数据不一致', 'coverage warn'));
  return fragment;
}

export function renderPlan(plan) {
  const fragment = document.createDocumentFragment();
  fragment.append(node('p', `候选分配量  ${bytes(plan.bytes.candidate)}`, 'plan-total'));
  fragment.append(node('p', coverageText(plan), plan.partial ? 'coverage warn' : 'coverage'));
  fragment.append(node('p', '结果基于采集中的链接证据。打开引用和共享区段可能影响实际释放。'));
  if (plan.groups.length) {
    fragment.append(table(['已选路径 / 其余已知路径', '分配量', '状态'], plan.groups.map((group) => {
      const paths = node('div', group.selected.join('、'), 'path-list');
      const outside = group.paths.filter((path) => !group.selected.includes(path));
      if (outside.length) paths.append(node('small', `其余：${outside.join('、')}`));
      return row(paths, bytes(group.allocated), states[group.state]);
    })));
  } else {
    fragment.append(node('p', '所选范围内没有已观测普通文件。'));
  }
  return fragment;
}
