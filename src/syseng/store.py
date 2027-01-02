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
    new = root / f"{PENDING}.{os.getpid()}"
    shutil.rmtree(new, ignore_errors=True)  # a killed process may have had this number
    try:
        write_all(new / "files", {f: after[f] for f in changed if f in after})
        (new / "plan.json").write_text(
            json.dumps({str(f): [_digest(before.get(f)), _digest(after.get(f))] for f in changed})
        )
        now = read_all(root)
        raced = [str(f) for f in sorted({*before, *now}) if before.get(f) != now.get(f)]
        if raced:
            raise StoreError(
                f"{', '.join(raced)} changed while this edit was being checked; nothing was written. Send it again"
            )
        os.rename(new, root / PENDING)  # refused while another edit's is there
    except OSError as e:
        raise StoreError(
            f"the edit couldn't be written, and nothing was: {e}. If another edit was being written, send it again"
        ) from None
    finally:
        shutil.rmtree(new, ignore_errors=True)
    try:
        finish(root)
    except OSError as e:
        raise StoreError(
            f"writing the edit stopped halfway: {e}. Once that's solved, the next command finishes it; don't "
            "send it again"
        ) from None


def finish(root: Path) -> bool:
    """Puts the files of a prepared edit in place. True when there was one. Two commands can do it at once: both write
    the same files, and PENDING goes when the first is done, which leaves the other nothing to write from."""
    pending = root / PENDING
    for done in root.glob(f"{PENDING}.done.*"):  # one stopped while it was clearing up
        shutil.rmtree(done, ignore_errors=True)
    plan = _read(pending / "plan.json")
    if plan is None and not pending.exists():
        return False
    try:
        for name, (was, becomes) in json.loads(plan or b"").items():
            target = root / name
            have = _digest(_read(target))
            if have == becomes:
                continue
            if have != was:
                raise ValueError(f"{name} has changed since")
            if becomes is None:
                target.unlink(missing_ok=True)
                continue
            content = (pending / "files" / name).read_bytes()
            if _digest(content) != becomes:
                raise ValueError(f"its new {name} isn't the one it prepared")
            target.parent.mkdir(parents=True, exist_ok=True)
            part = pending / f"part.{os.getpid()}"
            part.write_bytes(content)
            os.replace(part, target)
        done = root / f"{PENDING}.done.{os.getpid()}"
        os.rename(pending, done)
        shutil.rmtree(done, ignore_errors=True)
    except (FileNotFoundError, ValueError) as e:
        if _read(pending / "plan.json") != plan:
            return False  # the other command finished
        raise StoreError(
            f"an edit was stopped halfway and can't be finished: {e}. {pending / 'files'} holds the files it was "
            f"writing: put right what's missing, then delete {pending}"
        ) from None
    return True


def _read(file: Path) -> bytes | None:
    try:
        return file.read_bytes()
    except FileNotFoundError:
        return None


def _digest(content: bytes | None) -> str | None:
    return None if content is None else hashlib.sha256(content).hexdigest()
