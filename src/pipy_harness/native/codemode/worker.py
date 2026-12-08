"""Codemode worker: the only pipy code that imports ``wasmtime``.

The host never imports this module. It runs it as a standalone script,
``<pipy's interpreter> -I <path to this file> <mode> ...``, in a fresh process
group. It is run by path rather than with ``-m`` so that the worker does not
import the ``pipy_harness`` package, whose eager imports cost far more than the
whole worker startup budget. It therefore depends on the standard library and
``wasmtime`` only; ``-I`` keeps the script directory and user site out of
``sys.path``.

Modes:

``selftest``
    Reads one JSON line ``{"runtime_dir": str, "cache_dir": str}`` from
    stdin, checks that ``wasmtime`` imports, that ``python.wasm`` matches the
    installed manifest, that the compiled ``.cwasm`` cache deserializes under
    the exact engine configuration (recompiling on any mismatch), and that the
    module instantiates. It writes exactly one JSON line to stdout and never
    runs the guest's ``_start``, so no script runs anywhere.

``run <status fd> <request JSON>``
    Runs one script in a fresh guest: ``python -I -S -B -c <prelude>``
    (:mod:`prelude`, read from this directory) under CPython-on-WASI. The
    request is ``{"runtime_dir", "cache_dir", "memory_bytes", "cpu_seconds",
    "host_pid"}``.
    The guest gets this process's stdin, stdout and stderr, which carry the
    script protocol described in :mod:`prelude`; the worker itself never
    reads or writes them. The guest's environment is set explicitly (empty),
    its argv is fixed, and its only preopen is the runtime's stdlib, read-only
    at ``/lib`` (a ``lib`` that is a symlink is refused). There is no writable
    preopen. Guest memory is capped by the ``Store`` limit; ``cpu_seconds`` is
    an epoch-deadline backstop (10 ms ticks, counted from the monotonic clock
    so a slow ticker cannot stretch it, and in wall time, so time blocked on
    the host counts too).

    The worker must be a child of ``host_pid``, and while the guest runs it
    exits at once (status 4, no report) when its parent changes: a host that
    was SIGKILLed cannot reap it, so it must not live on until the backstop.

    With ``"deterministic": {"started_at", "seed", "clock_fd"}`` in the
    request the run is deterministic (DE35a): the worker defines the WASI
    ``clock_time_get`` and ``random_get`` imports itself over wasmtime's
    (:class:`VirtualClock`, :class:`RandomStream`), the guest gets the extra
    argv entry ``deterministic`` (its prelude removes it), and ``ready``
    carries the run's ``fingerprint``. ``clock_fd`` is the read end of a
    pipe on which the host writes the clock value of each result it
    delivers, one decimal number of milliseconds per line, before it writes
    the result to the guest.

    The worker reports its own status on the private fd, which the guest
    cannot reach (WASI only exposes the preopens and stdio): one
    ``{"type": "ready", "backend", "wasmtime", "runtime_sha256"}`` line just
    before the script starts, then ``{"type": "exit", "reason", "code"?,
    "detail"?}`` with ``reason`` one of ``ok`` (the guest exited with status
    0), ``trap-interrupt`` (the CPU backstop fired), ``trap-stack`` (wasm stack
    exhausted) or ``error`` (setup failed, the guest exited non-zero, or any
    other trap). A setup failure sends ``exit`` without ``ready``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import wasmtime

BACKEND = "wasi"
PRELUDE_PATH = Path(__file__).with_name("prelude.py")
GUEST_STDLIB = "/lib"
EPOCH_TICK_SECONDS = 0.01
EXIT_ORPHANED = 4
WASM32_MEMORY_MAX = 4 * 1024**3
CPU_SECONDS_MAX = 25 * 24 * 3600.0
MANIFEST_NAME = "manifest.json"
# Bump when anything changes what a deterministic run's script sees for the
# same start and results: the clock, the random stream, the reply framing.
DETERMINISTIC_VERSION = 1
DETERMINISTIC_ARG = "deterministic"
RANDOM_DOMAIN = b"pipy-codemode-random\0"
CLOCK_REALTIME = 0
WASI_ESUCCESS = 0
WASI_EFAULT = 21
CLOCK_LINE_LIMIT = 64
RANDOM_BLOCK = 32
RANDOM_CHUNK = 64 * 1024
U32 = 0xFFFFFFFF
WASM_NAME = "python.wasm"

# Every engine setting that changes generated code or its host contract. The
# settings are part of the compiled-cache key, so changing one here forces a
# recompile instead of deserializing code built for another configuration.
ENGINE_SETTINGS: dict[str, Any] = {"epoch_interruption": True}


def build_engine() -> wasmtime.Engine:
    import wasmtime

    config = wasmtime.Config()
    config.epoch_interruption = ENGINE_SETTINGS["epoch_interruption"]
    return wasmtime.Engine(config)


def wasmtime_version() -> str:
    return metadata.version("wasmtime")


def cache_key(wasm_sha256: str, version: str) -> dict[str, Any]:
    """Return everything a compiled module depends on."""

    return {
        "wasmtime": version,
        "system": sys.platform,
        "machine": platform.machine(),
        "engine": ENGINE_SETTINGS,
        "python_wasm_sha256": wasm_sha256,
    }


def cache_stem(key: dict[str, Any]) -> str:
    encoded = json.dumps(key, sort_keys=True, separators=(",", ":")).encode()
    return "python-" + hashlib.sha256(encoded).hexdigest()[:32]


class WorkerError(Exception):
    """A self-test or setup failure with a one-line reason."""


def read_runtime(runtime_dir: Path) -> tuple[str, bytes, str]:
    """Return ``(runtime_sha256, python.wasm bytes, their sha256)``.

    The bytes are hashed and returned together, so the module that gets
    compiled is exactly the one checked against the manifest.
    """

    try:
        manifest = json.loads(_read_regular(runtime_dir / MANIFEST_NAME))
        runtime_sha256 = manifest["runtime_sha256"]
        expected = manifest["files"][WASM_NAME]
        wasm = _read_regular(runtime_dir / WASM_NAME)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise WorkerError(f"cannot read installed runtime: {exc}") from exc
    digest = hashlib.sha256(wasm).hexdigest()
    if not isinstance(runtime_sha256, str) or digest != expected:
        raise WorkerError("python.wasm does not match the installed runtime manifest")
    return runtime_sha256, wasm, digest


def _read_regular(path: Path) -> bytes:
    """Read a regular file without following a symlink or blocking on a FIFO."""

    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path.name} is not a regular file")
        return handle.read()


def _try_cached(
    engine: wasmtime.Engine, cwasm: Path, sidecar: Path, key: dict[str, Any]
) -> wasmtime.Module | None:
    import wasmtime

    try:
        record = json.loads(_read_regular(sidecar))
        data = _read_regular(cwasm)
    except (OSError, ValueError):
        return None
    # A .cwasm file is native code. Deserialize only the exact bytes that were
    # hashed, and only when the compiling worker recorded both that hash and
    # the complete key this runtime, wasmtime and engine expect.
    if (
        not isinstance(record, dict)
        or record.get("key") != key
        or record.get("sha256") != hashlib.sha256(data).hexdigest()
    ):
        return None
    try:
        return wasmtime.Module.deserialize(engine, data)
    except wasmtime.WasmtimeError:
        return None


def _write_atomic(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load_module(
    engine: wasmtime.Engine, runtime_dir: Path, cache_dir: Path
) -> tuple[wasmtime.Module, str, str]:
    """Return ``(module, runtime_sha256, cache_state)``.

    ``cache_state`` is ``"hit"`` when the cached module deserialized,
    ``"compiled"`` when there was none and ``"recompiled"`` when a cached file
    existed but was stale, corrupt or built for another engine. A stale cache is
    never used; if the fresh module cannot be cached, this raises.
    """

    import wasmtime

    runtime_sha256, wasm, wasm_sha256 = read_runtime(runtime_dir)
    key = cache_key(wasm_sha256, wasmtime_version())
    stem = cache_stem(key)
    cwasm = cache_dir / f"{stem}.cwasm"
    sidecar = cache_dir / f"{stem}.json"
    module = _try_cached(engine, cwasm, sidecar, key)
    if module is not None:
        return module, runtime_sha256, "hit"
    state = "recompiled" if cwasm.exists() or sidecar.exists() else "compiled"
    try:
        module = wasmtime.Module(engine, wasm)
    except wasmtime.WasmtimeError as exc:
        raise WorkerError(f"cannot compile python.wasm: {_first_line(exc)}") from exc
    data = bytes(module.serialize())
    try:
        cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_atomic(cwasm, data)
        record = {"sha256": hashlib.sha256(data).hexdigest(), "key": key}
        _write_atomic(sidecar, json.dumps(record, sort_keys=True).encode())
    except OSError as exc:
        raise WorkerError(f"cannot write the compiled module cache: {exc}") from exc
    return module, runtime_sha256, state


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip()
    return text.splitlines()[0] if text else type(exc).__name__


def selftest(request: dict[str, Any]) -> dict[str, Any]:
    try:
        import wasmtime
    except Exception as exc:  # noqa: BLE001 - a broken optional wheel is a reported reason
        raise WorkerError(f"import wasmtime failed: {_first_line(exc)}") from exc
    try:
        runtime_dir = Path(request["runtime_dir"])
        cache_dir = Path(request["cache_dir"])
    except (KeyError, TypeError) as exc:
        raise WorkerError("malformed selftest request") from exc
    version = wasmtime_version()
    engine = build_engine()
    module, runtime_sha256, cache_state = load_module(engine, runtime_dir, cache_dir)
    # Instantiate without calling _start: proves the JIT code maps and runs its
    # setup here (an outer sandbox may forbid that), without running Python.
    linker = wasmtime.Linker(engine)
    linker.define_wasi()
    store = wasmtime.Store(engine)
    store.set_wasi(wasmtime.WasiConfig())
    store.set_epoch_deadline(1)
    try:
        linker.instantiate(store, module)
    except (wasmtime.WasmtimeError, wasmtime.Trap) as exc:
        raise WorkerError(
            f"cannot instantiate python.wasm: {_first_line(exc)}"
        ) from exc
    return {
        "type": "selftest",
        "ok": True,
        "backend": BACKEND,
        "wasmtime": version,
        "runtime_sha256": runtime_sha256,
        "cache": cache_state,
    }


@dataclass(frozen=True)
class RunConfig:
    runtime_dir: Path
    cache_dir: Path
    memory_bytes: int
    cpu_seconds: float
    host_pid: int
    deterministic: Deterministic | None = None

    @classmethod
    def from_request(cls, request: object) -> RunConfig:
        if not isinstance(request, dict):
            raise WorkerError("malformed run request")
        try:
            config = cls(
                runtime_dir=Path(request["runtime_dir"]),
                cache_dir=Path(request["cache_dir"]),
                memory_bytes=request["memory_bytes"],
                cpu_seconds=request["cpu_seconds"],
                host_pid=request["host_pid"],
                deterministic=Deterministic.from_request(request.get("deterministic")),
            )
        except (KeyError, TypeError) as exc:
            raise WorkerError("malformed run request") from exc
        if (
            not _positive_number(config.memory_bytes)
            or not isinstance(config.memory_bytes, int)
            or config.memory_bytes > WASM32_MEMORY_MAX
            or not _positive_number(config.cpu_seconds)
            or config.cpu_seconds > CPU_SECONDS_MAX
            or type(config.host_pid) is not int
            or config.host_pid <= 1
        ):
            raise WorkerError("malformed run request")
        return config


@dataclass(frozen=True)
class Deterministic:
    """A deterministic run's start: the clock's start in ms since the
    epoch, the random seed and the fd the host's clock values arrive on."""

    started_at: float
    seed: int
    clock_fd: int

    @classmethod
    def from_request(cls, value: object) -> Deterministic | None:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise WorkerError("malformed run request")
        started_at = value.get("started_at")
        seed = value.get("seed")
        clock_fd = value.get("clock_fd")
        if (
            not isinstance(started_at, int | float)
            or isinstance(started_at, bool)
            or not math.isfinite(started_at)
            or started_at < 0
            or type(seed) is not int
            or not 0 <= seed <= 0xFFFFFFFF
            or type(clock_fd) is not int
            or clock_fd < 3
        ):
            raise WorkerError("malformed run request")
        return cls(started_at, seed, clock_fd)


class RandomStream:
    """``random_get`` of a deterministic run: SHA-256 blocks over the seed.

    Block ``i`` is ``sha256(RANDOM_DOMAIN + seed (4 bytes LE) + i (8 bytes
    LE))``; the blocks are consumed in order across calls.
    """

    def __init__(self, seed: int) -> None:
        self._prefix = RANDOM_DOMAIN + seed.to_bytes(4, "little")
        self._counter = 0
        self._buffer = b""

    def take(self, length: int) -> bytes:
        """The next ``length`` bytes (tests and small reads)."""

        return b"".join(self.chunks(length))

    def chunks(self, length: int) -> Iterator[bytes]:
        """The next ``length`` bytes in pieces of at most
        :data:`RANDOM_CHUNK` bytes: host memory stays bounded and the time
        linear, whatever length the guest asks for."""

        left = length
        while left > 0:
            size = min(left, RANDOM_CHUNK)
            missing = max(0, size - len(self._buffer))
            count = -(-missing // RANDOM_BLOCK)
            piece = b"".join(
                [
                    self._buffer,
                    *(
                        hashlib.sha256(
                            self._prefix + (self._counter + index).to_bytes(8, "little")
                        ).digest()
                        for index in range(count)
                    ),
                ]
            )
            self._counter += count
            self._buffer = piece[size:]
            left -= size
            yield piece[:size]


def in_memory(data_len: int, pointer: int, length: int) -> bool:
    """Whether ``length`` bytes at ``pointer`` lie in guest memory of
    ``data_len`` bytes (both already read as unsigned)."""

    return 0 <= pointer and 0 <= length and pointer + length <= data_len


def round_half_up(value: float) -> int:
    """Whole milliseconds as JavaScript's ``Math.round`` gives them."""

    return math.floor(value + 0.5)


class VirtualClock:
    """The clocks of a deterministic run.

    ``CLOCK_REALTIME`` reads ``now`` (ms since the epoch); every other clock
    reads ``now - started_at``. ``now`` starts at ``started_at`` and moves to
    each value the host writes on ``fd``, never backwards, rounded half up
    to whole milliseconds as ``Math.round``. Every reading
    first takes what the host wrote (without blocking); the epoch ticker
    also drains the pipe, so it never fills. Values are whole milliseconds.
    """

    def __init__(self, started_at: float, fd: int) -> None:
        self._started_at = round_half_up(started_at)
        self._now = self._started_at
        self._fd = fd
        self._partial = b""
        self._lock = threading.Lock()
        os.set_blocking(fd, False)

    def take_written(self) -> None:
        with self._lock:
            while True:
                try:
                    chunk = os.read(self._fd, 4096)
                except (BlockingIOError, InterruptedError):
                    return
                except OSError:
                    return
                if not chunk:
                    return
                lines = (self._partial + chunk).split(b"\n")
                self._partial = lines.pop()
                if len(self._partial) > CLOCK_LINE_LIMIT:
                    self._partial = b""
                for line in lines:
                    try:
                        value = float(line)
                    except ValueError:
                        continue
                    if math.isfinite(value):
                        self._now = max(self._now, round_half_up(value))

    def nanoseconds(self, clock_id: int) -> int:
        self.take_written()
        with self._lock:
            now = self._now
        if clock_id == CLOCK_REALTIME:
            return now * 1_000_000
        return (now - self._started_at) * 1_000_000


def fingerprint(runtime_sha256: str, memory_bytes: int) -> str:
    """What a deterministic run's results depend on besides its start."""

    prelude = hashlib.sha256(_read_regular(PRELUDE_PATH)).hexdigest()[:16]
    return (
        f"cpython-wasi {runtime_sha256}, wasmtime {wasmtime_version()}, "
        f"prelude {prelude}, deterministic {DETERMINISTIC_VERSION}, "
        f"memory {memory_bytes}"
    )


def _define_deterministic(
    linker: wasmtime.Linker, clock: VirtualClock, stream: RandomStream
) -> None:
    """Define ``clock_time_get`` and ``random_get`` over wasmtime's WASI."""

    import wasmtime

    def memory(caller: wasmtime.Caller) -> wasmtime.Memory | None:
        exported = caller.get("memory")
        return exported if isinstance(exported, wasmtime.Memory) else None

    # wasmtime-py hands i32 parameters over signed; guest addresses and
    # lengths are unsigned.
    def clock_time_get(
        caller: wasmtime.Caller, clock_id: int, _precision: int, result: int
    ) -> int:
        target = memory(caller)
        result &= U32
        if target is None or not in_memory(target.data_len(caller), result, 8):
            return WASI_EFAULT
        value = clock.nanoseconds(clock_id & U32).to_bytes(8, "little")
        try:
            target.write(caller, value, result)
        except (IndexError, ValueError, wasmtime.WasmtimeError):
            return WASI_EFAULT
        return WASI_ESUCCESS

    def random_get(caller: wasmtime.Caller, buffer: int, length: int) -> int:
        target = memory(caller)
        buffer &= U32
        length &= U32
        # Checked before anything is generated: the guest picks the length.
        if target is None or not in_memory(target.data_len(caller), buffer, length):
            return WASI_EFAULT
        try:
            offset = buffer
            for piece in stream.chunks(length):
                target.write(caller, piece, offset)
                offset += len(piece)
        except (IndexError, ValueError, wasmtime.WasmtimeError):
            return WASI_EFAULT
        return WASI_ESUCCESS

    i32, i64 = wasmtime.ValType.i32(), wasmtime.ValType.i64()
    linker.allow_shadowing = True
    linker.define_func(
        "wasi_snapshot_preview1",
        "clock_time_get",
        wasmtime.FuncType([i32, i64, i32], [i32]),
        clock_time_get,
        access_caller=True,
    )
    linker.define_func(
        "wasi_snapshot_preview1",
        "random_get",
        wasmtime.FuncType([i32, i32], [i32]),
        random_get,
        access_caller=True,
    )
    linker.allow_shadowing = False


def _positive_number(value: object) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


class StatusChannel:
    """The worker's private status fd; the guest cannot reach it."""

    def __init__(self, fd: int) -> None:
        self._fd = fd

    def send(self, message: dict[str, Any]) -> None:
        data = memoryview((json.dumps(message) + "\n").encode())
        try:
            while data:
                data = data[os.write(self._fd, data) :]
        except OSError:
            pass  # the host went away; it reaps us by process group

    def close(self) -> None:
        try:
            os.close(self._fd)
        except OSError:
            pass


def guest_wasi_config(config: RunConfig) -> wasmtime.WasiConfig:
    """Return the guest's whole WASI world: fixed argv, empty env, stdio, /lib."""

    import wasmtime

    try:
        prelude = _read_regular(PRELUDE_PATH).decode()
    except (OSError, UnicodeDecodeError) as exc:
        raise WorkerError(f"cannot read the guest prelude: {exc}") from exc
    wasi = wasmtime.WasiConfig()
    argv = ["python", "-I", "-S", "-B", "-c", prelude]
    if config.deterministic is not None:
        argv.append(DETERMINISTIC_ARG)
    wasi.argv = argv
    wasi.env = []
    wasi.inherit_stdin()
    wasi.inherit_stdout()
    wasi.inherit_stderr()
    wasi.preopen_dir(str(_stdlib_dir(config.runtime_dir)), GUEST_STDLIB, False)
    return wasi


def _stdlib_dir(runtime_dir: Path) -> Path:
    """The runtime's ``lib``, refused if it is a symlink (or not a directory).

    ``preopen_dir`` follows symlinks, so a swapped-in link would expose any
    host directory to the guest, read-only. This narrows tampering with the
    installed runtime, which is otherwise out of scope (see :mod:`.runtime`).
    """

    lib = runtime_dir / "lib"
    try:
        mode = os.lstat(lib).st_mode
    except OSError as exc:
        raise WorkerError(f"cannot use the runtime's stdlib: {exc}") from exc
    if not stat.S_ISDIR(mode):
        raise WorkerError("the runtime's lib is not a directory (symlinks are refused)")
    return lib


class _EpochTicker:
    """Advances the epoch with elapsed time and watches for the host's death."""

    def __init__(
        self,
        engine: wasmtime.Engine,
        host_pid: int,
        clock: VirtualClock | None = None,
    ) -> None:
        self._engine = engine
        self._host_pid = host_pid
        self._clock = clock
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        started = time.monotonic()
        ticks = 0
        while not self._stop.wait(EPOCH_TICK_SECONDS):
            # Catch up on late wake-ups, so the backstop is not stretched.
            due = int((time.monotonic() - started) / EPOCH_TICK_SECONDS)
            for _ in range(due - ticks):
                self._engine.increment_epoch()
            ticks = max(ticks, due)
            if self._clock is not None:
                self._clock.take_written()
            if os.getppid() != self._host_pid:
                os._exit(EXIT_ORPHANED)  # reparented: the host died

    def __enter__(self) -> _EpochTicker:
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._stop.set()


@dataclass(frozen=True)
class _Prepared:
    engine: wasmtime.Engine
    store: wasmtime.Store
    start: wasmtime.Func
    runtime_sha256: str
    clock: VirtualClock | None


def _prepare(config: RunConfig) -> _Prepared:
    import wasmtime

    engine = build_engine()
    module, runtime_sha256, _cache_state = load_module(
        engine, config.runtime_dir, config.cache_dir
    )
    linker = wasmtime.Linker(engine)
    linker.define_wasi()
    clock: VirtualClock | None = None
    if config.deterministic is not None:
        try:
            clock = VirtualClock(
                config.deterministic.started_at, config.deterministic.clock_fd
            )
        except OSError as exc:
            raise WorkerError(f"cannot use the clock pipe: {exc}") from exc
        _define_deterministic(linker, clock, RandomStream(config.deterministic.seed))
    store = wasmtime.Store(engine)
    store.set_limits(memory_size=config.memory_bytes)
    store.set_wasi(guest_wasi_config(config))
    store.set_epoch_deadline(_ticks(config.cpu_seconds))
    try:
        instance = linker.instantiate(store, module)
        start = instance.exports(store)["_start"]
    except (wasmtime.WasmtimeError, wasmtime.Trap, KeyError) as exc:
        raise WorkerError(
            f"cannot instantiate python.wasm: {_first_line(exc)}"
        ) from exc
    if not isinstance(start, wasmtime.Func):
        raise WorkerError("python.wasm exports no _start function")
    return _Prepared(engine, store, start, runtime_sha256, clock)


def _ticks(seconds: float) -> int:
    return max(1, int(seconds / EPOCH_TICK_SECONDS + 0.999))


def _run_guest(prepared: _Prepared, config: RunConfig) -> dict[str, Any]:
    import wasmtime

    store = prepared.store
    # The deadline counts from here, not from setup; the ticker's clock
    # starts after it is set.
    store.set_epoch_deadline(_ticks(config.cpu_seconds))
    with _EpochTicker(prepared.engine, config.host_pid, prepared.clock):
        try:
            prepared.start(store)
        except wasmtime.ExitTrap as exc:
            if exc.code == 0:
                return {"type": "exit", "reason": "ok", "code": 0}
            return {"type": "exit", "reason": "error", "code": exc.code}
        except wasmtime.Trap as exc:
            return {
                "type": "exit",
                "reason": _trap_reason(exc),
                "detail": _last_line(exc),
            }
        except wasmtime.WasmtimeError as exc:
            return {"type": "exit", "reason": "error", "detail": _last_line(exc)}
    return {"type": "exit", "reason": "ok", "code": 0}


def _trap_reason(trap: wasmtime.Trap) -> str:
    import wasmtime

    code = trap.trap_code
    if code == wasmtime.TrapCode.INTERRUPT:
        return "trap-interrupt"
    if code == wasmtime.TrapCode.STACK_OVERFLOW:
        return "trap-stack"
    return "error"


def _last_line(exc: BaseException) -> str:
    lines = [line for line in str(exc).splitlines() if line.strip()]
    return lines[-1].strip()[:300] if lines else type(exc).__name__


def run(config_json: str, status: StatusChannel) -> int:
    """Run one script; report ``ready`` and ``exit`` on ``status``."""

    try:
        try:
            import wasmtime  # noqa: F401 - availability is part of setup
        except Exception as exc:  # noqa: BLE001 - a broken optional wheel is a reported reason
            raise WorkerError(f"import wasmtime failed: {_first_line(exc)}") from exc
        try:
            request = json.loads(config_json)
        except ValueError as exc:
            raise WorkerError("malformed run request") from exc
        config = RunConfig.from_request(request)
        if os.getppid() != config.host_pid:
            raise WorkerError("the host is gone")
        prepared = _prepare(config)
        ready: dict[str, Any] = {
            "type": "ready",
            "backend": BACKEND,
            "wasmtime": wasmtime_version(),
            "runtime_sha256": prepared.runtime_sha256,
        }
        if config.deterministic is not None:
            ready["fingerprint"] = fingerprint(
                prepared.runtime_sha256, config.memory_bytes
            )
    except WorkerError as exc:
        status.send({"type": "exit", "reason": "error", "detail": str(exc)})
        return 1
    except Exception as exc:  # noqa: BLE001 - every setup failure is reported on the status fd
        status.send({"type": "exit", "reason": "error", "detail": _last_line(exc)})
        return 1
    status.send(ready)
    try:
        outcome = _run_guest(prepared, config)
    except Exception as exc:  # noqa: BLE001 - a host-side failure is still an exit report
        outcome = {"type": "exit", "reason": "error", "detail": _last_line(exc)}
    status.send(outcome)
    return 0 if outcome["reason"] == "ok" else 1


def _status_fd(text: str) -> int | None:
    try:
        fd = int(text)
        os.fstat(fd)
    except (ValueError, OSError):
        return None
    return fd if fd > 2 else None


def _main_selftest() -> int:
    try:
        request = json.loads(sys.stdin.readline())
        if not isinstance(request, dict):
            raise WorkerError("malformed selftest request")
        reply = selftest(request)
    except WorkerError as exc:
        reply = {"type": "selftest", "ok": False, "reason": str(exc)}
    except ValueError:
        reply = {
            "type": "selftest",
            "ok": False,
            "reason": "malformed selftest request",
        }
    sys.stdout.write(json.dumps(reply) + "\n")
    sys.stdout.flush()
    return 0 if reply["ok"] else 1


def main(argv: list[str]) -> int:
    if argv[1:] == ["selftest"]:
        return _main_selftest()
    if len(argv) == 4 and argv[1] == "run":
        fd = _status_fd(argv[2])
        if fd is not None:
            status = StatusChannel(fd)
            try:
                return run(argv[3], status)
            finally:
                status.close()
    sys.stderr.write(
        "usage: worker.py selftest | worker.py run STATUS_FD REQUEST_JSON\n"
    )
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
