from .capture import parse_capture
from .handles import parse_manifest


def item(path, inode, *, kind='file', links=1, size=0, blocks=0, changed=100, device=42):
    return {'path': path, 'kind': kind, 'dev': device, 'ino': inode, 'nlink': links, 'size': size,
            'blocks': blocks, 'mtime_ns': changed, 'ctime_ns': changed}


def sample(day):
    entries = [item(path, number, kind='directory') for number, path in enumerate(
        ('.', 'staging', 'retained', 'retained/week-48', 'scratch', 'scratch/pending', 'mounted'), start=10)]
    entries[-1]['dev'] = 89
    entries += [item('staging/segment.raw', 70, links=3, size=67_108_864, blocks=32768),
                item('retained/week-48/segment.ref', 70, links=3, size=67_108_864, blocks=32768),
                item('retained/sparse.img', 72, size=536_870_912, blocks=4096),
                item('scratch/index.bin', 73, links=2, size=33_554_432, blocks=65536),
                item('scratch/shortcut', 74, kind='symlink', size=19),
                item('staging/window.dat', 75, size=44_040_192, blocks=86016)]
    gaps = [{'path': 'mounted', 'code': 'device_boundary'}]
    if day == 6:
        entries += [item('scratch/pending/tail.bin', 76, size=8_388_608, blocks=16384),
                    item('staging/segment.bin', 70, links=3, size=67_108_864, blocks=32768)]
    else:
        entries += [item('retained/segment.ref', 70, links=3, size=67_108_864, blocks=32768),
                    item('staging/incoming.bin', 77, size=25_165_824, blocks=49152)]
        gaps.append({'path': 'scratch/pending', 'code': 'unreadable'})
    return parse_capture({'version': 1, 'source': 'atlas-training-host', 'root': '/srv/atlas-demo', 'device': 42,
                          'started': f'2026-12-{day:02}T02:00:00Z', 'ended': f'2026-12-{day:02}T02:00:30Z',
                          'entries': entries, 'gaps': gaps})


def load_samples(catalog):
    return catalog.publish(sample(6), sample(7))


def handle(process, pid, fd, ino, *, blocks, nlink=0, name=None, generation=None,
           started='2026-12-07T02:00:05+00:00', ended='2026-12-07T02:00:25+00:00', device=42):
    return {'process': process, 'pid': pid, 'fd': fd, 'dev': device, 'ino': ino, 'nlink': nlink,
            'blocks': blocks, 'started': started, 'ended': ended, 'name': name, 'generation': generation}


def open_manifest_sample():
    """与 day=7 采集同源同挂载的打开观测，覆盖确认孤儿、复用待核、窗口错开、有名字持有者。"""
    root = '/srv/atlas-demo'
    handles = [
        # 已确认孤儿：目录中无 ino 80 的名字，时间窗相交，带可靠代次标识，无阻断缺口牵连。
        handle('index-worker', 310, '7', 80, blocks=2048, generation='gen-80-aa01'),
        handle('index-worker', 310, '8', 80, blocks=2048, generation='gen-80-aa01'),
        handle('rotator', 412, '3', 80, blocks=2048, generation='gen-80-aa01'),
        # 复用待核：目录无 ino 81 的名字，但缺少代次标识，无法排除 inode 已被新文件复用。
        handle('cache-sweeper', 528, '4', 81, blocks=1024),
        # 窗口错开：孤儿 ino 82 的观测窗与采集窗不相交。
        handle('nightly-job', 633, '5', 82, blocks=4096, generation='gen-82-bb02',
               started='2026-12-07T03:10:00+00:00', ended='2026-12-07T03:20:00+00:00'),
        # 仍有名字的打开文件：已计入目录用量，对账时不重复计量。
        handle('video-mux', 741, '9', 75, blocks=86016, nlink=1, name=f'{root}/staging/window.dat'),
        # 采集仍见同 inode 名字且块数对不上：疑似 inode 复用，列待核。
        handle('video-mux', 741, '10', 72, blocks=999, nlink=0, name=None),
    ]
    return parse_manifest({'version': 1, 'source': 'atlas-training-host', 'root': root, 'device': 42,
                           'started': '2026-12-07T02:00:00+00:00', 'ended': '2026-12-07T03:20:00+00:00',
                           'handles': handles})


def load_open_sample(catalog):
    return catalog.publish_manifest(open_manifest_sample())
