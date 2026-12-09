"""Presentation of the durable writer's conversation tree and fork choices."""

from __future__ import annotations

from dataclasses import dataclass

from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.durable.completed_values import CompletedSnapshot
from pipy_harness.native.durable.conversation_tree import Branch
from pipy_harness.sdk import DurableProductSession


@dataclass(frozen=True, slots=True)
class ForkChoice:
    entry_id: int
    before: int | None
    text: str

    @property
    def label(self) -> str:
        # Keep equal/multiline prompts distinguishable. The modal sanitizes labels.
        return f"{self.entry_id}  {' '.join(self.text[:120].split())}"


def fork_choices(snapshot: CompletedSnapshot) -> list[ForkChoice]:
    choices = []
    for message in reversed(snapshot.messages):
        value = message.decode()
        if isinstance(value, AgentUserMessage):
            choices.append(
                ForkChoice(
                    message.entry_id, message.previous_entry_id, value.content.value
                )
            )
    return choices


def _branch_line(role: str, branch: Branch) -> str:
    line = f"{role} conversation {branch.id}"
    if branch.parent:
        line += f" from {branch.parent.conversation_id} at entry {branch.parent.at}"
    active = branch.active
    span = (
        "empty"
        if active.latest is None
        else f"{active.start or 'first'}..{active.latest}"
    )
    if active.marker is not None:
        span += f", marker {active.marker}"
    return f"{line} (active: {span})."


async def tree_lines(product: DurableProductSession) -> list[str]:
    tree = await product.tree()
    lines = []
    for branch in tree.path:
        if branch.id == tree.branch.id:
            role = "Current" if branch.parent else "Current root"
        else:
            role = "Ancestor" if branch.parent else "Root"
        lines.append(_branch_line(role, branch))
    page = tree.children
    if not page.items:
        lines.append("No fork children.")
    while True:
        lines.extend(_branch_line("Child", child) for child in page.items)
        if page.next is None:
            return lines
        page = await product.children(cursor=page.next)
