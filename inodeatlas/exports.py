from .encoding import encode
from .footprint import tally
from .reclaim import estimate


def scope_receipt(identity, inventory, root):
    return encode({'version': 1, 'capture_id': identity, 'origin': inventory.capture.summary(),
                   'footprint': tally(inventory, root), 'assessment': estimate(inventory, (root,))})
