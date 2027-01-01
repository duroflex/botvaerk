"""Replace the text of several files, all of them or none (#541). Standard library only."""
import os
import shutil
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
    step, and a failure puts the written ones back and names those it could not."""
    todo = [(rel, os.path.join(root, rel), old, new) for rel, (old, new) in sorted(changes.items())]
    blocked = [rel for rel, full, _, _ in todo if os.path.realpath(full) != full or not os.stat(full).st_mode & 0o222
               or not os.access(full, os.W_OK) or not os.access(os.path.dirname(full), os.W_OK)]
    if blocked:
        raise WriteError(f"nothing was written; these cannot be written: {', '.join(blocked)}")
    done = []
    try:
        for rel, full, old, new in todo:
            _replace(full, new)
            done.append((rel, full, old))
    except OSError as e:
        stuck = []
        for name, path, old in done:
            try:
                _replace(path, old)
            except OSError:
                stuck.append(name)
        raise WriteError(f"writing {rel} failed ({e}); " + (f"these stay changed, restore them from git: {', '.join(stuck)}"
                           if stuck else f"put back as before: {', '.join(n for n, _, _ in done) or 'nothing was written'}")) from None
