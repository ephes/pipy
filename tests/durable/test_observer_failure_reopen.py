"""Join the host's R15-4 publication to the physical SQLite entry receipt."""

import json
from contextlib import closing
from pathlib import Path

import pytest
from task_migration_support import ObservedStorage

from pipy_harness.native.durable.session_core import CommitCallback, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery


@pytest.mark.parametrize("lost_ack", [False, True], ids=["stored", "lost-ack"])
def test_observed_entry_survives_the_failed_session(tmp_path, lost_ack):
    path = str(tmp_path / "observer.sqlite")
    store = ObservedStorage(open_sqlite_storage(path, mode="create"))
    events = []
    observer_error = RuntimeError("own observer failed")
    storage_error = RuntimeError("lost acknowledgement")

    sources = {observer_error: "observer", storage_error: "storage"}
    publications = []

    def fail_observer(_publication):
        events.append("own")
        raise observer_error

    def host(publication):
        events.append("host")
        publications.append(publication)

    def fail_after_store(_writes):
        raise storage_error

    def report(value):
        events.append(f"{value.kind}:{sources[value.error]}")

    with closing(Session(store, on_report=report)) as session:
        conversation = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        session._follow_commits(fail_observer)
        session.observe_commits(CommitCallback(host))

        def append(tx):
            return tx.append_entry(conversation, {"kind": "note", "data": {"n": 7}}).id

        if lost_ack:
            store.after_commit = fail_after_store
            with pytest.raises(RuntimeError) as raised:
                session.commit(append)
            assert raised.value is storage_error
            returned = None
        else:
            returned = session.commit(append)
        end = session.wait_closed(timeout=5)
        assert end.kind == "failed"

    (publication,) = publications
    writes = [change.to_tree() for change in publication.changes]
    (entry,) = [write["value"] for write in writes if write["type"] == "entry"]
    with closing(open_sqlite_storage(path, mode="open")) as reopened:
        lookup = reopened.entry(entry["id"], conversation_id=conversation)
        assert lookup is not None and lookup.commit_seq == publication.seq
        assert lookup.entry.to_tree() == entry
        page = reopened.scan_entries(EntryQuery({"conversationId": conversation}), 2)
        assert [row.to_tree() for row in page.items] == [entry]

    fixture = (
        Path(__file__).parents[1]
        / "fixtures/durable/observer-failure-reopen.expected.json"
    )
    pi = json.loads(fixture.read_text())["lostAck" if lost_ack else "stored"]
    if lost_ack:
        # Pi reports the own listener error before its host microtask runs.
        assert pi["events"] == [
            "own",
            "listener_error:observer",
            "host",
            "storage_failed:storage",
        ]
        assert events == [
            "own",
            "host",
            "listener_error:observer",
            "storage_failed:storage",
        ]
    else:
        assert events == pi["events"]
    assert returned == pi["returned"]
    assert [end.kind, sources[end.error]] == pi["end"]
    assert entry == pi["entry"]
    assert lookup.commit_seq == pi["seq"]
