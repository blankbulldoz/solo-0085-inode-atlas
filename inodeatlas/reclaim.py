from dataclasses import asdict

from .coverage import covering, partial
from .inodebook import group_evidence
from .scope import contains


def member_paths(group, roots):
    return tuple(path for path in group.paths if any(contains(root, path) for root in roots))


def disposition(group, selected_count, incomplete):
    if group.conflicting:
        return 'conflicting'
    if selected_count < len(group.members):
        return 'retained'
    if len(group.members) != group.observed_nlink:
        return 'unseen'
    if incomplete:
        return 'partial'
    return 'candidate'


def estimate(inventory, roots):
    gaps = covering(inventory.capture.gaps, roots)
    incomplete = partial(gaps)
    results = []
    totals = {key: 0 for key in ('candidate', 'conflicting', 'retained', 'unseen', 'partial')}
    for group in inventory.groups.values():
        selected = member_paths(group, roots)
        if selected:
            state = disposition(group, len(selected), incomplete)
            totals[state] += group.allocated
            results.append({**group_evidence(group), 'selected': selected, 'state': state})
    return {'roots': roots, 'partial': incomplete, 'gaps': list(map(asdict, gaps)),
            'bytes': {key: str(value) for key, value in totals.items()}, 'groups': results}
