import re
from datetime import datetime, timezone

from .faults import Invalid

SOURCE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z')

SNAPSHOT = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/@\-]{0,127}\Z')


def record(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys.split()):
        raise Invalid('证据字段与声明格式不符')
    return value


def integer(value, name, minimum=0, maximum=(1 << 64) - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise Invalid(f'{name}超出整数范围')
    return value


def source_key(value):
    if not isinstance(value, str) or not SOURCE.fullmatch(value):
        raise Invalid('源标识需为 1–80 个字母、数字、点、短横或下划线，首位为字母或数字')
    return value


def snapshot_key(value):
    if not isinstance(value, str) or not SNAPSHOT.fullmatch(value):
        raise Invalid('快照标识需为 1–128 个字母、数字、点、短横、下划线、冒号、斜杠或 @，首位为字母或数字')
    return value


def instant(value):
    if not isinstance(value, str):
        raise Invalid('采集时间必须带时区')
    try:
        parsed = datetime.fromisoformat(value)
        if not parsed.tzinfo:
            raise ValueError
        return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')
    except (ValueError, OverflowError) as error:
        raise Invalid('采集时间无效或缺少时区') from error


def now():
    return instant(datetime.now(timezone.utc).isoformat())
