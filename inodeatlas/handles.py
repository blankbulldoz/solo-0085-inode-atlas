"""打开文件观测证据：从离线清单（如 /proc/pid/fd 采样）解析的持有者事实。

清单只记录时间窗内的观测：进程实例、文件描述符、设备号、inode、链接数与
分配块数。可靠的文件代次标识可能缺失，因此代次标识是可选字段，对账时缺失
本身要作为待核原因保留，而不是被当成同一文件的充分证据。
"""

import posixpath
from dataclasses import asdict, dataclass

from .encoding import encode, fingerprint
from .faults import Invalid
from .fields import instant, integer, record, source_key

MAX_HANDLES = 20_000
# 已删除（失去名字）的条目在 Linux 上常见的呈现方式；规范化后统一存为 None。
DELETED_MARKS = {'', '(deleted)', ' (deleted)'}


@dataclass(frozen=True, slots=True)
class OpenHandle:
    process: str
    pid: int
    fd: str
    dev: int
    ino: int
    nlink: int
    blocks: int
    started: str
    ended: str
    name: str | None
    generation: str | None

    @property
    def identity(self):
        return self.dev, self.ino

    @property
    def allocated(self):
        return self.blocks * 512

    @property
    def unlinked(self):
        return self.name is None


@dataclass(frozen=True, slots=True)
class OpenManifest:
    source: str
    root: str
    device: int
    started: str
    ended: str
    handles: tuple[OpenHandle, ...]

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
                'ended': self.ended, 'handles': len(self.handles),
                'unlinked': sum(handle.unlinked for handle in self.handles)}


def _label(value, name, limit):
    if not isinstance(value, str) or not value or len(value) > limit or '\0' in value:
        raise Invalid(f'{name}格式无效')
    return value


def _name(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 4096 or '\0' in value:
        raise Invalid('打开条目的名字格式无效')
    if value in DELETED_MARKS:
        return None
    if not value.startswith('/') or value.startswith('//') or value != posixpath.normpath(value):
        raise Invalid('打开条目的名字须为规范绝对路径，或用 null 表示已失去名字')
    return value


def parse_handle(raw):
    raw = record(raw, 'process pid fd dev ino nlink blocks started ended name generation')
    process = _label(raw['process'], '进程实例名', 255)
    pid = integer(raw['pid'], '进程号', 1)
    fd = _label(raw['fd'], '文件描述符', 32)
    dev = integer(raw['dev'], '设备号')
    ino = integer(raw['ino'], 'inode', 1)
    nlink = integer(raw['nlink'], '打开条目链接数', 0)
    blocks = integer(raw['blocks'], '打开条目分配块数', 0)
    started, ended = instant(raw['started']), instant(raw['ended'])
    if started > ended:
        raise Invalid('打开观测的时间窗结束早于开始')
    name = _name(raw['name'])
    generation = _label(raw['generation'], '文件代次标识', 128) if raw['generation'] is not None else None
    return OpenHandle(process, pid, fd, dev, ino, nlink, blocks, started, ended, name, generation)


def parse_manifest(document):
    raw = record(document, 'version source root device started ended handles')
    if type(raw['version']) is not int or raw['version'] != 1:
        raise Invalid('仅支持格式 1 的打开观测清单')
    source = source_key(raw['source'])
    root = raw['root']
    if (not isinstance(root, str) or not root.startswith('/') or root.startswith('//')
            or '\0' in root or len(root) > 4096 or root != posixpath.normpath(root)):
        raise Invalid('挂载根路径须为规范的 POSIX 绝对路径')
    device = integer(raw['device'], '挂载设备号')
    started, ended = instant(raw['started']), instant(raw['ended'])
    if started > ended:
        raise Invalid('清单结束早于开始')
    handles = raw['handles']
    if not isinstance(handles, (list, tuple)) or not 1 <= len(handles) <= MAX_HANDLES:
        raise Invalid('打开观测条目超出清单上限')
    parsed = tuple(sorted(map(parse_handle, handles), key=lambda handle: (handle.identity, handle.pid, handle.fd)))
    for handle in parsed:
        if not (started <= handle.started and handle.ended <= ended):
            raise Invalid('每条打开观测的时间窗必须落在清单时间窗内')
        if handle.dev != device:
            raise Invalid('打开观测的设备号须与挂载设备一致')
    return OpenManifest(source, root, device, started, ended, parsed)
