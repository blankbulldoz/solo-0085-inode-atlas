from .faults import Invalid
from .inodebook import build_book
from .scope import normalize, path_key


class Inventory:
    def __init__(self, capture):
        self.capture = capture
        self.paths = {entry.path: entry for entry in capture.entries}
        self.groups = build_book(capture)

    def directory(self, raw):
        path = path_key(raw)
        entry = self.paths.get(path)
        if entry is None or entry.kind != 'directory' or entry.dev != self.capture.device:
            raise Invalid('范围必须是采集中的同设备目录')
        return path

    def selection(self, raw):
        if not isinstance(raw, list) or not 1 <= len(raw) <= 128:
            raise Invalid('请选择 1–128 个目录')
        return normalize({self.directory(path) for path in raw})

    def group_at(self, path):
        entry = self.paths.get(path_key(path))
        if entry is None or entry.kind != 'file' or entry.dev != self.capture.device:
            raise Invalid('路径须指向采集中的同设备普通文件')
        return self.groups[entry.identity]
