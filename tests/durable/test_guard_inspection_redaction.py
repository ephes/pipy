"""A damaged launch record cannot disclose its bytes or authorize an opener."""

import fcntl
import json
from contextlib import closing
from uuid import uuid4

import pytest
from task_migration_support import Rig, definition, sqlite_rows

from pipy_harness.durable_cli import durable_main
from pipy_harness.native.durable import bash_guard, ownership


@pytest.mark.parametrize(
    "record_size", [8, bash_guard._SLOT.size], ids=["torn", "invalid"]
)
def test_inspect_refuses_while_guard_is_held_with_damaged_record(
    tmp_path, capfd, record_size
):
    with closing(Rig("sqlite", tmp_path)) as rig:
        task = rig.create(definition("private.payload"), "private task input")
    original_rows = sqlite_rows(rig.path)
    lock = rig.path.with_name(rig.path.name + ownership.LOCK_SUFFIX)
    guard = rig.path.with_name(rig.path.name + ownership.GUARD_SUFFIX)
    arguments = ["inspect", "--store", str(rig.path), "--task", str(task)]
    with guard.open("rb") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous = uuid4()
        with lock.open("r+b") as records:
            records.seek(bash_guard._RECORDS_OFFSET)
            records.write(
                bash_guard._SLOT.pack(b"BG01", previous.bytes, 0, 123, 123, 0, 1)
            )
            records.write(b"PRIVATE!".ljust(record_size, b"x"))
        damaged = lock.read_bytes()
        assert durable_main(arguments) == 1
        out, err = capfd.readouterr()
        assert out == ""
        assert err.startswith("Durable command unavailable: store_guard_held.")
        assert "invocation=unknown" in err and str(previous) in err
        assert "retry the writable open" in err
        assert "PRIVATE!" not in err and "private task input" not in err
        assert len(err.encode()) <= bash_guard.DIAGNOSTIC_LIMIT
        assert lock.read_bytes() == damaged

    assert durable_main(arguments) == 0
    out, err = capfd.readouterr()
    assert err == ""
    (record,) = json.loads(out)["tasks"]
    assert record["task_id"] == task
    assert "private task input" not in out
    assert sqlite_rows(rig.path) == original_rows
