# DE16i follow-up: durable bash after host death

**Shipped in DE16i (2026-11-30).** On macOS and Linux, refuse store takeover while a
descendant still holds an inherited, store-specific lock. This gives the
DE16i grandchild a testable ownership boundary without a PID lookup or a new
dependency. Arbitrary bash can close the descriptor and keep writing. DE16
therefore retains an explicit limit for noncooperative tools, accepted on
2026-12-01.

*Situation before the guard (historical).* Bash starts a new session. Closing a running call kills the shell's process group,
waits for the shell and joins the worker before releasing the store. Host
SIGKILL skips that code. The original DE16i test killed only the host, waited
for an independent SQLite opener to **open and close**, then released the
grandchild to write a marker. With the guard, the current test requires that
open to be refused while the grandchild holds the guard. Two resumes preserve one interrupted, uncertain result and
one invocation. The receipt describes recovery. It tells us nothing about
which processes can still write. [DE16i evidence](../durable-tools.md#closing-a-running-posix-bash-tool-de16i)
· [DE16 acceptance](2026-10-19-durable-execution-plan.md)

## Mechanisms and their limits

| Mechanism | Guarantee and gap | Cost and distinguishing test |
| --- | --- | --- |
| Process group cleanup on reopen (both) | Serialize recovery before admitting an owner. Record shell PID, start time, boot identity, PGID and SID before allowing effects. A mismatch rules out signaling that leader. Even a match followed by numeric `killpg` races exit and PGID reuse. The leader can exit first. A group signal covers current members, and success does not establish exit. A session can contain multiple groups. A double fork alone preserves membership, while `setpgid` or `setsid` can leave the target group. | Needs a launch barrier, OS-specific identity lookup and independent evidence of quiescence. Refuse ambiguous recovery. Test a stale start time with a live decoy that must survive, a leaderless group and a detached writer. [kill(2)](https://man7.org/linux/man-pages/man2/kill.2.html) |
| Inherited pipe or lock FD (both) | An independent pipe reader sees EOF after the last writer closes. An anonymous pipe needs a surviving reader or broker across host death. A named lock sidecar lets any opener probe the same inode. A held lock blocks takeover across fork, exec and session changes **while inherited and held**. Closing, unlocking or exec with close-on-exec breaks that evidence. | One sidecar and FD per store, no service. An idle holder can block indefinitely. Test the same detached descendant holding and dropping its FD. [Darwin flock(2)](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man2/flock.2.html) · [Linux flock(2)](https://man7.org/linux/man-pages/man2/flock.2.html) |
| Parent-death signal (Linux) | A child can arm `PR_SET_PDEATHSIG(SIGKILL)` for death of its creating parent thread. Arm and recheck the expected parent before exec to cover early host death. Fork clears the setting in the child. Killing the shell leaves its grandchildren free to act. | Linux-specific launcher. Test host death on both sides of registration and release an independently gated grandchild after shell exit. [prctl semantics](https://man7.org/linux/man-pages/man2/PR_SET_PDEATHSIG.2const.html) |
| cgroup v2 (Linux) | Put the command in a dedicated subtree before its first user instruction. Fork and `setsid` preserve membership. On recovery, a trusted manager writes `cgroup.kill` and waits for `cgroup.events` to report `populated 0` before takeover. Requires stable subtree identity, exclusive admission and a tool unable to migrate out. Effects before cleanup or already delegated to outside services survive. | Requires a suitably delegated hierarchy with kill support. Test a double-forked, detached writer on that hierarchy, then test refusal when cleanup cannot establish emptiness. [Kernel cgroup v2 interface](https://docs.kernel.org/admin-guide/cgroup-v2.html) |
| kqueue `EVFILT_PROC/NOTE_EXIT` (macOS) | A surviving supervisor registered on the live host before launch learns of its exit. It must separately stop the tool and hold off takeover through cleanup. Host or shell exit provides no descendant-exit evidence. A late subscription by numeric PID can miss the original process. | Extra supervisor and startup handshake. Kill the host on either side of registration and kill the supervisor with a detached writer still alive. [Apple kqueue(2)](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man2/kqueue.2.html) |
| Fenced working copy (both) | Confine the whole command tree to private writable staging. Only the current owner may publish a sealed snapshot under the lease. Old descendants may dirty abandoned staging. The authoritative workspace stays protected if the OS also denies direct access via absolute paths, links, inherited writable FDs and outside helpers. | Requires platform-specific confinement, staging space and crash-safe publication. Test a detached writer across takeover and an attempted direct write to the original. Network and other external effects need their own fence. |

## First implementation slice and acceptance

1. In `src/pipy_harness/native/durable/ownership.py`, reserve a second
   never-replaced private sidecar under the existing path and inode checks.
   Every writable opener must acquire its nonblocking exclusive flock before
   receiving the store lease or opening SQLite. Keep it for the owner's
   lifetime. Release this guard only by closing FD copies. An explicit
   `LOCK_UN` on any duplicate would also release the descendant's guard.
   Preserve DE03's separate, close-on-exec database ownership lock.
2. Pass only the guard through the SQLite-backed durable tool context in
   `native/durable/tool_execution.py` to the model-visible shell's
   `Popen(pass_fds=...)` in `native/tools/bash.py`. Acquire before spawn so
   death on either side of fork leaves no registration window. Keep the FD
   close-on-exec on other launches and close incidental copies in host fork
   children. Scope the guarantee to invocations and openers using this
   protocol on the same supported local filesystem.
   Preserve background jobs on normal completion. After output EOF,
   `_stream_output` waits for the shell without signaling its group. A job
   that redirects stdout and stderr can therefore outlive the call and hold
   the guard after a clean store close. On guard contention, report that the
   store guard is held and a background job may still be running. Wait for
   the job to finish or stop the known job, then retry the writable open.
3. Extend `tests/durable/test_product_process.py` on macOS and Linux. At
   the existing ready barrier, SIGKILL only the host. Require the independent
   opener to report busy while the grandchild holds the guard. Release the
   effect gate, await EOF on `ready` and check the marker. The waiting shell
   may still hold a guard copy. Retry writable reopen only on guard contention
   until it succeeds or a 15-second monotonic deadline expires. Fail on timeout
   or any other error. Resume twice and require one start and the same uncertain receipt.
   Keep the live-close cases green. An in-group grandchild can hold its
   guard copy briefly after live close reaps the shell, so a writable reopen
   right after live close uses the same bounded guard-contention retry; add
   an acceptance case that reopens immediately after a live close. Add a detached case where the shell has
   exited, so only the surviving writer can account for refusal. In its paired
   control the writer closes the guard first: demonstrate successful takeover
   followed by a write. Use pipe barriers and bounded waits in both cases.
4. In a normally completed call, leave a gated background job holding the
   guard with stdout and stderr redirected. Cleanly close the store and
   require a writable reopen in the same host to report the guard diagnostic
   while the job is gated. Release the job to exit and require reopen to
   succeed within the same retry bound.

A standalone macOS arm64 probe on 2026-11-30 observed both detached outcomes
with a real flock. After shell exit and host SIGKILL, an independent open
returned busy with the FD held and acquired the lock with it dropped. In both
runs the orphan then wrote its gated marker. This was a kernel probe.
Product-level acceptance on both platforms belongs to the proposed slice.

**Explicit limit (2026-12-01).** Pi durable 1.5.0 has no store guard and the
same limit. The DE16/P10 checklist records it as documented behaviour. On
2026-12-01 it was accepted as a known limit for DE16.
`tests/durable/test_product_process.py::test_bash_writer_dropping_guard_acts_after_takeover_and_stays_uncertain`
pins it: the running call's shell closes its guard and survives host SIGKILL.
The first writable reopen succeeds. The new owner settles the call as
interrupted and uncertain, and the old writer still acts while that owner holds
the store. Two resumes keep one start and the same receipt.
[Pi comparison](2026-11-30-durable-de16-remainder-slices.md#de16p10-acceptance-checklist-2026-12-01)

**What the guard does not establish.** Detection postpones takeover. The old process can
still write between host death and the next owner, and a free guard proves only
that the lock is free. Uninstrumented launches, ordinary helpers that close
extra FDs, and same-user commands that unlock or replace the guard can all
outlive takeover. Keep unrestricted bash effects uncertain and ineligible for
automatic replay. A general claim about absence of unowned mutations requires
enforced isolation of the effect destination or a stronger execution boundary
covering every writer. That goes beyond Pi parity. DE16 keeps the inherited store guard that DE16i
ships. Because the guard-dropping writer limit was accepted on 2026-12-01, no
stronger execution boundary is planned for DE16.
