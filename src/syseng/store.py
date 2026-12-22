"""Writes the files an edit changed as one step (CLI-44).

An edit first puts every new file in PENDING, inside the spec, then puts them in place one by one. A process stopped in
between leaves PENDING behind, and the next command finishes the writing before it reads the spec. PENDING also keeps two
edits from writing at once: only one can make it.
"""

import hashlib
import json
import os
import shutil
from pathlib import Path

PENDING = ".unfinished-edit"


class StoreError(Exception):
    pass


def read_all(root: Path) -> dict[Path, bytes]:
    files = ((p.relative_to(root), p) for p in root.rglob("*") if p.is_file())
    return {rel: p.read_bytes() for rel, p in files if not rel.parts[0].startswith(PENDING)}


def write_all(root: Path, files: dict[Path, bytes]) -> None:
    for rel, content in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(content)


def commit(root: Path, before: dict[Path, bytes], after: dict[Path, bytes]) -> None:
    """Turns the spec that read as `before` into `after`. Refused when anything in it was written meanwhile."""
    changed = [f for f in sorted({*before, *after}) if before.get(f) != after.get(f)]
    new, pending = root / f"{PENDING}.{os.getpid()}", root / PENDING
    try:
        write_all(new / "files", {f: after[f] for f in changed if f in after})
        (new / "was.json").write_text(json.dumps({str(f): _digest(before.get(f)) for f in changed}))
        if pending.exists():
            raise StoreError("another edit is being written; nothing of this one was. Send it again")
        os.rename(new, pending)
    except OSError as e:
        raise StoreError(f"the edit couldn't be written, and nothing was: {e}") from None
    finally:
        shutil.rmtree(new, ignore_errors=True)
    now = read_all(root)
    raced = [str(f) for f in sorted({*before, *now}) if before.get(f) != now.get(f)]
    if raced:
        shutil.rmtree(pending)
        raise StoreError(f"{', '.join(raced)} changed while this edit was being checked; nothing was written. Send it again")
    try:
        finish(root)
    except OSError as e:
        raise StoreError(f"writing the edit stopped halfway: {e}. Once that's solved, the next command finishes it; don't "
                         "send it again") from None


def finish(root: Path) -> bool:
    """Puts the files of an edit that was stopped halfway in place. True when there was one."""
    pending = root / PENDING
    if not pending.exists():
        return False
    for name, was in json.loads((pending / "was.json").read_text()).items():
        source, target = pending / "files" / name, root / name
        content = source.read_bytes() if source.exists() else None
        have = _digest(target.read_bytes() if target.exists() else None)
        if have == _digest(content):
            continue
        if have != was:
            raise StoreError(f"an edit was stopped halfway, and {name} has changed since. {pending / 'files'} holds the files "
                             f"it was writing: put right what's missing, then delete {pending}")
        if content is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        part = pending / "part"
        part.write_bytes(content)
        os.replace(part, target)
    shutil.rmtree(pending)
    return True


def _digest(content: bytes | None) -> str | None:
    return None if content is None else hashlib.sha256(content).hexdigest()
