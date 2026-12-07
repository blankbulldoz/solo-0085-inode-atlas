from urllib.parse import parse_qs, urlsplit

from .encoding import MAX_BODY, decode
from .faults import Invalid


def route(target):
    try:
        split = urlsplit(target)
    except ValueError as error:
        raise Invalid('请求地址无效') from error
    if split.scheme or split.netloc or len(split.query) > 24_000:
        raise Invalid('请求地址无效')
    try:
        query = parse_qs(split.query, keep_blank_values=True, max_num_fields=8, errors='strict')
    except ValueError as error:
        raise Invalid('查询参数过多或编码有误') from error
    if any(len(values) != 1 for values in query.values()):
        raise Invalid('查询参数不能重复')
    return split.path, {key: values[0] for key, values in query.items()}


def read_document(request):
    if request.headers.get_content_type() != 'application/json' or request.headers.get('Transfer-Encoding'):
        raise Invalid('请发送 JSON 证据或参数')
    try:
        size = int(request.headers.get('Content-Length', ''))
    except ValueError as error:
        raise Invalid('请求长度无效') from error
    if not 1 <= size <= MAX_BODY:
        raise Invalid('请求体须在 1 字节至 32 MiB 之间')
    return decode(request.rfile.read(size))


def query_path(query, key, default=None):
    encoded = key + '_json'
    if encoded in query:
        if key in query:
            raise Invalid('请求范围不能重复')
        return decode(query[encoded].encode())
    return query.get(key, default)
