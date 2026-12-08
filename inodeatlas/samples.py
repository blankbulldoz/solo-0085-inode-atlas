from .capture import parse_capture

# 两个合法名字仅在 Unicode 组合方式上不同：预组合 é（U+00E9）与分解形态 e + 组合符（U+0301）。
ACCENT_NFC = 'caf' + chr(0xE9) + '.log'
ACCENT_NFD = 'cafe' + chr(0x301) + '.log'


def item(path, inode, *, kind='file', links=1, size=0, blocks=0, changed=100, device=42):
    return {'path': path, 'kind': kind, 'dev': device, 'ino': inode, 'nlink': links, 'size': size,
            'blocks': blocks, 'mtime_ns': changed, 'ctime_ns': changed}


def sample(day):
    entries = [item(path, number, kind='directory') for number, path in enumerate(
        ('.', 'staging', 'retained', 'retained/week-48', 'scratch', 'scratch/pending',
         'scratch/queue', 'mounted'), start=10)]
    entries[-1]['dev'] = 89
    entries += [item('staging/segment.raw', 70, links=3, size=67_108_864, blocks=32768),
                item('retained/week-48/segment.ref', 70, links=3, size=67_108_864, blocks=32768),
                item('retained/sparse.img', 72, size=536_870_912, blocks=4096),
                item('scratch/index.bin', 73, links=2, size=33_554_432, blocks=65536),
                item('scratch/shortcut', 74, kind='symlink', size=19),
                item('staging/window.dat', 75, size=44_040_192, blocks=86016),
                item('staging/ledger.dat', 78, links=2, size=9_437_184, blocks=18432),
                item('retained/ledger.dat', 78, links=2, size=9_437_184, blocks=18432),
                item('staging/' + ACCENT_NFC, 79, size=1_048_576, blocks=2048),
                item('staging/' + ACCENT_NFD, 80, size=2_097_152, blocks=4096),
                item('scratch/queue/relay.bin', 81, size=4_194_304, blocks=8192)]
    gaps = [{'path': 'mounted', 'code': 'device_boundary'}]
    if day == 6:
        entries += [item('scratch/pending/tail.bin', 76, size=8_388_608, blocks=16384),
                    item('staging/segment.bin', 70, links=3, size=67_108_864, blocks=32768)]
    else:
        entries += [item('retained/segment.ref', 70, links=3, size=67_108_864, blocks=32768),
                    item('staging/incoming.bin', 77, size=25_165_824, blocks=49152)]
        gaps.append({'path': 'scratch/pending', 'code': 'unreadable'})
        gaps.append({'path': 'scratch/queue', 'code': 'changed'})
    return parse_capture({'version': 1, 'source': 'atlas-training-host', 'root': '/srv/atlas-demo', 'device': 42,
                          'started': f'2026-12-{day:02}T02:00:00Z', 'ended': f'2026-12-{day:02}T02:00:30Z',
                          'entries': entries, 'gaps': gaps})


def load_samples(catalog):
    return catalog.publish(sample(6), sample(7))
