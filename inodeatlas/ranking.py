from collections import defaultdict

from .footprint import Footprint
from .scope import contains, join, parent


def child_under(root, path):
    relative = path if root == '.' else path[len(root) + 1:]
    child, separator, _ = relative.partition('/')
    return join(root, child) if separator else None


def rank_children(inventory, root):
    children = {entry.path: Footprint() for entry in inventory.paths.values()
                if entry.path != root and entry.kind == 'directory'
                and entry.dev == inventory.capture.device and parent(entry.path) == root}
    blocked = set()
    for gap in inventory.capture.gaps:
        if not gap.blocking:
            continue
        if contains(gap.path, root):
            blocked.update(children)
        elif contains(root, gap.path):
            blocked.add(child_under(root, gap.path) or gap.path)
    for group in inventory.groups.values():
        batches = defaultdict(list)
        for entry in group.members:
            if contains(root, entry.path):
                child = child_under(root, entry.path)
                if child in children:
                    batches[child].append(entry)
        for child, entries in batches.items():
            children[child].include(group, entries, child in blocked)
    return [{'scope': path, **total.numbers(), 'partial': path in blocked}
            for path, total in sorted(children.items(), key=lambda row: (-row[1].exclusive, row[0]))]
