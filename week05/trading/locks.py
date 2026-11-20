"""매매 프로세스의 중복 실행을 막는 운영체제 파일 잠금."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path


class RunLockError(RuntimeError):
    """같은 매매 실행 경로를 다른 프로세스가 사용 중이다."""


@contextmanager
def exclusive_run(path: Path):
    """종료·비정상 중단 시 운영체제가 자동 해제하는 파일 잠금."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"0")
        handle.flush()
    handle.seek(0)
    locked = False
    try:
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise RunLockError("같은 실행 폴더를 다른 프로세스가 사용 중입니다. 중복 실행을 종료하세요.") from None
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise RunLockError("같은 실행 폴더를 다른 프로세스가 사용 중입니다.") from None
        locked = True
        yield
    finally:
        if locked:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        handle.close()
