import hashlib
import json

from .faults import Invalid

MAX_BODY = 32 * 1024 * 1024


def encode(document):
    return json.dumps(document, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Invalid('证据包含重复字段')
        result[key] = value
    return result


def decode(data):
    if len(data) > MAX_BODY:
        raise Invalid('证据超过 32 MiB 上限')
    try:
        return json.loads(data, object_pairs_hook=unique_object)
    except (UnicodeError, ValueError, RecursionError) as error:
        if isinstance(error, Invalid):
            raise
        raise Invalid('证据必须是有效的 JSON') from error
