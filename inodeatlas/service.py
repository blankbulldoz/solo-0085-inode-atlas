from .acceptance import acceptance, vault_from_catalog
from .drift import compare
from .exports import scope_receipt
from .faults import Invalid
from .footprint import tally
from .index import Inventory
from .inodebook import group_evidence
from .paths import directory_list, file_list
from .ranking import rank_children
from .reclaim import estimate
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

    def accept(self, left_identity, right_identity):
        if left_identity == right_identity:
            raise Invalid('归档验收需要两份不同的采集身份')
        return acceptance(vault_from_catalog(self.catalog, left_identity),
                          vault_from_catalog(self.catalog, right_identity))
