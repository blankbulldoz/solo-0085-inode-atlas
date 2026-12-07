from dataclasses import asdict, dataclass

from .coverage import covering, partial
from .reclaim import disposition
from .scope import contains


@dataclass(slots=True)
class Footprint:
    paths: int = 0
    groups: int = 0
    logical: int = 0
    allocated: int = 0
    exclusive: int = 0
    conflicts: int = 0

    def include(self, group, members, incomplete):
        self.paths += len(members)
        self.groups += 1
        self.logical += sum(entry.size for entry in members)
        self.allocated += group.allocated
        self.conflicts += group.conflicting
        if disposition(group, len(members), incomplete) == 'candidate':
            self.exclusive += group.allocated

    def numbers(self):
        return {k: str(v) if k in {'logical', 'allocated', 'exclusive'} else v for k, v in asdict(self).items()}


def tally(inventory, root):
    gaps = covering(inventory.capture.gaps, (root,))
    incomplete = partial(gaps)
    result = Footprint()
    for group in inventory.groups.values():
        members = [entry for entry in group.members if contains(root, entry.path)]
        if members:
            result.include(group, members, incomplete)
    return {'scope': root, **result.numbers(), 'partial': incomplete, 'gaps': list(map(asdict, gaps))}
