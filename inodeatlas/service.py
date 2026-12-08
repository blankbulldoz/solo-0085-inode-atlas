from .capture import parse_capture
from .drift import compare
from .exports import scope_receipt
from .footprint import tally
from .index import Inventory
from .inodebook import group_evidence
from .joint import Part, assemble_joint, normalize_request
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

    def joint_create(self, request):
        """合并两份已存档分区采集并冻结联合试算单。

        每个分区的完整采集在此只读取一次；后续重开只读取冻结的联合单，
        不再读取源采集，更不访问原卷。
        """
        snapshot, specs = normalize_request(request)
        parts = []
        for spec in specs:
            if spec.document is not None:
                capture = parse_capture(spec.document)
            else:
                capture = self.catalog.read(spec.capture_id)
            parts.append(Part(capture=capture, mount=spec.mount,
                               claimed_snapshot=spec.claimed_snapshot))
        core = assemble_joint(snapshot, parts)
        receipt = self.catalog.publish_joint(core)
        return self.catalog.joint_read(receipt['id']), receipt

    def joint_get(self, identity):
        return self.catalog.joint_read(identity)

    def joint_history(self):
        return self.catalog.joint_history()
