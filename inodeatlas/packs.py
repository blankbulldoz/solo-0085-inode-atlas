"""脱敏对照包：同卷两份采集用一致化名交付外部复核。

来源、根目录、设备号、inode 与每个路径组件替换为确定性化名。同一原路径在两份
证据中得到同一化名，Unicode 组合方式不同的名字保持不同化名，组关系和缺口
位置随之平移，接收端在空工作台上即可复算与原工作台一致的口径。
"""

from .capture import parse_capture
from .encoding import encode
from .faults import Invalid
from .fields import record

KIND = 'atlas-contrast-pack'
SOURCE_ALIAS = 'review-pack'
ROOT_ALIAS = '/pack-root'


def token(index):
    return chr(ord('a') + index) if index < 26 else chr(ord('a') + index % 26) + str(index // 26)


def components(captures):
    paths = [entry.path for capture in captures for entry in capture.entries]
    paths += [gap.path for capture in captures for gap in capture.gaps]
    return sorted({part for path in paths for part in path.split('/') if part != '.'})


def mapping(before, after):
    captures = (before, after)
    names = {component: token(index) for index, component in enumerate(components(captures))}
    devices = sorted({capture.device for capture in captures}
                     | {entry.dev for capture in captures for entry in capture.entries})
    identities = sorted({(entry.dev, entry.ino) for capture in captures for entry in capture.entries})
    return (names, {device: index + 1 for index, device in enumerate(devices)},
            {identity: index + 1 for index, identity in enumerate(identities)})


def rename(path, names):
    return '.' if path == '.' else '/'.join(names[part] for part in path.split('/'))


def redact(capture, names, devices, inodes):
    document = {'version': 1, 'source': SOURCE_ALIAS, 'root': ROOT_ALIAS,
                'device': devices[capture.device], 'started': capture.started, 'ended': capture.ended,
                'entries': [{'path': rename(entry.path, names), 'kind': entry.kind,
                             'dev': devices[entry.dev], 'ino': inodes[(entry.dev, entry.ino)],
                             'nlink': entry.nlink, 'size': entry.size, 'blocks': entry.blocks,
                             'mtime_ns': entry.mtime_ns, 'ctime_ns': entry.ctime_ns}
                            for entry in capture.entries],
                'gaps': [{'path': rename(gap.path, names), 'code': gap.code} for gap in capture.gaps]}
    return parse_capture(document)


def check_pair(before, after):
    if before.origin != after.origin:
        raise Invalid('两份采集的来源、根路径和根设备必须相同')
    if before.ended > after.ended:
        raise Invalid('后一份采集的结束时间早于前一份')


def build_pack(before, after):
    check_pair(before, after)
    names, devices, inodes = mapping(before, after)
    pair = [redact(capture, names, devices, inodes).document() for capture in (before, after)]
    return encode({'version': 1, 'kind': KIND, 'captures': pair})


def is_pack(document):
    return isinstance(document, dict) and document.get('kind') == KIND


def parse_pack(document):
    raw = record(document, 'version kind captures')
    if raw['kind'] != KIND or type(raw['version']) is not int or raw['version'] != 1:
        raise Invalid('仅支持格式 1 的脱敏对照包')
    documents = raw['captures']
    if not isinstance(documents, list) or len(documents) != 2:
        raise Invalid('脱敏对照包须携带同卷的两份采集')
    before, after = (parse_capture(item) for item in documents)
    check_pair(before, after)
    return before, after
