from .drift import compare
from .exports import scope_receipt
from .footprint import tally
from .index import Inventory
from .inodebook import group_evidence
from .paths import directory_list, file_list
from .ranking import rank_children
from .reclaim import estimate
from .reconcile import reconcile
from .scope import path_key


class SpaceDesk:
    def __init__(self, catalog):
        self.catalog = catalog

    def inventory(self, identity):
        return Inventory(self.catalog.read(identity))

    def inspect(self, identity, scope):
        inv = self.inventory(identity)
        root = inv.directory(scope)
        return {'footprint': tally(inv, root), 'children': rank_children(inv, root),
                'directories': directory_list(inv), 'files': file_list(inv, root)}

    def trace(self, identity, path):
        return group_evidence(self.inventory(identity).group_at(path))

    def plan(self, identity, scopes):
        inv = self.inventory(identity)
        return estimate(inv, inv.selection(scopes))

    def contrast(self, before, after, scope):
        return compare(self.inventory(before), self.inventory(after), path_key(scope))

    def receipt(self, identity, scope):
        inv = self.inventory(identity)
        return scope_receipt(identity, inv, inv.directory(scope))

    def reconcile(self, capture_id, manifest_id):
        inv = self.inventory(capture_id)
        manifest = self.catalog.read_manifest(manifest_id)
        return reconcile(inv, manifest)
