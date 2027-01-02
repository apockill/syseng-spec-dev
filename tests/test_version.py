"""Two builds of the toolkit on one spec: the older one refuses it, and the newer one says it's newer."""

import argparse
import hashlib
import json

import pytest

from syseng import changes, cli, edit, init, records, rules, schema, version

# What a build can be asked for and what it writes, by version. When this fails, raise VERSION in
# src/syseng/version.py, unless this branch already did, and set the digest the failure shows.
SURFACE = {1: "5e8775e8e68f", 3: "cd65ab0426b9"}


def _command_line(parser: argparse.ArgumentParser) -> list:
    out = []
    for a in parser._actions:
        if isinstance(a, argparse._SubParsersAction):
            out += [[name, _command_line(p)] for name, p in sorted(a.choices.items())]
        else:
            out.append([a.option_strings or a.dest, str(a.nargs), sorted(map(str, a.choices or []))])
    return out


def test_a_new_command_field_or_rule_raises_the_version():
    nodes = {kind: [t.where, sorted(schema.fields(kind))] for kind, t in schema.TYPES.items()}
    kept = [sorted(m.model_fields) for m in (records.IntentRecord, records.Lock, records.FeedbackBlock)]
    registered = {name: init.merge_settings(name, None) for name, h in init.HARNESSES.items() if h.hooks}
    seen = json.dumps(
        [_command_line(cli.build_parser()), edit.VERBS, nodes, kept, sorted(rules.RULES), registered], sort_keys=True
    )
    digest = hashlib.sha256(seen.encode()).hexdigest()[:12]
    assert max(SURFACE) == version.VERSION and SURFACE[version.VERSION] == digest, digest


@pytest.fixture
def run(spec, capsys, monkeypatch):
    """Runs one build's command on the spec, and returns its exit status or message, its output and its notes."""
    root = spec.write()

    def go(build, *argv):
        monkeypatch.setattr(version, "VERSION", build)
        try:
            code = cli.main(["--spec", str(root), *argv])
        except SystemExit as e:
            code = e.code
        out = capsys.readouterr()
        return code, out.out, out.err

    go.root = root
    return go


def _files(root):
    return {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_an_older_toolkit_refuses_a_spec_a_newer_one_wrote(run, monkeypatch):
    assert run(8, "change", "start", "Stamp twice")[0] == 0
    before = _files(run.root)
    for command in (
        ["check"],
        ["propose", "--none", "--why", "x"],
        ["propose", "--an-option-of-version-8"],
        ["a-command-of-version-8"],
        ["change", "close"],
    ):
        said, out, _ = run(7, *command)
        assert "wrote this spec: version 8. You're running version 7, in /" in said and "the pin" in said and out == ""
        assert "\n" not in said  # a hook may show one line
    monkeypatch.chdir(run.root.parent)  # and when the spec is found from here
    with pytest.raises(SystemExit, match="wrote this spec: version 8"):
        cli.main(["check"])
    assert _files(run.root) == before


def test_a_newer_toolkit_says_so_until_it_has_written_the_spec(run):
    settings = run.root / "toolkit.yaml"
    settings.write_text("# ours\n" + settings.read_text() + "toolkit_version: 7  # theirs\n")
    code, _, note = run(8, "status")
    assert (
        code == 0 and "older syseng toolkit, version 7. You're running version 8" in note and "update the pin" in note
    )
    assert "toolkit_version: 7" in settings.read_text()
    assert "recorded in toolkit.yaml that toolkit version 8" in run(8, "change", "start", "Stamp twice")[2]
    assert settings.read_text().startswith("# ours\n") and settings.read_text().endswith("\ntoolkit_version: 8\n")
    assert run(8, "status")[2] == ""


def test_a_spec_from_before_versions_gets_one_with_its_next_write(run):
    assert "from before they were numbered" in run(8, "status")[2]
    changes.start(cli.model.load(run.root), "Stamp twice", None, None, "stamp")
    run(8, "propose", "--none", "--why", "x")
    assert version.recorded(run.root) == 8


def test_setup_records_the_version_that_made_the_spec(tmp_path, capsys):
    assert cli.main(["init", "--repo", str(tmp_path), "--harness", "none"]) == 0
    assert version.recorded(tmp_path / "spec") == version.VERSION
    capsys.readouterr()
    assert cli.main(["init", "--repo", str(tmp_path), "--harness", "none"]) == 0
    assert capsys.readouterr().err == ""


def test_a_version_that_is_no_number_is_reported(run):
    with (run.root / "toolkit.yaml").open("a") as f:
        f.write("toolkit_version: newest\n")
    assert "has to be a whole number" in run(8, "check")[0]


def test_setup_inside_a_nested_project_checks_the_spec_it_sets_up(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    for project, number in ((tmp_path, 99), (tmp_path / "parts/a", 1)):
        (project / "spec").mkdir(parents=True)
        (project / "spec/toolkit.yaml").write_text(f"spec_version: 2\ntoolkit_version: {number}\n")
    monkeypatch.chdir(tmp_path / "parts/a")
    monkeypatch.setattr(cli, "_repo_root", lambda start: tmp_path)
    with pytest.raises(SystemExit, match="version 99"):
        cli.main(["init", "--harness", "none"])


def test_settings_the_version_cannot_be_added_to_stay_readable(run):
    settings = run.root / "toolkit.yaml"
    settings.write_text(json.dumps({"spec_version": 1}))
    assert "Add `toolkit_version: 8` there" in run(8, "change", "start", "Stamp twice")[0]
    assert json.loads(settings.read_text()) == {"spec_version": 1}
