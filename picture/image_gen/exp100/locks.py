"""跨进程文件锁：提示词存档写锁、GPU 单进程锁。"""

from __future__ import annotations

import os
from pathlib import Path

from . import EXP100_ROOT

if os.name == "nt":
    import msvcrt
else:  # pragma: no cover - production is Windows
    import fcntl

PROMPT_STORE_LOCK_PATH = EXP100_ROOT / "prompts" / ".prompts.lock"
PRODUCER_LOCK_PATH = EXP100_ROOT / "locks" / "producer.lock"
GPU_LOCK_PATH = EXP100_ROOT / "gpu.lock"


class LockBusy(RuntimeError):
    pass


class FileLock:
    """占用锁文件的一个字节；进程退出时由操作系统自动释放。"""

    def __init__(self, path: str | Path, *, blocking: bool = True):
        self.path = Path(path)
        self.blocking = blocking
        self._fh = None
        self._held = False

    def acquire(self) -> "FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"\0")
                fh.flush()
            fh.seek(0)
            if os.name == "nt":
                mode = msvcrt.LK_LOCK if self.blocking else msvcrt.LK_NBLCK
                msvcrt.locking(fh.fileno(), mode, 1)
            else:  # pragma: no cover
                flags = fcntl.LOCK_EX | (0 if self.blocking else fcntl.LOCK_NB)
                fcntl.flock(fh.fileno(), flags)
        except OSError as exc:
            fh.close()
            raise LockBusy(f"锁被占用：{self.path}") from exc
        self._fh = fh
        self._held = True
        return self

    def release(self) -> None:
        if self._fh is None or not self._held:
            return
        try:
            self._fh.seek(0)
            if os.name == "nt":
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:  # pragma: no cover
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None
            self._held = False

    def __enter__(self) -> "FileLock":
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()
