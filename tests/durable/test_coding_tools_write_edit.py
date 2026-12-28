"""DE33d: durable ``write`` and ``edit`` on the environment, and the queue.

Ported from Pi durable 1.5.0 (pin ``f9a26365``) ``test/tools.test.ts``
"write" and "edit" (``write.ts``, ``edit.ts``, ``file-mutation-queue.ts``):
the tools reach the file only through the call's environment and serialize
mutations of one file by file-system id and canonical path. Pi runs the
calls as promises; here each call runs on its own thread, as native tools
do, and Pi's ``delay(20)`` checks wait a little longer.
"""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from pipy_harness.native.durable.coding_tools.edit import edit_content
from pipy_harness.native.durable.coding_tools.edit_diff import Edit
from pipy_harness.native.durable.coding_tools.file_tools import (
    EDIT_SCHEMA,
    WRITE_SCHEMA,
    create_edit_tool,
    create_write_tool,
)
from pipy_harness.native.durable.coding_tools.mutation_queue import (
    mutation_key,
    pending_keys,
    with_file_mutation_queue,
)
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.results import get_or_throw
from pipy_harness.native.tools.base import (
    ToolArgumentError,
    ToolRequest,
    make_tool_request_id,
    validate_arguments,
)
from pipy_harness.native.tools.foreign_schema import validate_foreign_arguments

WAIT = 0.2


class Context:
    """The tool context a call sees: environment, cancel event, diagnostics."""

    def __init__(self, env, cancel=None):
        self.env = env
        self.cancel_event = cancel
        self.workspace_root = Path(env.cwd) if env is not None else Path("/")
        self.diagnostics: list[tuple[str, str, str | None]] = []

    def report_diagnostic(self, *, severity, message, code=None):
        self.diagnostics.append((severity, message, code))


def run(tool, arguments, env, cancel=None):
    """Run ``tool`` as the executor does; the result and its diagnostics."""
    prepare = getattr(tool, "prepare_arguments", None)
    prepared = prepare(arguments) if prepare is not None else arguments
    request = ToolRequest(make_tool_request_id(), tool.definition.name, prepared)
    context = Context(env, cancel)
    result = tool.invoke(request, context)
    return SimpleNamespace(
        text=result.output_text,
        is_error=result.is_error,
        details=result.details,
        diagnostics=context.diagnostics,
    )


def failed(result, message):
    assert result.is_error, result
    assert result.text == ""
    assert result.diagnostics == [("error", message, "tool_error")]
    return True


def env_at(tmp_path, cls=LocalExecutionEnv):
    return cls(cwd=str(tmp_path))


def read(env, path):
    return get_or_throw(env.read_text_file(path))


@pytest.fixture(name="pool")
def pool_fixture():
    with ThreadPoolExecutor(max_workers=4) as pool:
        yield pool
    assert pending_keys() == ()


class SlowRead(LocalExecutionEnv):
    def read_text_file(self, path, *, cancel=None):
        time.sleep(0.05)
        return super().read_text_file(path, cancel=cancel)


class BlockingWrite(LocalExecutionEnv):
    """Pi ``BlockingWriteExecutionEnv``: the write of ``first\\n`` waits."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.first_write_started = threading.Event()
        self.finish_first_write = threading.Event()
        self.second_write_started = threading.Event()

    def write_file(self, path, content, *, cancel=None):
        if content == "first\n":
            self.first_write_started.set()
            assert self.finish_first_write.wait(10)
        elif content == "second\n":
            self.second_write_started.set()
        return super().write_file(path, content, cancel=cancel)


class BlockingEdit(LocalExecutionEnv):
    """Pi ``BlockingEditExecutionEnv``: the first edit's write waits and
    then writes even though its call was aborted meanwhile."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.first_started = threading.Event()
        self.finish_first = threading.Event()
        self.first_settled = threading.Event()
        self.second_started = threading.Event()

    def write_file(self, path, content, *, cancel=None):
        if content == "ALPHA\nbeta\n":
            self.first_started.set()
            assert self.finish_first.wait(10)
            result = super().write_file(path, content)
            self.first_settled.set()
            return result
        if content in ("ALPHA\nBETA\n", "alpha\nBETA\n"):
            self.second_started.set()
        return super().write_file(path, content, cancel=cancel)


def test_fail_with_an_ordinary_error_when_no_environment_is_configured():
    for tool, arguments in (
        (create_write_tool(), {"path": "x", "content": ""}),
        (
            create_edit_tool(),
            {"path": "x", "edits": [{"oldText": "a", "newText": "b"}]},
        ),
    ):
        assert failed(
            run(tool, arguments, None), "No execution environment is configured"
        )


def check(definition, arguments):
    validate = (
        validate_foreign_arguments
        if definition.schema_mode == "foreign"
        else validate_arguments
    )
    return validate(
        tool_name=definition.name, schema=definition.input_schema, arguments=arguments
    )


def test_schemas_are_pis_open_objects():
    write, edit = create_write_tool(), create_edit_tool()
    assert write.definition.input_schema is WRITE_SCHEMA
    assert edit.definition.input_schema is EDIT_SCHEMA
    # Pi's JSON (no ``additionalProperties``), so the definitions are
    # foreign and further properties are taken, as in Pi (DE33g).
    assert write.definition.schema_mode == edit.definition.schema_mode == "foreign"
    assert check(write.definition, {"path": "p", "content": "c", "extra": 1}) == {
        "path": "p",
        "content": "c",
        "extra": 1,
    }
    with pytest.raises(ToolArgumentError):
        check(write.definition, {"path": "p"})
    edits = {"path": "p", "edits": [{"oldText": "a", "newText": "b", "note": 1}]}
    assert check(edit.definition, edits)["edits"][0]["oldText"] == "a"


# -- write ---------------------------------------------------------------------


def test_writes_files_and_creates_parent_directories(tmp_path):
    env = env_at(tmp_path)
    result = run(
        create_write_tool(), {"path": "nested/dir/file.txt", "content": "hello"}, env
    )
    assert not result.is_error
    assert result.text == "Successfully wrote to nested/dir/file.txt"
    assert result.diagnostics == []
    assert read(env, "nested/dir/file.txt") == "hello"


@pytest.mark.parametrize("name", ["@at.txt", "my\u00a0file.txt", "Shot 1\u202fAM.txt"])
def test_write_takes_the_name_as_written(tmp_path, name):
    env = env_at(tmp_path)
    sibling = name.lstrip("@").replace("\u00a0", " ").replace("\u202f", " ")
    (tmp_path / sibling).write_text("sibling")
    result = run(create_write_tool(), {"path": name, "content": "x"}, env)
    assert result.text == f"Successfully wrote to {name}"
    assert (tmp_path / name).read_text() == "x"
    assert (tmp_path / sibling).read_text() == "sibling"


def test_write_never_picks_an_existing_variant(tmp_path):
    env = env_at(tmp_path)
    (tmp_path / "Shot 1\u202fAM.txt").write_text("shot")
    run(create_write_tool(), {"path": "Shot 1 AM.txt", "content": "new"}, env)
    assert (tmp_path / "Shot 1\u202fAM.txt").read_text() == "shot"
    assert (tmp_path / "Shot 1 AM.txt").read_text() == "new"


def test_edit_finds_another_spelling_and_names_it(tmp_path):
    env = env_at(tmp_path)
    (tmp_path / "a b.md").write_text("before")
    edits = [{"oldText": "before", "newText": "after"}]
    result = run(create_edit_tool(), {"path": "a\u3000b.md", "edits": edits}, env)
    assert result.text == "Successfully replaced 1 block(s) in a b.md."
    assert "a b.md" in result.details["patch"]
    assert "\u3000" not in result.details["patch"]
    assert (tmp_path / "a b.md").read_text() == "after"


def test_write_encodes_a_lone_surrogate_as_node_does(tmp_path):
    env = env_at(tmp_path)
    run(create_write_tool(), {"path": "s.txt", "content": "a\ud800b\U0001f600"}, env)
    assert (tmp_path / "s.txt").read_bytes() == "a�b\U0001f600".encode()


def test_write_reports_an_environment_error_with_its_message(tmp_path):
    env = env_at(tmp_path)
    (tmp_path / "dir").mkdir()
    result = run(create_write_tool(), {"path": "dir", "content": "x"}, env)
    assert result.is_error and result.diagnostics[0][2] == "tool_error"
    message = result.diagnostics[0][1]
    assert message == get_or_throw_message(env.write_file("dir", "x"))


def get_or_throw_message(result):
    try:
        get_or_throw(result)
    except Exception as error:  # noqa: BLE001 - the error's own text
        return str(error)
    raise AssertionError("expected an error")


def test_keeps_the_mutation_queue_locked_until_an_aborted_write_settles(tmp_path, pool):
    env = env_at(tmp_path, BlockingWrite)
    tool = create_write_tool()
    cancel = threading.Event()
    first = pool.submit(
        run, tool, {"path": "file.txt", "content": "first\n"}, env, cancel
    )
    assert env.first_write_started.wait(10)
    cancel.set()
    second = pool.submit(run, tool, {"path": "file.txt", "content": "second\n"}, env)
    time.sleep(WAIT)
    assert not env.second_write_started.is_set()
    env.finish_first_write.set()
    # The environment's write sees the abort first and answers ``aborted``.
    aborted = first.result(10)
    assert aborted.is_error and aborted.diagnostics[0][2] == "tool_error"
    assert not second.result(10).is_error
    assert read(env, "file.txt") == "second\n"


def test_a_call_aborted_while_it_waits_gives_up_in_its_turn(tmp_path, pool):
    env = env_at(tmp_path, BlockingWrite)
    tool = create_write_tool()
    first = pool.submit(run, tool, {"path": "file.txt", "content": "first\n"}, env)
    assert env.first_write_started.wait(10)
    cancel = threading.Event()
    second = pool.submit(
        run, tool, {"path": "file.txt", "content": "second\n"}, env, cancel
    )
    time.sleep(WAIT)
    cancel.set()
    assert not second.done()
    env.finish_first_write.set()
    assert not first.result(10).is_error
    assert failed(second.result(10), "Operation aborted")
    assert not env.second_write_started.is_set()
    assert read(env, "file.txt") == "first\n"


def test_a_call_aborted_before_it_starts_takes_no_slot(tmp_path):
    env = env_at(tmp_path)
    cancel = threading.Event()
    cancel.set()
    # Resolving the key meets the abort first: the environment's message,
    # as Pi's ``canonical`` throws the environment's error.
    for tool, arguments in (
        (create_write_tool(), {"path": "f.txt", "content": "x"}),
        (
            create_edit_tool(),
            {"path": "f.txt", "edits": [{"oldText": "a", "newText": "b"}]},
        ),
    ):
        assert failed(run(tool, arguments, env, cancel), "aborted")
    assert not (tmp_path / "f.txt").exists()
    assert pending_keys() == ()


# -- edit ----------------------------------------------------------------------


def test_applies_disjoint_edits_and_returns_both_diff_formats(tmp_path):
    env = env_at(tmp_path)
    original = "alpha\nbeta\ngamma\ndelta\n"
    get_or_throw(env.write_file("edit.txt", original))
    edits = [
        {"oldText": "alpha\n", "newText": "ALPHA\n"},
        {"oldText": "gamma\n", "newText": "GAMMA\n"},
    ]
    result = run(create_edit_tool(), {"path": "edit.txt", "edits": edits}, env)
    assert result.text == "Successfully replaced 2 block(s) in edit.txt."
    expected = edit_content(
        original, [Edit("alpha\n", "ALPHA\n"), Edit("gamma\n", "GAMMA\n")], "edit.txt"
    )
    assert result.details == dict(expected.details)
    assert "ALPHA" in result.details["diff"] and "GAMMA" in result.details["diff"]
    assert result.details["patch"] == (
        "--- edit.txt\n+++ edit.txt\n@@ -1,4 +1,4 @@\n-alpha\n+ALPHA\n beta\n"
        "-gamma\n+GAMMA\n delta\n"
    )
    assert read(env, "edit.txt") == "ALPHA\nbeta\nGAMMA\ndelta\n"


def test_repairs_edits_sent_as_a_json_string_a_single_object_or_a_pair():
    prepare = create_edit_tool().prepare_arguments
    edit = {"oldText": "a", "newText": "b"}
    as_string = {"path": "f", "edits": '[{"oldText":"a","newText":"b"}]'}
    assert prepare(as_string) == {"path": "f", "edits": [edit]}
    assert as_string["edits"] == '[{"oldText":"a","newText":"b"}]'
    assert prepare({"path": "f", "edits": '{"oldText":"a","newText":"b"}'}) == {
        "path": "f",
        "edits": [edit],
    }
    assert prepare({"path": "f", "edits": edit}) == {"path": "f", "edits": [edit]}
    assert prepare({"path": "f", "edits": [edit], "oldText": "c", "newText": "d"}) == {
        "path": "f",
        "edits": [edit, {"oldText": "c", "newText": "d"}],
    }
    assert prepare({"path": "f", "edits": "not json"}) == {
        "path": "f",
        "edits": "not json",
    }


def test_matches_all_edits_against_the_original_and_rejects_overlaps(tmp_path):
    env = env_at(tmp_path)
    get_or_throw(env.write_file("edit.txt", "one\ntwo\nthree\n"))
    result = run(
        create_edit_tool(),
        {
            "path": "edit.txt",
            "edits": [
                {"oldText": "one\ntwo\n", "newText": "ONE\nTWO\n"},
                {"oldText": "two\nthree\n", "newText": "TWO\nTHREE\n"},
            ],
        },
        env,
    )
    assert result.is_error and "overlap" in result.diagnostics[0][1]
    assert read(env, "edit.txt") == "one\ntwo\nthree\n"


def test_rejects_missing_and_duplicate_target_text(tmp_path):
    env = env_at(tmp_path)
    get_or_throw(env.write_file("edit.txt", "foo foo foo"))
    tool = create_edit_tool()
    missing = run(
        tool, {"path": "edit.txt", "edits": [{"oldText": "bar", "newText": "baz"}]}, env
    )
    assert missing.is_error
    assert missing.diagnostics[0][1].startswith("Could not find the exact text")
    duplicate = run(
        tool, {"path": "edit.txt", "edits": [{"oldText": "foo", "newText": "bar"}]}, env
    )
    assert duplicate.is_error
    assert duplicate.diagnostics[0][1].startswith("Found 3 occurrences")
    assert read(env, "edit.txt") == "foo foo foo"


def test_edit_refuses_empty_edits_missing_files_and_directories(tmp_path):
    env = env_at(tmp_path)
    tool = create_edit_tool()
    (tmp_path / "dir").mkdir()
    (tmp_path / "dirlink").symlink_to("dir")
    assert failed(
        run(tool, {"path": "x", "edits": []}, env),
        "Edit tool input is invalid. edits must contain at least one replacement.",
    )
    one = [{"oldText": "a", "newText": "b"}]
    assert failed(
        run(tool, {"path": "gone.txt", "edits": one}, env),
        "Could not edit file: gone.txt. Error code: not_found.",
    )
    assert failed(
        run(tool, {"path": "dir", "edits": one}, env),
        "Could not edit file: dir. Path is not a file.",
    )
    # A link to a directory passes the kind check and fails the read.
    assert failed(
        run(tool, {"path": "dirlink", "edits": one}, env),
        "Could not edit file: dirlink. Error code: is_directory.",
    )


def test_keeps_the_mutation_queue_locked_until_an_aborted_edit_write_settles(
    tmp_path, pool
):
    env = env_at(tmp_path, BlockingEdit)
    get_or_throw(env.write_file("file.txt", "alpha\nbeta\n"))
    tool = create_edit_tool()
    cancel = threading.Event()
    first = pool.submit(
        run,
        tool,
        {"path": "file.txt", "edits": [{"oldText": "alpha", "newText": "ALPHA"}]},
        env,
        cancel,
    )
    assert env.first_started.wait(10)
    cancel.set()
    second = pool.submit(
        run,
        tool,
        {"path": "file.txt", "edits": [{"oldText": "beta", "newText": "BETA"}]},
        env,
    )
    time.sleep(WAIT)
    assert not env.second_started.is_set()
    env.finish_first.set()
    assert failed(first.result(10), "Operation aborted")
    assert not second.result(10).is_error
    assert env.first_settled.is_set()
    assert read(env, "file.txt") == "ALPHA\nBETA\n"


def test_serializes_concurrent_edits_through_canonical_and_symlink_paths(
    tmp_path, pool
):
    env = env_at(tmp_path, SlowRead)
    get_or_throw(env.write_file("target.txt", "alpha\nbeta\ngamma\n"))
    (tmp_path / "link.txt").symlink_to("target.txt")
    tool = create_edit_tool()
    futures = [
        pool.submit(
            run,
            tool,
            {"path": "target.txt", "edits": [{"oldText": "alpha", "newText": "ALPHA"}]},
            env,
        ),
        pool.submit(
            run,
            tool,
            {"path": "link.txt", "edits": [{"oldText": "beta", "newText": "BETA"}]},
            env,
        ),
    ]
    assert [f.result(10).is_error for f in futures] == [False, False]
    assert read(env, "target.txt") == "ALPHA\nBETA\ngamma\n"
    assert (tmp_path / "link.txt").is_symlink()


def test_serializes_edits_of_one_file_across_environment_objects(tmp_path, pool):
    first, second = env_at(tmp_path, SlowRead), env_at(tmp_path, SlowRead)
    get_or_throw(first.write_file("file.txt", "alpha\nbeta\n"))
    tool = create_edit_tool()
    futures = [
        pool.submit(
            run,
            tool,
            {"path": "file.txt", "edits": [{"oldText": "alpha", "newText": "ALPHA"}]},
            first,
        ),
        pool.submit(
            run,
            tool,
            {"path": "file.txt", "edits": [{"oldText": "beta", "newText": "BETA"}]},
            second,
        ),
    ]
    assert [f.result(10).is_error for f in futures] == [False, False]
    assert read(first, "file.txt") == "ALPHA\nBETA\n"


def test_serializes_a_new_file_created_through_a_symlinked_directory(tmp_path, pool):
    env = env_at(tmp_path, BlockingWrite)
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    tool = create_write_tool()
    first = pool.submit(run, tool, {"path": "link/new.txt", "content": "first\n"}, env)
    assert env.first_write_started.wait(10)
    second = pool.submit(
        run, tool, {"path": "real/new.txt", "content": "second\n"}, env
    )
    time.sleep(WAIT)
    assert not env.second_write_started.is_set()
    env.finish_first_write.set()
    assert not first.result(10).is_error and not second.result(10).is_error
    assert read(env, "real/new.txt") == "second\n"


def test_keys_a_missing_file_whose_name_contains_a_backslash_like_the_created_file(
    tmp_path, pool
):
    env = env_at(tmp_path)
    created, release = threading.Event(), threading.Event()
    entered = threading.Event()

    def hold():
        get_or_throw(env.write_file("a\\b.txt", "first\n"))
        created.set()
        assert release.wait(10)

    first = pool.submit(with_file_mutation_queue, env, "a\\b.txt", hold)
    assert created.wait(10)
    second = pool.submit(with_file_mutation_queue, env, "a\\b.txt", entered.set)
    time.sleep(WAIT)
    assert not entered.is_set()
    release.set()
    first.result(10), second.result(10)
    assert entered.is_set()


def test_keys_a_missing_file_by_its_canonical_parent(tmp_path):
    env = env_at(tmp_path)
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    real = os.path.realpath(tmp_path / "real")
    assert mutation_key(env, "link/missing/deeper.txt") == (
        f"local\0{real}/missing/deeper.txt"
    )
    get_or_throw(env.write_file("real/present.txt", ""))
    assert mutation_key(env, "link/present.txt") == f"local\0{real}/present.txt"


def test_does_not_serialize_the_same_path_on_different_file_systems(tmp_path, pool):
    class Other(BlockingWrite):
        @property
        def id(self):
            return "other"

    local, other = env_at(tmp_path, BlockingWrite), env_at(tmp_path, Other)
    tool = create_write_tool()
    blocked: Future = pool.submit(
        run, tool, {"path": "file.txt", "content": "first\n"}, local
    )
    assert local.first_write_started.wait(10)
    done = run(tool, {"path": "file.txt", "content": "second\n"}, other)
    assert not done.is_error and other.second_write_started.is_set()
    local.finish_first_write.set()
    assert not blocked.result(10).is_error


def test_edits_regular_files_through_symlinks(tmp_path):
    env = env_at(tmp_path)
    get_or_throw(env.write_file("target.txt", "before\n"))
    (tmp_path / "link.txt").symlink_to("target.txt")
    run(
        create_edit_tool(),
        {"path": "link.txt", "edits": [{"oldText": "before", "newText": "after"}]},
        env,
    )
    assert read(env, "target.txt") == "after\n"
    assert (tmp_path / "link.txt").is_symlink()


def test_preserves_bom_and_crlf_line_endings(tmp_path):
    env = env_at(tmp_path)
    get_or_throw(env.write_file("edit.txt", "﻿one\r\ntwo\r\n"))
    run(
        create_edit_tool(),
        {"path": "edit.txt", "edits": [{"oldText": "two", "newText": "TWO"}]},
        env,
    )
    assert read(env, "edit.txt") == "﻿one\r\nTWO\r\n"
