from collections import defaultdict
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Group:
    members: tuple

    @property
    def identity(self):
        return self.members[0].identity

    @property
    def paths(self):
        return tuple(entry.path for entry in self.members)

    @property
    def allocated(self):
        return min(entry.allocated for entry in self.members)

    @property
    def observed_nlink(self):
        return max(entry.nlink for entry in self.members)

    @property
    def conflicting(self):
        first = self.members[0].file_facts
        return len(self.members) > self.observed_nlink or any(e.file_facts != first for e in self.members[1:])


def build_groups(entries, device):
    groups = defaultdict(list)
    for entry in entries:
        if entry.kind == 'file' and entry.dev == device:
            groups[entry.identity].append(entry)
    return {identity: Group(tuple(entries)) for identity, entries in groups.items()}


def build_book(capture):
    return build_groups(capture.entries, capture.device)


def group_evidence(group):
    return {'device': str(group.identity[0]), 'inode': str(group.identity[1]), 'paths': group.paths,
            'allocated': str(group.allocated), 'nlink': str(group.observed_nlink),
            'unseen_links': str(max(0, group.observed_nlink - len(group.members))), 'conflict': group.conflicting}
