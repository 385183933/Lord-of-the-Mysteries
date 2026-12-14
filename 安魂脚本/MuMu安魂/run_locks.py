import errno
import msvcrt


def try_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open('a+b')
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        handle.close()
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return None
        raise
    return handle


class LinePool:
    def __init__(self, directory):
        self.directory = directory
        self.locks = {}

    def reserve(self, line):
        if line not in self.locks:
            handle = try_lock(self.directory / f'{line}.lock')
            if handle is None:
                return False
            self.locks[line] = handle
        return True

    def claim(self, line):
        if not self.reserve(line):
            return False
        for previous in list(self.locks):
            if previous != line:
                self.locks.pop(previous).close()
        return True

    def close(self):
        for handle in self.locks.values():
            handle.close()
        self.locks.clear()
