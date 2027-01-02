"""Which toolkit this is, and which one a repository's spec needs (SYS-65).

One repository can meet several builds of the toolkit: the `spec` on the PATH, the one its own lock file pins, a
colleague's. `spec/toolkit.yaml` holds `toolkit_version`, the newest version that has written the spec. An older toolkit
refuses that spec, since it would misread what the newer one wrote or lack a command it suggests. A newer one says that
it's newer, and records its version when it writes.

VERSION is a plain number in the source, so a checkout and an installed build of the same code agree on it. Raise it in
each change that adds or alters a command, an option, a field, an edit operation, a checker rule or what
setup registers with a harness: tests/test_version.py
fails until you do.
"""

import re
import sys
from pathlib import Path

import yaml

VERSION = 3

_LINE = re.compile(r"^toolkit_version *:(.*)$", re.M)


def about() -> str:
    return f"version {VERSION}, in {Path(__file__).resolve().parent}"


def recorded(root: Path) -> int:
    """The newest version that has written the spec at `root`: 0 when it was written before versions were recorded."""
    numbers = [line.split("#")[0].strip() for line in _LINE.findall((root / "toolkit.yaml").read_text())]
    for number in numbers:
        if not number.isdigit():
            sys.exit(
                f"spec: `toolkit_version` in {root / 'toolkit.yaml'} is {number!r}, and it has to be a whole number. "
                "The toolkit writes it; restore it from version control."
            )
    return max(map(int, numbers), default=0)  # a merge can leave two


def guard(root: Path) -> None:
    """Refuses a spec a newer toolkit has written, before anything is read; says so when this toolkit is the newer one."""
    wrote = recorded(root)
    if wrote > VERSION:  # one line: a hook may show only the last
        sys.exit(
            f"spec: refused, and nothing was read or written. A newer syseng toolkit wrote this spec: version {wrote}. "
            f"You're running {about()}. Update the one you're running: the pin, if this repository pins its toolkit "
            "(in flake.lock, for example), or the toolkit installed on this machine."
        )
    if wrote < VERSION:
        before = f"version {wrote}" if wrote else "a version from before they were numbered"
        print(
            f"spec: note: this spec was last written by an older syseng toolkit, {before}. You're running {about()}. If "
            "this repository pins its own toolkit, update the pin or use the pinned one for every command: the older "
            "one may lack a command this one suggests.",
            file=sys.stderr,
        )


def record(root: Path) -> None:
    """Notes that this version has written the spec. It changes one line, so a person's comments in the file stay."""
    if recorded(root) == VERSION:
        return
    path, line = root / "toolkit.yaml", f"toolkit_version: {VERSION}"
    text = path.read_text()
    text = _LINE.sub(line, text) if _LINE.search(text) else text.rstrip("\n") + f"\n{line}\n"
    try:
        kept = yaml.safe_load(text)["toolkit_version"] == VERSION
    except yaml.YAMLError:
        kept = False
    if not kept:
        sys.exit(
            f"spec: this command did its work, but {path} isn't written as one setting per line, so the toolkit can't add "
            f"its version to it. Add `{line}` there."
        )
    path.write_text(text)
    print(
        f"spec: recorded in {path.name} that toolkit version {VERSION} has written this spec. If this "
        "repository pins an older one, update the pin in the same change, so every command here runs the same one.",
        file=sys.stderr,
    )
