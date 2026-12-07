from .faults import Invalid


def path_key(value):
    if not isinstance(value, str) or not value or len(value) > 4096 or '\0' in value:
        raise Invalid('相对路径无效')
    if value != '.' and any(part in {'', '.', '..'} for part in value.split('/')):
        raise Invalid('相对路径包含无效分段')
    return value


def contains(root, child):
    return root == '.' or root == child or child.startswith(root + '/')


def parent(path):
    return path.rpartition('/')[0] or '.'


def join(root, name):
    return name if root == '.' else root + '/' + name


def ancestors(path):
    while path != '.':
        path = parent(path)
        yield path


def normalize(paths):
    return tuple(path for path in sorted(set(paths)) if not any(p in paths for p in ancestors(path)))
