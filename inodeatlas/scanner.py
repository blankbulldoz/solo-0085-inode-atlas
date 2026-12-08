import os
from dataclasses import asdict
from pathlib import Path

from .capture import MAX_ENTRIES, parse_capture
from .coverage import Gap
from .directory import fault_code, names, opened, signature
from .encoding import MAX_BODY, encode
from .faults import Invalid
from .fields import integer, now, snapshot_key, source_key
from .observation import from_stat
from .scope import join


def observe(root, source, limit=MAX_ENTRIES, max_depth=96, snapshot=None):
    source_key(source)
    integer(limit, '条目上限', 1, MAX_ENTRIES)
    integer(max_depth, '深度上限', 0, 96)
    if snapshot is not None:
        snapshot = snapshot_key(snapshot)
    root = Path(root).absolute()
    if root.is_symlink():
        raise Invalid('根目录不能是符号链接')
    root = root.resolve(strict=True)
    started = now()
    with opened(root) as descriptor:
        metadata = os.fstat(descriptor)
        scan = Walk(metadata.st_dev, limit, max_depth)
        scan.entries.append(from_stat('.', metadata))
        scan.visit(descriptor, '.', metadata, 0)
    data = {'version': 2 if snapshot is not None else 1, 'source': source, 'root': str(root),
            'device': scan.device, 'started': started, 'ended': now(),
            'entries': list(map(asdict, scan.entries)), 'gaps': list(map(asdict, scan.gaps))}
    if snapshot is not None:
        data['snapshot'] = snapshot
    if len(encode(data)) > MAX_BODY:
        raise Invalid('采集证据过大，请缩小目录范围或降低条目上限')
    return parse_capture(data)


class Walk:
    def __init__(self, device, limit, max_depth):
        self.device, self.max_depth = device, max_depth
        self.seen = set()
        self.entries = []
        self.gaps = set()
        self.remaining = limit - 1

    def visit(self, descriptor, path, expected, depth):
        try:
            before = os.fstat(descriptor)
            if signature(before) != signature(expected):
                self.gaps.add(Gap(path, 'changed'))
                return
            identity = before.st_dev, before.st_ino
            if identity in self.seen:
                self.gaps.add(Gap(path, 'directory_alias'))
                return
            self.seen.add(identity)
            children = names(descriptor)
            if depth == self.max_depth and children:
                self.gaps.add(Gap(path, 'depth_limit'))
                return
            for name in children:
                if not self.remaining:
                    self.gaps.add(Gap(path, 'entry_limit'))
                    break
                self.remaining -= 1
                self.inspect(descriptor, path, name, depth)
            if signature(os.fstat(descriptor)) != signature(before):
                self.gaps.add(Gap(path, 'changed'))
        except OSError as error:
            self.gaps.add(Gap(path, fault_code(error)))

    def inspect(self, descriptor, parent_path, name, depth):
        path = join(parent_path, name)
        if len(path) > 4096:
            self.gaps.add(Gap(parent_path, 'path_limit'))
            return
        try:
            metadata = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            entry = from_stat(path, metadata)
            self.entries.append(entry)
            if entry.dev != self.device:
                self.gaps.add(Gap(path, 'device_boundary'))
            elif entry.kind == 'directory':
                with opened(name, parent_fd=descriptor) as child:
                    self.visit(child, path, metadata, depth + 1)
        except OSError as error:
            self.gaps.add(Gap(path, fault_code(error)))
