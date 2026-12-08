import posixpath
from dataclasses import asdict, dataclass

from .coverage import Gap, parse_gap
from .encoding import encode, fingerprint
from .faults import Invalid
from .fields import instant, integer, record, snapshot_key, source_key
from .observation import Entry, parse_entry
from .topology import validate_tree

MAX_ENTRIES = 20_000
CAPTURE_VERSION = 1
SNAPSHOT_VERSION = 2


@dataclass(frozen=True, slots=True)
class Capture:
    source: str
    root: str
    device: int
    started: str
    ended: str
    entries: tuple[Entry, ...]
    gaps: tuple[Gap, ...]
    snapshot: str | None = None

    @property
    def origin(self):
        return self.source, self.root, self.device

    def document(self):
        payload = asdict(self)
        if self.snapshot is None:
            payload.pop('snapshot')
            payload['version'] = CAPTURE_VERSION
        else:
            payload['version'] = SNAPSHOT_VERSION
        return payload

    def wire(self):
        return encode(self.document())

    @property
    def identity(self):
        return fingerprint(self.wire())

    def summary(self):
        return {'source': self.source, 'root': self.root, 'device': str(self.device), 'started': self.started,
                'ended': self.ended, 'entries': len(self.entries), 'gaps': len(self.gaps),
                'snapshot': self.snapshot}


def parse_capture(document):
    if not isinstance(document, dict) or type(document.get('version')) is not int:
        raise Invalid('证据字段与声明格式不符')
    if document['version'] == CAPTURE_VERSION:
        raw = record(document, 'version source root device started ended entries gaps')
        snapshot = None
    elif document['version'] == SNAPSHOT_VERSION:
        raw = record(document, 'version source root device started ended entries gaps snapshot')
        snapshot = snapshot_key(raw['snapshot'])
    else:
        raise Invalid('仅支持格式 1 与格式 2 的采集证据')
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
    return Capture(source, root, device, started, ended, entries, gaps, snapshot)
