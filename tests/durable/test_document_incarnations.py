"""Cold current reads at the same four entry cutoffs used by the Pi as-of forks."""

import json
from contextlib import closing
from pathlib import Path

from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

FIXTURE = (
    Path(__file__).parents[1] / "fixtures/durable/document-incarnations.expected.json"
)


def test_reopen_reads_the_current_incarnation_at_each_pi_fork_point(tmp_path):
    pi = json.loads(FIXTURE.read_text())
    doc = define_doc(
        "test.incarnation",
        1,
        "conversation",
        lambda: {"value": "initial"},
        history="rewindable",
        fork="asOf",
        checkpoint_when=lambda *_: False,
    )
    path = str(tmp_path / "documents.sqlite")
    with closing(Session(open_sqlite_storage(path, mode="create"))) as session:
        parent = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id

    def change(tx, stage):
        if stage == "retired":
            tx.retire_doc(doc, conversation_id=parent)
        else:
            tx.doc(doc, conversation_id=parent)["value"] = stage
        tx.append_entry(parent, {"kind": stage})

    current, ids, delta_counts = [], [], []
    for stage in ("old", "updated", "retired", "new", None):
        with closing(Session(open_sqlite_storage(path, mode="open"))) as reopened:
            snapshot = reopened.snapshot(doc, conversation_id=parent)
            current.append(snapshot.value.thaw()["value"] if snapshot else None)
            ids.append(snapshot.record.id if snapshot else None)
            delta_counts.append(snapshot.deltas_since_base if snapshot else None)
            if stage is not None:
                reopened.commit(lambda tx: change(tx, stage))

    assert current == pi["current"]
    assert current[1:] == pi["forks"]
    assert ids[1] == ids[2] and ids[1] != ids[4]
    assert delta_counts == [None, 0, 1, None, 0]
