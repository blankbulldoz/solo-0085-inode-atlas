from .scope import contains, parent


def directory_list(inventory):
    return [entry.path for entry in inventory.paths.values()
            if entry.kind == 'directory' and entry.dev == inventory.capture.device]


def file_list(inventory, root):
    return [entry.path for entry in inventory.paths.values()
            if entry.kind == 'file' and entry.dev == inventory.capture.device and parent(entry.path) == root]


def path_facts(inventory, root):
    return {path: entry for path, entry in inventory.paths.items() if contains(root, path)}
