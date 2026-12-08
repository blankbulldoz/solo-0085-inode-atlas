from collections import OrderedDict
from threading import RLock

from .drift import compare
from .exports import scope_receipt
from .footprint import tally
from .index import Inventory
from .inodebook import group_evidence
from .paths import directory_list, file_list
from .ranking import rank_children
from .reclaim import estimate
from .scope import path_key

CACHE_CAPACITY = 4


class InventoryCache:
    """按冻结采集编号复用已解析的清单。

    采集正文以规范摘要登记且不可覆盖，同一编号始终对应同一份目录证据，
    因此复用译码与拓扑校验结果不改变任何请求的选区语义。
    缓存只保存不可变清单；选区和试算仍按每次请求重新计算。
    """

    def __init__(self, capacity=CACHE_CAPACITY):
        self.capacity = max(1, capacity)
        self._entries = OrderedDict()
        self._lock = RLock()

    def get(self, identity, build):
        with self._lock:
            cached = self._entries.get(identity)
            if cached is not None:
                self._entries.move_to_end(identity)
                return cached
        inventory = build()
        # 并发构建同一编号时以先入缓存的结果为准，避免同键两份对象。
        with self._lock:
            cached = self._entries.get(identity)
            if cached is not None:
                self._entries.move_to_end(identity)
                return cached
            self._entries[identity] = inventory
            while len(self._entries) > self.capacity:
                self._entries.popitem(last=False)
            return inventory

    def clear(self):
        with self._lock:
            self._entries.clear()


class SpaceDesk:
    def __init__(self, catalog, cache=None):
        self.catalog = catalog
        self.cache = cache if cache is not None else InventoryCache()

    def inventory(self, identity):
        if not isinstance(identity, str):
            # 非法编号沿用原有校验路径，不把不可哈希的请求值送入缓存。
            return Inventory(self.catalog.read(identity))
        return self.cache.get(identity, lambda: Inventory(self.catalog.read(identity)))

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
