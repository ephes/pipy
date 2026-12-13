"""DE44zn: ``/export``, ``/share``, ``/import`` and ``/reload`` on the
ordinary durable terminal and its line mode.

``/export`` writes the file the ordinary export writes (``export_session``
over a native tree built from the store: DE41's reverse export of a
migrated store, else the committed projection), ``/share`` uploads its
HTML page as the ordinary ``/share``, ``/import`` refuses by name and
``/reload`` re-reads the settings, resources and models and stores the
start composed over them, which the next run sends (a reopen too). A
SIGKILL with a run in flight after a reload resumes that run once on the
reloaded start.

The in-process cases run ``cli.main`` in line mode; the PTY case runs
``pipy`` itself in line mode on a real terminal.
"""

from __future__ import annotations

import io
import json
import os
import signal
from pathlib import Path

import pytest
from generation_support import JsonResponse, Wire
from test_legacy_seed import IDENTITY, migrate, tree_with
from test_ordinary_headless import profile
from test_ordinary_tui import BASE, ENV, child, provider_bodies, session_files, stores

from pipy_harness import cli, durable_tui, durable_tui_transfer
from pipy_harness.native import export_distribution, legacy_export
from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentAssistantMessage, AgentUserMessage
from pipy_harness.native.session_migration import reverse_migration
from pipy_harness.native.session_tree import (
    NativeSessionTree,
    _decode_file_entries_strict,
)

PLAIN = ["--input-runtime", "plain"]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(tmp_path / "sessions"))
    monkeypatch.setenv(ENV, "1")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "work"
    path.mkdir()
    return path


class Answers(Wire):
    """Answers ``answer-for <last word of the prompt>``."""

    def post_json(self, url, **kwargs):
        users = [m for m in kwargs["body"]["messages"] if m["role"] == "user"]
        text = users[-1]["content"]
        if isinstance(text, list):
            text = "".join(part.get("text", "") for part in text)
        response = super().post_json(url, **kwargs)
        body = json.loads(json.dumps(response.body))
        body["choices"][0]["message"]["content"] = "answer-for " + text.split()[-1]
        return JsonResponse(200, body)


@pytest.fixture
def wire(tmp_path, monkeypatch):
    from pipy_harness import headless_durable

    value = Answers()
    monkeypatch.setattr(
        headless_durable,
        "headless_profile",
        lambda *_args, **_kwargs: profile(tmp_path, value),
    )
    return value


@pytest.fixture
def pages(monkeypatch):
    """The payload of each HTML page the export draws."""
    drawn = []
    generate = export_distribution.generate_session_html

    def captured(payload):
        drawn.append(payload)
        return generate(payload)

    monkeypatch.setattr(export_distribution, "generate_session_html", captured)
    return drawn


class Typed(io.StringIO):
    """Lines typed on a terminal; ``before`` runs a step just before the
    line it names is read (the file edits between typed lines)."""

    def __init__(self, text, before=None):
        super().__init__(text)
        self.before = dict(before or {})

    def isatty(self):
        return True

    def readline(self, *args):
        position = self.tell()
        line = super().readline(*args)
        step = self.before.pop(line.rstrip("\n"), None)
        if step is not None:
            self.seek(position)
            step()
            line = super().readline(*args)
        return line


def run_lines(monkeypatch, workspace, lines, *argv, before=None):
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", Typed(lines, before))
    code = cli.main([*PLAIN, *BASE, *argv, "--cwd", str(workspace)])
    return code, out.getvalue(), err.getvalue()


def records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def texts(entries) -> list[tuple[str, str]]:
    shown = []
    for entry in entries:
        message = entry["message"]
        content = message["content"]
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content)
        shown.append((message["role"], content))
    return shown


def system(body) -> str:
    return "".join(
        m["content"] if isinstance(m["content"], str) else json.dumps(m["content"])
        for m in body["messages"]
        if m["role"] == "system"
    )


# -- /export -----------------------------------------------------------------------


@pytest.mark.parametrize("memory", [False, True])
def test_export_jsonl_writes_the_ordinary_branch(
    tmp_path, workspace, monkeypatch, wire, memory
):
    """``/export <path>.jsonl`` after two prompts writes the branch the
    ordinary export writes: a session header, then the four messages, each
    the parent of the next, in the ordinary JSONL shape (an ordinary tree
    holding the same messages exports the same lines but for IDs and
    times); the ordinary line names the file. Nothing is sent for it."""
    extra = ["--no-session"] if memory else []
    target = workspace / "out.jsonl"
    code, out, err = run_lines(
        monkeypatch, workspace, "prompt A\nprompt B\n/export out.jsonl\n", *extra
    )
    assert code == 0, err
    assert f"pipy: exported native session JSONL to {target}." in err
    assert len(wire.calls) == 2
    header, *entries = records(target)
    assert header["type"] == "session" and header["cwd"] == str(workspace.resolve())
    if not memory:
        (store,) = stores(tmp_path)
        assert store.name.endswith(f"{header['id']}.sqlite")
    assert texts(entries) == [
        ("user", "prompt A"),
        ("assistant", "answer-for A"),
        ("user", "prompt B"),
        ("assistant", "answer-for B"),
    ]
    assert [e["parentId"] for e in entries] == [None] + [e["id"] for e in entries[:-1]]
    # The strict native reader takes it, as a file the ordinary export wrote.
    _header, decoded = _decode_file_entries_strict(target.read_text())
    ordinary = NativeSessionTree.create(workspace, persist=False)
    for entry in decoded:
        ordinary.append_message(entry.message)
    expected = tmp_path / "ordinary.jsonl"
    export_distribution.export_native_branch_to_jsonl(ordinary, expected)

    def shape(rows):
        return [
            {k: v for k, v in row.items() if k not in ("id", "parentId", "timestamp")}
            for row in rows
        ]

    assert shape(records(expected)[1:]) == shape(entries)
    assert sorted(records(expected)[0]) == sorted(header)


def test_export_html_writes_the_ordinary_page(
    tmp_path, workspace, monkeypatch, wire, pages
):
    """A bare ``/export``: the HTML page under the ordinary default name
    (``pipy-session-<session file stem>.html``) with the session's system
    prompt and its entries; on Memory the ordinary refusal of an in-memory
    session."""
    (workspace / "AGENTS.md").write_text("Rules one.\n")
    code, _out, err = run_lines(monkeypatch, workspace, "prompt A\n/export\n")
    assert code == 0, err
    (store,) = stores(tmp_path)
    page = workspace / f"pipy-session-{store.stem}.html"
    assert f"pipy: exported native session HTML to {page}." in err
    (payload,) = pages
    assert export_distribution.encoded_session_payload(payload) in page.read_text()
    assert "Rules one." in payload["systemPrompt"]
    assert texts(payload["entries"]) == [
        ("user", "prompt A"),
        ("assistant", "answer-for A"),
    ]
    assert payload["leafId"] == payload["entries"][-1]["id"]

    code, _out, err = run_lines(
        monkeypatch, workspace, "prompt A\n/export\n", "--no-session"
    )
    assert code == 0, err
    assert "pipy: Cannot export in-memory session to HTML." in err


def test_export_after_a_reopen_and_before_any_prompt(
    tmp_path, workspace, monkeypatch, wire
):
    """Nothing yet: the ordinary ``Nothing to export yet.``; a reopened
    store exports what it holds, with what the reopen added."""
    code, _out, err = run_lines(
        monkeypatch, workspace, "/export first.jsonl\nprompt A\n"
    )
    assert code == 0, err
    assert "pipy: Nothing to export yet." in err
    assert not (workspace / "first.jsonl").exists()
    code, _out, err = run_lines(
        monkeypatch, workspace, "/export a.jsonl\nprompt B\n/export b.jsonl\n", "-c"
    )
    assert code == 0, err
    assert texts(records(workspace / "a.jsonl")[1:]) == [
        ("user", "prompt A"),
        ("assistant", "answer-for A"),
    ]
    first = records(workspace / "a.jsonl")[1:]
    later = records(workspace / "b.jsonl")[1:]
    assert [e["id"] for e in later[:2]] == [e["id"] for e in first]
    assert texts(later)[2:] == [("user", "prompt B"), ("assistant", "answer-for B")]
    # The export refuses the store's own file, as the ordinary one refuses
    # its backing session.
    (store,) = stores(tmp_path)
    before = store.read_bytes()
    code, _out, err = run_lines(monkeypatch, workspace, f"/export {store}\n", "-c")
    assert code == 0, err
    assert "pipy: Export destination identifies the backing session." in err
    assert store.read_bytes() == before


def _migrated(tmp_path):
    source, legacy = tree_with(
        tmp_path,
        AgentUserMessage(ProductContent("imported question")),
        AgentAssistantMessage(ProductContent("imported answer")),
    )
    return source, legacy, migrate(tmp_path, source, legacy)


def test_a_migrated_store_exports_its_reverse_migration(
    tmp_path, monkeypatch, wire, pages
):
    """A migrated store's page shows what DE41's reverse migration writes:
    the imported records as imported, then the durable writes, the page
    the ordinary export draws of the reversed tree but for the new
    records' times. Its JSONL export is refused by the ordinary export's
    own fence: a native file with the migrated identity is not written
    while the store holds it (DE41)."""
    source, legacy, store = _migrated(tmp_path)
    code, _out, err = run_lines(
        monkeypatch,
        legacy,
        "prompt X\n/export page.html\n/export out.jsonl\n",
        "--session",
        str(source),
    )
    assert code == 0, err
    assert (
        "pipy: native session was migrated to a durable store and is read-only" in err
    )
    assert not (legacy / "out.jsonl").exists()
    (page,) = pages
    frozen = [json.loads(line) for line in source.read_text().splitlines()]
    assert page["entries"][:2] == frozen[1:]
    assert texts(page["entries"][2:]) == [
        ("user", "prompt X"),
        ("assistant", "answer-for X"),
    ]
    assert all(e["id"].startswith("durable-") for e in page["entries"][2:])

    reverse_migration(source, store, workspace=legacy)
    ordinary = export_distribution.session_export_payload(
        NativeSessionTree.open(source, persist=False)
    )

    def timeless(rows):
        return [{k: v for k, v in row.items() if k != "timestamp"} for row in rows]

    assert page["header"] == ordinary["header"]
    assert page["entries"][:2] == ordinary["entries"][:2]
    assert timeless(page["entries"]) == timeless(ordinary["entries"])
    assert page["leafId"] == ordinary["leafId"]


def test_a_migrated_store_whose_reverse_export_refuses_exports_the_projection(
    tmp_path, monkeypatch, wire, pages
):
    """When DE41's export refuses (here: forced), the committed projection
    is exported with the imported branch first (``imported-<n>``)."""

    def refused(*_args, **_kwargs):
        raise legacy_export.ExportRefused(legacy_export.UNREPRESENTABLE)

    monkeypatch.setattr(legacy_export, "export_store", refused)
    source, legacy, _store = _migrated(tmp_path)
    code, _out, err = run_lines(
        monkeypatch,
        legacy,
        "prompt X\n/export page.html\n/export out.jsonl\n",
        "--session",
        str(source),
    )
    assert code == 0, err
    (page,) = pages
    # Review round 1: the migrated identity, so the fence refuses its JSONL.
    assert page["header"]["id"] == IDENTITY
    assert (
        "pipy: native session was migrated to a durable store and is read-only" in err
    )
    assert not (legacy / "out.jsonl").exists()
    entries = page["entries"]
    assert [e["id"] for e in entries[:2]] == ["imported-1", "imported-2"]
    assert texts(entries) == [
        ("user", "imported question"),
        ("assistant", "imported answer"),
        ("user", "prompt X"),
        ("assistant", "answer-for X"),
    ]


def test_a_migrated_stores_jsonl_is_refused_on_the_store(tmp_path, monkeypatch, wire):
    """Review round 2: the refusal of a migrated store's JSONL does not
    depend on the ID the file carries (redaction may change it): with the
    export's own fence out of the way, nothing is written."""
    import contextlib

    monkeypatch.setattr(
        export_distribution,
        "guard_replacement",
        lambda *_a, **_k: contextlib.nullcontext(),
    )
    source, legacy, _store = _migrated(tmp_path)
    code, _out, err = run_lines(
        monkeypatch, legacy, "prompt X\n/export out.jsonl\n", "--session", str(source)
    )
    assert code == 0, err
    assert f"pipy: {durable_tui_transfer.MIGRATED_JSONL}" in err
    assert not (legacy / "out.jsonl").exists()


def test_a_seeded_migrated_stores_page_shows_the_reloaded_prompt(
    tmp_path, monkeypatch, wire, pages
):
    """Review round 2: once the import is seeded, the page shows the
    prompt the store sends (here after a reload), not the start that
    waited for the seed."""
    source, legacy, _store = _migrated(tmp_path)
    (legacy / "AGENTS.md").write_text("Rules one.\n")

    def edit():
        (legacy / "AGENTS.md").write_text("Rules two.\n")

    code, _out, err = run_lines(
        monkeypatch,
        legacy,
        "prompt X\n/reload\nprompt Y\n/export page.html\n",
        "--session",
        str(source),
        before={"/reload": edit},
    )
    assert code == 0, err
    (page,) = pages
    assert "Rules two." in page["systemPrompt"]
    assert "Rules two." in system(wire.calls[-1][1]["body"])


def test_export_refuses_the_stores_sidecars(tmp_path, workspace, monkeypatch, wire):
    """Review round 1: the store's SQLite and ownership sidecars are the
    backing session too; an export there is refused and writes nothing."""
    code, _out, err = run_lines(monkeypatch, workspace, "prompt A\n")
    assert code == 0, err
    (store,) = stores(tmp_path)
    # Review round 2: another case names the same file on a
    # case-insensitive file system.
    for suffix in ("-wal", "-shm", "-journal", ".lock", "-WAL"):
        target = Path(f"{store}{suffix}")
        before = target.read_bytes() if target.exists() else None
        code, _out, err = run_lines(
            monkeypatch, workspace, f"/export {target}\nprompt B{suffix}\n", "-c"
        )
        assert code == 0, err
        assert "pipy: Export destination identifies the backing session." in err
        assert not target.exists() or not target.read_bytes().startswith(b"<!doctype")
        assert not Path(f"{store}-wal").exists() or not Path(
            f"{store}-wal"
        ).read_bytes().startswith(b"<!doctype")
        if before is not None and target.exists():
            assert b"pipy-session" not in target.read_bytes()


def test_export_refuses_a_sidecar_behind_a_missing_directory(
    tmp_path, workspace, monkeypatch, wire
):
    """Review round 4: a destination through a directory the writer would
    create and ``..`` back into the store's directory is the store's WAL
    too: refused, nothing created."""
    code, _out, err = run_lines(monkeypatch, workspace, "prompt A\n")
    assert code == 0, err
    (store,) = stores(tmp_path)
    target = f"{store.parent}/missing/../{store.name}-wal"
    code, _out, err = run_lines(monkeypatch, workspace, f"/export {target}\n", "-c")
    assert code == 0, err
    assert "pipy: Export destination identifies the backing session." in err
    assert not (store.parent / "missing").exists()
    wal = Path(f"{store}-wal")
    assert not wal.exists() or not wal.read_bytes().startswith(b"<!doctype")


def test_export_refuses_every_name_in_the_stores_directory(
    tmp_path, workspace, monkeypatch, wire
):
    """Review round 5: a file system may ignore characters a comparison of
    names keeps, so any destination in the store's directory is refused
    (here a name with a zero-width character and a plain other name);
    nothing is written there."""
    code, _out, err = run_lines(monkeypatch, workspace, "prompt A\n")
    assert code == 0, err
    (store,) = stores(tmp_path)
    before = sorted(p.name for p in store.parent.iterdir())
    for name in (f"{store.name}\u200b-journal", "page.html"):
        code, _out, err = run_lines(
            monkeypatch, workspace, f"/export {store.parent / name}\n", "-c"
        )
        assert code == 0, err
        assert "pipy: Export destination identifies the backing session." in err
    assert sorted(
        p.name for p in store.parent.iterdir() if p.suffix != ".sqlite-wal"
    ) == [n for n in before if not n.endswith(".sqlite-wal")]


def test_export_refuses_an_absent_sidecar_under_another_spelling(
    tmp_path, workspace, monkeypatch, wire
):
    """Review round 3: the store's directory spelled with another Unicode
    normalization (one directory on a normalization-insensitive file
    system) and a sidecar that does not exist yet: still refused, and the
    sidecar is not created."""
    composed = tmp_path / "s\u00e9ssions"
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(composed))
    code, _out, err = run_lines(monkeypatch, workspace, "prompt A\n")
    assert code == 0, err
    (store,) = [p for p in composed.rglob("*.sqlite") if p.name != "effects.sqlite"]
    decomposed = Path(str(store).replace("s\u00e9ssions", "se\u0301ssions"))
    if not decomposed.parent.exists() or not decomposed.parent.samefile(store.parent):
        pytest.skip("the file system tells the two spellings apart")
    journal = Path(f"{store}-journal")
    assert not journal.exists()
    code, _out, err = run_lines(
        monkeypatch, workspace, f"/export {decomposed}-journal\n", "-c"
    )
    assert code == 0, err
    assert "pipy: Export destination identifies the backing session." in err
    assert not journal.exists()


# -- /share and /import ----------------------------------------------------------------


def test_share_uploads_the_export_page(tmp_path, workspace, monkeypatch, wire, pages):
    """``/share`` without a token says so; with one it uploads the HTML
    export's page under the ordinary file name and prints the URLs. On
    Memory the ordinary refusal of an in-memory session."""
    code, _out, err = run_lines(monkeypatch, workspace, "prompt A\n/share\n")
    assert code == 0, err
    assert (
        "pipy: No GitHub token found. Set GITHUB_TOKEN or run `gh auth login`." in err
    )
    uploads = []

    def gist(**kwargs):
        uploads.append(kwargs)
        return export_distribution.ShareResult(
            gist_id="g1", gist_url="https://gist.example/g1", viewer_url="https://v/g1"
        )

    monkeypatch.setattr(export_distribution, "resolve_github_token", lambda: "tok")
    monkeypatch.setattr(export_distribution, "create_secret_gist", gist)
    code, _out, err = run_lines(monkeypatch, workspace, "/share\n", "-c")
    assert code == 0, err
    assert (
        "pipy: share URL: https://v/g1\npipy: gist URL: https://gist.example/g1" in err
    )
    (store,) = stores(tmp_path)
    (upload,) = uploads
    assert upload["filename"] == f"pipy-session-{store.stem}.html"
    assert upload["token"] == "tok"
    code, _out, err = run_lines(monkeypatch, workspace, "/export page.html\n", "-c")
    assert code == 0, err
    shared, exported = pages[-2:]

    def timeless(payload):
        return {
            **payload,
            "header": {**payload["header"], "timestamp": None},
            "entries": [{**e, "timestamp": None} for e in payload["entries"]],
        }

    assert timeless(shared) == timeless(exported)
    assert export_distribution.encoded_session_payload(shared) in upload["html"]

    code, _out, err = run_lines(
        monkeypatch, workspace, "prompt A\n/share\n", "--no-session"
    )
    assert code == 0, err
    assert "pipy: Cannot share an in-memory session." in err
    assert len(uploads) == 1


def test_import_refuses_by_name_and_writes_nothing(
    tmp_path, workspace, monkeypatch, wire
):
    (workspace / "other.jsonl").write_text("")
    code, out, err = run_lines(
        monkeypatch, workspace, "prompt A\n/import other.jsonl --yes\nprompt B\n"
    )
    assert code == 0, err
    assert durable_tui_transfer.IMPORT_REFUSED in err
    assert "answer-for B" in out
    assert len(stores(tmp_path)) == 1
    assert [p for p in session_files(tmp_path) if p.endswith(".jsonl")] == [
        "work/other.jsonl"
    ]


# -- /reload -----------------------------------------------------------------------


@pytest.mark.parametrize("memory", [False, True])
def test_reload_sends_the_reloaded_start_and_resources(
    tmp_path, workspace, monkeypatch, wire, memory
):
    """``AGENTS.md`` changed and a skill added after the start: before
    ``/reload`` the skill is unknown (the line an ordinary turn) and the
    requests keep the old rules; after it the skill runs and the requests
    carry the new rules (a reopen too); the ordinary line and the kept
    extensions are named."""
    extra = ["--no-session"] if memory else []
    (workspace / "AGENTS.md").write_text("Rules one.\n")

    def edit():
        (workspace / "AGENTS.md").write_text("Rules two.\n")
        skills = tmp_path / "PIPY_CONFIG_HOME" / "skills"
        skills.mkdir(parents=True, exist_ok=True)
        (skills / "lint.md").write_text(
            "---\nname: lint\ndescription: Lint the code\n---\nRun the linter.\n"
        )

    code, out, err = run_lines(
        monkeypatch,
        workspace,
        "prompt A\nprompt B\n/skill:lint now\n/reload\nprompt C\n/skill:lint now\n",
        *extra,
        before={"prompt B": edit},
    )
    assert code == 0, err
    assert durable_tui_transfer.RELOADED in err
    assert durable_tui_transfer.RELOAD_KEPT in err
    # Before the reload the skill is unknown and the line an ordinary turn.
    assert err.count("pipy: no skill named 'lint'.") == 1
    assert err.index("no skill named") < err.index(durable_tui_transfer.RELOADED)
    bodies = [kwargs["body"] for _, kwargs in wire.calls]
    assert len(bodies) == 5
    assert ["Rules one." in system(b) for b in bodies] == [True] * 3 + [False] * 2
    assert ["Rules two." in system(b) for b in bodies] == [False] * 3 + [True] * 2
    assert "Run the linter." in json.dumps(bodies[-1]["messages"][-1])
    if memory:
        return
    code, out, err = run_lines(monkeypatch, workspace, "prompt D\n", "-c")
    assert code == 0, err
    assert "Rules two." in system(wire.calls[-1][1]["body"])


def test_reload_applies_the_settings_theme(tmp_path, workspace, monkeypatch, wire):
    """Review round 1: as the ordinary reload, the reloaded settings' theme
    wins over the one the start applied."""
    monkeypatch.setenv("PIPY_THEME", "pi")
    settings = tmp_path / "PIPY_CONFIG_HOME" / "settings.json"

    def edit():
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(json.dumps({"theme": "ocean"}))

    code, _out, err = run_lines(
        monkeypatch, workspace, "prompt A\n/reload\n", before={"/reload": edit}
    )
    assert code == 0, err
    assert os.environ["PIPY_THEME"] == "ocean"


def test_reload_before_a_model_reads_again_and_writes_nothing(
    tmp_path, workspace, monkeypatch
):
    """A first start without a model (DE44zk): ``/reload`` re-reads and
    composes nothing; no store is created."""
    import os as _os

    from pipy_harness.native import repl_state

    for name in list(_os.environ):
        if name.endswith("_API_KEY"):
            monkeypatch.delenv(name)
    monkeypatch.setattr(repl_state, "auto_default_selection", lambda **_k: None)
    code, _out, err = run_lines(monkeypatch, workspace, "/reload\n")
    assert code == 0, err
    assert durable_tui_transfer.RELOADED in err
    assert session_files(tmp_path) == []


def test_reload_typed_during_a_run_runs_after_it():
    """The editor hands a command typed during a run on to the run's end
    (DE44s): ``/reload`` is deferred, never sent."""
    from types import SimpleNamespace

    from pipy_harness.native.ui.components.input_editor import EditingAction

    shown = []
    session = SimpleNamespace(
        _later=[],
        _view_refused=lambda: False,
        _changes_mcp=lambda _text: False,
        notice=shown.append,
    )
    durable_tui.DurableTerminalSession.busy_input(
        session, EditingAction.LOCAL_COMMAND, "/reload"
    )
    assert session._later == [("/reload", False, None, None)]
    assert shown == [durable_tui.LATER_COMMAND.format("/reload")]


# -- PTY: SIGKILL after a reload ---------------------------------------------------------


@pytest.fixture
def pty_root(tmp_path):
    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    path = tmp_path / "work"
    path.mkdir()
    return tmp_path, path


def test_kill_after_a_reload_resumes_on_the_reloaded_start(pty_root):
    """Line mode on a real terminal: ``AGENTS.md`` changed, ``/reload``,
    SIGKILL while prompt B's request is in flight; ``-c`` resumes B once
    on the reloaded rules and C answers on them, as the ordinary start
    composes them again."""
    root, workspace = pty_root
    (workspace / "AGENTS.md").write_text("Rules one.\n")
    base = [*PLAIN, *BASE]
    first = child(root, workspace, PIPY_TEST_HOLD="B", base=base)
    try:
        assert first.event()["event"] == "launch"
        ready = first.wait_for(b"(new store)")
        first.type("prompt A\r")
        answered = first.wait_for(b"answer-for A", after=ready)
        (workspace / "AGENTS.md").write_text("Rules two.\n")
        first.type("/reload\r")
        first.wait_for(durable_tui_transfer.RELOADED.encode(), after=answered)
        first.type("prompt B\r")
        assert first.event()["event"] == "inflight"
        os.kill(first.process.pid, signal.SIGKILL)
        assert first.process.wait(timeout=30) == -signal.SIGKILL
    finally:
        first.close()
    assert len(provider_bodies(root)) == 2

    second = child(root, workspace, "-c", base=base)
    try:
        assert second.event()["event"] == "launch"
        resumed = second.wait_for(b"answer-for B")
        second.type("prompt C\r")
        second.wait_for(b"answer-for C", after=resumed)
        second.type("\x04")
        assert second.exited() == 0
        text = second.captured().decode("utf-8", errors="replace")
    finally:
        second.close()
    assert text.count("answer-for B") == 1
    bodies = provider_bodies(root)
    assert len(bodies) == 4
    assert ["Rules two." in system(b) for b in bodies] == [False, True, True, True]
