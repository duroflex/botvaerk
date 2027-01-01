"""Replace the text of several files, all of them or none (#544). Standard library only."""
import os
import shutil
import sys
import tempfile


class WriteError(Exception):
    pass


def _replace(full, text):
    """Writes a file beside the target and moves it there, so that the target is never half written."""
    handle, temp = tempfile.mkstemp(dir=os.path.dirname(full), prefix=".botvaerk-write-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        shutil.copymode(full, temp)
        os.replace(temp, full)
    finally:
        if os.path.lexists(temp):
            os.remove(temp)


def write(root, changes):
    """`changes`: {path under `root`: (old text, new text)}. Every target is checked first, each file is replaced in one
    step. A failure or an interrupt puts the written ones back and names those it could not."""
    todo = [(rel, os.path.join(root, rel), old, new) for rel, (old, new) in sorted(changes.items())]
    blocked = [rel for rel, full, _, _ in todo if os.path.realpath(full) != full or not os.stat(full).st_mode & 0o222
               or not os.access(full, os.W_OK) or not os.access(os.path.dirname(full), os.W_OK)]
    if blocked:
        raise WriteError(f"nothing was written; these cannot be written: {', '.join(blocked)}")
    done, current = [], ""
    try:
        for current, full, old, new in todo:
            done.append((current, full, old))  # before the write: an interrupt may come right after it
            _replace(full, new)
    except BaseException as e:  # also Ctrl-C: never leave some files changed
        put_back, stuck = _restore(done)
        left = f"these stay changed, restore them from git: {', '.join(stuck)}" if stuck else \
            f"put back as before: {', '.join(put_back) or 'nothing was written'}"
        if isinstance(e, OSError):
            raise WriteError(f"writing {current} failed ({e}); {left}") from None
        print(f"stopped while writing {current}; {left}", file=sys.stderr)
        raise


def _restore(done):
    """Writes the old text back where the file no longer holds it. Returns (put back, could not be put back)."""
    put_back, stuck = [], []
    for rel, full, old in done:
        try:
            with open(full, encoding="utf-8", newline="") as f:
                if f.read() == old:
                    continue
            _replace(full, old)
            put_back.append(rel)
        except OSError:
            stuck.append(rel)
    return put_back, stuck
