"""What bench/rewinds.py runs in a cell. The same code runs once more outside, without
any rewind, to say what the cell should have made."""

import hashlib
import os
import sqlite3
import time


def digest(data):
    return hashlib.sha256(data if isinstance(data, bytes) else repr(data).encode())


class Work:
    """Each step changes all of it, one after the other and in the order of `parts`."""

    def __init__(self, seed, path):
        self.seed, self.at, self.objects, self.chain = seed, [], [], ""
        # Seconds of work, without the time that a snapshot slept.
        self.went = 0.0
        self.memory, self.path = bytearray(32 * 2**20), path
        self.file = os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC)
        self.rows = sqlite3.connect(":memory:", isolation_level=None)
        self.rows.execute("create table steps (n, name)")

    def step(self):
        now = time.time()
        self.went += min(now - self.at[-1], 1) if self.at else 0
        self.at.append(now)
        n = len(self.at)
        name = digest((self.seed, n)).hexdigest()
        self.objects.append({n: name})
        page = int(name, 16) % (len(self.memory) // 4096) * 4096
        self.memory[page : page + 4096] = name.encode() * 64
        os.write(self.file, name.encode())
        self.rows.execute("insert into steps values (?, ?)", (n, name))
        self.chain = digest(self.chain + name).hexdigest()

    def parts(self):
        os.fsync(self.file)
        if hasattr(os, "posix_fadvise"):
            # So that it is read from the disk and not from memory.
            os.posix_fadvise(self.file, 0, 0, os.POSIX_FADV_DONTNEED)
        with open(self.path, "rb") as file:
            written = file.read()
        parts = {
            "objects": self.objects,
            "memory": bytes(self.memory),
            "file": written,
            "database": self.rows.execute("select * from steps").fetchall(),
            "chain": self.chain,
        }
        return {name: digest(part).hexdigest() for name, part in parts.items()}
