import posixpath
from dataclasses import asdict, dataclass

from .coverage import Gap, parse_gap
from .encoding import encode, fingerprint
from .faults import Invalid
from .fields import instant, integer, record, source_key
from .observation import Entry, parse_entry
from .topology import validate_tree

MAX_ENTRIES = 20_000


@dataclass(frozen=True, slots=True)
class Capture:
    source: str
    root: str
    device: int
    started: str
    ended: str
    entries: tuple[Entry, ...]
    gaps: tuple[Gap, ...]

    @property
    def origin(self):
        return self.source, self.root, self.device

    def document(self):
        payload = asdict(self)
        payload['version'] = 1
        return payload

    def wire(self):
        return encode(self.document())

    @property
    def identity(self):
        return fingerprint(self.wire())

    def summary(self):
        return {'source': self.source, 'root': self.root, 'device': str(self.device), 'started': self.started,
                'ended': self.ended, 'entries': len(self.entries), 'gaps': len(self.gaps)}


def parse_capture(document):
    raw = record(document, 'version source root device started ended entries gaps')
    if type(raw['version']) is not int or raw['version'] != 1:
        raise Invalid('仅支持格式 1 的采集证据')
    source = source_key(raw['source'])
    root = raw['root']
    if (not isinstance(root, str) or not root.startswith('/') or root.startswith('//')
            or '\0' in root or len(root) > 4096 or root != posixpath.normpath(root)):
        raise Invalid('根路径须为规范的 POSIX 绝对路径')
    device = integer(raw['device'], '根设备号')
    started, ended = instant(raw['started']), instant(raw['ended'])
    if started > ended:
        raise Invalid('采集结束早于开始')
    entries, gaps = raw['entries'], raw['gaps']
    if (not isinstance(entries, list) or not 1 <= len(entries) <= MAX_ENTRIES
            or not isinstance(gaps, list) or len(gaps) > 2 * MAX_ENTRIES):
        raise Invalid('条目或缺口超出采集上限')
    entries = tuple(sorted(map(parse_entry, entries), key=lambda entry: entry.path))
    gaps = tuple(sorted(set(map(parse_gap, gaps))))
    validate_tree(entries, gaps, device)
    return Capture(source, root, device, started, ended, entries, gaps)
