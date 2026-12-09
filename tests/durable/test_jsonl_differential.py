"""DE40c. Compare all three stores after each call, including random reopens."""

import random
from contextlib import ExitStack, closing

from test_document_history import (
    base,
    conversation,
    copy_of,
    create,
    delta,
    retire,
    rewindable,
)
from test_memory_storage import (
    SESSION,
    address,
    create_document,
    document_query,
    entry,
    submission,
    task,
)

from pipy_harness.native.durable.jsonl import open_jsonl_storage
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import (
    ConversationQuery,
    EntryQuery,
    StorageWrite,
    SubmissionQuery,
    TaskQuery,
)


def random_batch(rng, step):
    number = rng.randrange(4)
    options = [
        entry(30 + rng.randrange(12), rng.choice((1, 2)), data={"step": step}),
        task(10 + number, rng.choice(("running", "pending", "terminal"))),
        submission(20 + number, f"request-{rng.randrange(4)}"),
        base(5, {"step": step, "n": -0.0}),
        delta(5, [["s", ["n"], step]]),
        conversation(1),  # always refused
    ]
    return [rng.choice(options)]


def workload(rng):
    yield [[conversation(1), conversation(2), create_document(5)]]
    for cycle in range(4):
        source = 100 + 2 * cycle
        yield [
            [create(rewindable(source), {"n": cycle})],
            [delta(source, [["s", ["n"], cycle + 1]])],
            [copy_of(rewindable(source + 1, conversation=2), source, "current")],
        ]
        for step in range(48):
            if step == 3:
                yield [[retire(source), retire(source + 1)]]
            else:
                yield [
                    random_batch(rng, cycle * 48 + step)
                    for _ in range(rng.randint(1, 3))
                ]
        yield [[task(10)], [conversation(1)], [delta(5, [])]]


def call(store, batches):
    receipts = []
    result = store.commit(batches, lambda index, seq: receipts.append((index, seq)))
    error = result.refused
    return (
        receipts,
        result.stored,
        (type(error), str(error)) if error is not None else None,
    )


def pages(scan, query):
    cursor = None
    seen = set()
    while True:
        page = scan(query, 2, cursor)
        yield page
        if page.next is None:
            return
        assert page.next not in seen
        seen.add(page.next)
        cursor = page.next


def snapshot(store, spans, seq):
    """Include cursor boundaries, exact lookups, request winners and historical reads."""
    state = [
        list(pages(store.scan_conversations, ConversationQuery({}))),
        list(pages(store.scan_tasks, TaskQuery({}))),
        list(pages(store.scan_submissions, SubmissionQuery({}))),
        list(pages(store.scan_documents, document_query(SESSION))),
        [store.conversation(id) for id in (1, 2)],
        [store.task(id) for id in range(10, 14)],
        [store.submission(id) for id in range(20, 24)],
        [store.submission_by_request(1, f"request-{n}") for n in range(4)],
        [store.entry(id) for id in range(30, 42)],
        store.document(5),
    ]
    for cid in (1, 2):
        state.append(
            list(pages(store.scan_entries, EntryQuery({"conversationId": cid})))
        )
        scope = {"kind": "conversation", "conversationId": cid}
        state.append(list(pages(store.scan_documents, document_query(scope))))
        for id, (start, end) in spans.items():
            if cid != 1 + id % 2:
                continue
            # Every retained point, including commits that didn't change this
            # document, and each half-open lifetime boundary.
            for point in range(start - 1, min(seq, end or seq) + 1):
                state.append(store.document(id, point))
                state.append(store.find_document(address("notes", scope), point))
                state.append(
                    list(pages(store.scan_documents, document_query(scope, at=point)))
                )
            state.append(store.document(id))
    return state


def test_seeded_batches_and_reopens_match_every_retained_point(tmp_path):
    rng = random.Random(0xDE40C)
    paths = [str(tmp_path / "sqlite"), str(tmp_path / "jsonl")]
    factories = [open_sqlite_storage, open_jsonl_storage]
    spans = {}
    seq = 0
    reopens = [0, 0]
    refused = set()
    with ExitStack() as stack:
        stores = [stack.enter_context(closing(MemoryStorage()))]
        for factory, path in zip(factories, paths, strict=True):
            stores.append(stack.enter_context(closing(factory(path, mode="create"))))
        for index, writes in enumerate(workload(rng)):
            batches = tuple(tuple(StorageWrite(w) for w in batch) for batch in writes)
            outcome = call(stores[0], batches)
            assert all(call(store, batches) == outcome for store in stores[1:]), index
            receipts, stored, error = outcome
            if error is not None:
                refused.add(stored)
            for batch_index, seq in receipts:
                for write in writes[batch_index]:
                    if (
                        write["type"] in ("document.create", "document.copy")
                        and write["record"]["id"] >= 100
                    ):
                        spans[write["record"]["id"]] = (seq, None)
                    if write["type"] == "document.retire":
                        id = write["id"]
                        spans[id] = (spans[id][0], seq)
            expected = snapshot(stores[0], spans, seq)
            for i, factory in enumerate(factories):
                assert snapshot(stores[i + 1], spans, seq) == expected, index
                if rng.randrange(20) == 0:
                    stores[i + 1].close()
                    stores[i + 1] = stack.enter_context(
                        closing(factory(paths[i], mode="open"))
                    )
                    reopens[i] += 1
                    assert snapshot(stores[i + 1], spans, seq) == expected, index
    assert index + 1 == 201 and len(spans) == 8
    assert all(end is not None for _, end in spans.values())
    assert {0, 1} <= refused and all(reopens)
