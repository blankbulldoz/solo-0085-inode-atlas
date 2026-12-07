class Invalid(ValueError):
    """业务输入或证据不满足公开约定。"""


class Missing(LookupError):
    """找不到指定的采集。"""
