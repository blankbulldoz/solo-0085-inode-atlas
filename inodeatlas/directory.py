import errno
import os
from contextlib import contextmanager


def directory_flags():
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@contextmanager
def opened(path, *, parent_fd=None):
    descriptor = os.open(path, directory_flags(), dir_fd=parent_fd)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def signature(metadata):
    return metadata.st_dev, metadata.st_ino, metadata.st_mtime_ns, metadata.st_ctime_ns


def names(descriptor):
    return sorted(os.listdir(descriptor))


def fault_code(error):
    if error.errno in {errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.ESTALE}:
        return 'changed'
    return 'unreadable'
