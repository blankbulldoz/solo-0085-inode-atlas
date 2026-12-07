from dataclasses import dataclass

from .faults import Invalid
from .fields import record
from .scope import contains, path_key

CODES = {'device_boundary', 'unreadable', 'changed', 'depth_limit', 'entry_limit', 'path_limit', 'directory_alias'}


@dataclass(frozen=True, order=True, slots=True)
class Gap:
    path: str
    code: str

    @property
    def blocking(self):
        return self.code != 'device_boundary'


def parse_gap(raw):
    raw = record(raw, 'path code')
    if not isinstance(raw['code'], str) or raw['code'] not in CODES:
        raise Invalid('未知采集缺口')
    return Gap(path_key(raw['path']), raw['code'])


def intersects(gap, roots):
    return any(contains(root, gap.path) or contains(gap.path, root) for root in roots)


def covering(gaps, roots):
    return tuple(gap for gap in gaps if intersects(gap, roots))


def partial(gaps):
    return any(gap.blocking for gap in gaps)
