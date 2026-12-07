import stat
from dataclasses import dataclass

from .faults import Invalid
from .fields import integer, record
from .scope import path_key

KINDS = {'file', 'directory', 'symlink', 'special'}


@dataclass(frozen=True, slots=True)
class Entry:
    path: str
    kind: str
    dev: int
    ino: int
    nlink: int
    size: int
    blocks: int
    mtime_ns: int
    ctime_ns: int

    @property
    def identity(self):
        return self.dev, self.ino

    @property
    def allocated(self):
        return self.blocks * 512

    @property
    def file_facts(self):
        return self.nlink, self.size, self.blocks, self.mtime_ns, self.ctime_ns


def from_stat(path, result):
    mode = result.st_mode
    kinds = {stat.S_IFDIR: 'directory', stat.S_IFREG: 'file', stat.S_IFLNK: 'symlink'}
    return Entry(path, kinds.get(stat.S_IFMT(mode), 'special'), result.st_dev, result.st_ino,
                 result.st_nlink, result.st_size, result.st_blocks, result.st_mtime_ns, result.st_ctime_ns)


def parse_entry(raw):
    raw = record(raw, 'path kind dev ino nlink size blocks mtime_ns ctime_ns')
    kind = raw['kind']
    if not isinstance(kind, str) or kind not in KINDS:
        raise Invalid('未知目录项类型')
    return Entry(path_key(raw['path']), kind, integer(raw['dev'], '设备号'),
                 integer(raw['ino'], 'inode', 1), integer(raw['nlink'], '链接数', 1),
                 integer(raw['size'], '逻辑大小'), integer(raw['blocks'], '分配块数'),
                 integer(raw['mtime_ns'], '修改时间', -(1 << 63)),
                 integer(raw['ctime_ns'], '状态变更时间', -(1 << 63)))
