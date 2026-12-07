from .faults import Invalid
from .footprint import tally
from .paths import path_facts


def compare(before, after, scope):
    if before.capture.origin != after.capture.origin:
        raise Invalid('两份采集的来源、根路径和根设备必须相同')
    if before.capture.ended > after.capture.ended:
        raise Invalid('后一份采集的结束时间早于前一份')
    present = [inventory.paths.get(scope) for inventory in (before, after)]
    if not any(entry and entry.kind == 'directory' and entry.dev == before.capture.device for entry in present):
        raise Invalid('比较范围须在至少一份证据中是同设备目录')
    left, right = path_facts(before, scope), path_facts(after, scope)
    ltotal, rtotal = tally(before, scope), tally(after, scope)
    rows = []
    for path in sorted(left.keys() | right.keys()):
        old, new = left.get(path), right.get(path)
        if old != new:
            change = 'added' if old is None else 'removed' if new is None else 'changed'
            rows.append({'path': path, 'change': change, 'before': old.kind if old else None,
                         'after': new.kind if new else None})
    return {'scope': scope, 'before': ltotal, 'after': rtotal, 'changes': rows,
            'partial': ltotal['partial'] or rtotal['partial'],
            'delta': {key: str(int(rtotal[key]) - int(ltotal[key])) for key in ('logical', 'allocated', 'exclusive')}}
