"""Pi-style layered settings for the native runtime.

This module mirrors Pi's ``settings-manager.ts`` through pipy-owned Python
boundaries (dataclasses, stdlib JSON, the existing owner-private store
patterns). It is not a TypeScript port.

The settings system layers a global ``<config>/settings.json`` under the
``PIPY_CONFIG_HOME`` → ``${XDG_CONFIG_HOME}/pipy`` → ``~/.config/pipy`` chain and
a project ``<cwd>/.pipy/settings.json`` file. Loading is parse → migrate → cast
to typed accessors (no load-time JSON-schema validation); the project layer
overrides the global with a one-level deep merge, and CLI/env overrides apply as
a final layer. Unknown and not-yet-honored keys round-trip untouched.

See ``docs/settings-config.md`` for the full target specification.
"""

from __future__ import annotations

import copy
import json
import math
import os
import stat
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, cast

from .catalog import THINKING_LEVELS
from .workspace_context import resolve_global_instruction_root

if TYPE_CHECKING:
    from .retry import RetryPolicy

SCOPE_GLOBAL = "global"
SCOPE_PROJECT = "project"
PACKAGE_ENTRY_SCOPE_KEY = "__pipy_scope"

PROJECT_CONFIG_DIR_NAME = ".pipy"
SETTINGS_FILENAME = "settings.json"

DEFAULT_HTTP_IDLE_TIMEOUT_MS = 300_000
DEFAULT_WEBSOCKET_CONNECT_TIMEOUT_MS = 15_000

# Lock acquisition is best-effort and must never deadlock a non-interactive run.
_LOCK_RETRIES = 10
_LOCK_BACKOFF_SECONDS = 0.02


def deep_merge_settings(
    base: dict[str, Any], override: dict[str, Any]
) -> dict[str, Any]:
    """Merge ``override`` onto ``base`` with Pi's one-level semantics.

    Mirrors Pi's ``deepMergeSettings``: a top-level key whose value is a plain
    object in **both** layers is shallow-merged one level
    (``{**base[key], **override[key]}``); it is not recursed into. Top-level
    scalars, arrays, and deeper nested objects (e.g. ``retry.provider``) are
    replaced wholesale by the override. defaultTools modifier lists, including
    empty lists, append to inherited lists; other defaultTools values replace.
    Neither input is mutated.
    """

    merged: dict[str, Any] = copy.deepcopy(base)
    for key, override_value in override.items():
        base_value = merged.get(key)
        if (
            key == "defaultTools"
            and isinstance(base_value, list)
            and isinstance(override_value, list)
            and all(
                isinstance(entry, str) and entry.startswith(("+", "-"))
                for entry in override_value
            )
        ):
            merged[key] = copy.deepcopy(base_value + override_value)
        elif (
            key != "defaultTools"
            and isinstance(base_value, dict)
            and isinstance(override_value, dict)
        ):
            merged[key] = {**base_value, **copy.deepcopy(override_value)}
        else:
            merged[key] = copy.deepcopy(override_value)
    return merged


def migrate_settings(raw: dict[str, Any]) -> dict[str, Any]:
    """Apply Pi's ``migrateSettings`` legacy migrations to a parsed settings dict.

    Three distinct deletion behaviors, mirrored exactly (see
    ``docs/settings-config.md``):

    - **Rename keys** (``queueMode`` → ``steeringMode``; ``websockets`` boolean
      → ``transport`` with ``True`` → ``"websocket"`` / ``False`` → ``"sse"``):
      applied only when the replacement key is absent. If the replacement
      already exists, the legacy key is left untouched.
    - **``retry.maxDelayMs``** → ``retry.provider.maxRetryDelayMs``: whenever
      ``retry`` is an object, ``maxDelayMs`` is deleted unconditionally; the
      legacy value is copied into ``retry.provider.maxRetryDelayMs`` only when
      that replacement is absent.
    - **``skills`` object form**: whenever ``skills`` is an object it is always
      replaced — with its ``customDirectories`` list when that list is present
      and non-empty, otherwise the ``skills`` key is deleted. Only the
      ``enableSkillCommands`` hoist is conditional (skipped when a top-level
      ``enableSkillCommands`` already exists).

    Idempotent; never drops unknown keys; does not mutate the input.
    """

    out = copy.deepcopy(raw)

    # Rename: queueMode -> steeringMode (only when replacement absent).
    if "queueMode" in out and "steeringMode" not in out:
        out["steeringMode"] = out.pop("queueMode")

    # Rename: websockets boolean -> transport (only when replacement absent).
    # Pi type-guards on `typeof === "boolean"`, so a non-boolean websockets
    # value is left untouched rather than minting a fabricated transport.
    if (
        "websockets" in out
        and "transport" not in out
        and isinstance(out["websockets"], bool)
    ):
        websockets = out.pop("websockets")
        out["transport"] = "websocket" if websockets else "sse"

    # retry.maxDelayMs -> retry.provider.maxRetryDelayMs. The legacy key is
    # deleted unconditionally whenever retry is an object; the value is copied
    # only when it is numeric (Pi type-guards on `typeof === "number"`) and the
    # replacement is absent (Pi treats both undefined and null as absent).
    retry = out.get("retry")
    if isinstance(retry, dict) and "maxDelayMs" in retry:
        legacy = retry.pop("maxDelayMs")
        provider = retry.get("provider")
        if not isinstance(provider, dict):
            provider = {}
            retry["provider"] = provider
        is_number = isinstance(legacy, (int, float)) and not isinstance(legacy, bool)
        if is_number and provider.get("maxRetryDelayMs") is None:
            provider["maxRetryDelayMs"] = legacy

    # skills object form: always replaced; enableSkillCommands hoist conditional.
    skills = out.get("skills")
    if isinstance(skills, dict):
        if "enableSkillCommands" in skills and "enableSkillCommands" not in out:
            out["enableSkillCommands"] = skills["enableSkillCommands"]
        custom = skills.get("customDirectories")
        if isinstance(custom, list) and custom:
            out["skills"] = list(custom)
        else:
            del out["skills"]

    return out


def resolve_config_home(
    *,
    env: dict[str, str] | os._Environ[str] | None = None,
    home_dir: Path | None = None,
) -> Path:
    """Return the global pipy config home for settings/keybindings files.

    Reuses the single shared config-home chain already used by
    ``workspace_context`` and the extension loader
    (``PIPY_CONFIG_HOME`` → ``${XDG_CONFIG_HOME}/pipy`` → ``~/.pipy`` when
    present → ``~/.config/pipy``) rather than inventing a second incompatible
    config root. Under the conformance gate ``PIPY_CONFIG_HOME`` is set, so the
    documented three-step chain and this shared resolver coincide.
    """

    return resolve_global_instruction_root(env=env, home_dir=home_dir)


def global_settings_path(
    *,
    env: dict[str, str] | os._Environ[str] | None = None,
    home_dir: Path | None = None,
) -> Path:
    return resolve_config_home(env=env, home_dir=home_dir) / SETTINGS_FILENAME


def project_settings_path(workspace_root: Path) -> Path:
    return workspace_root / PROJECT_CONFIG_DIR_NAME / SETTINGS_FILENAME


def _load_scope(path: Path) -> tuple[dict[str, Any], str | None]:
    """Load and migrate one settings scope.

    Returns ``(migrated_dict, error)``. A missing file is ``({}, None)``. A
    parse error or non-object body falls back to ``({}, message)`` so the scope
    is isolated and a safe diagnostic is available, matching Pi's
    ``tryLoadFromStorage`` / ``drainErrors``.
    """

    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, None
    except OSError as exc:
        return {}, f"could not read {path}: {exc}"
    try:
        body = json.loads(text)
    except json.JSONDecodeError as exc:
        return {}, f"could not parse {path}: {exc}"
    if not isinstance(body, dict):
        return {}, f"settings file {path} is not a JSON object"
    return migrate_settings(body), None


class _FileLock:
    """Best-effort advisory lock via an exclusive sidecar file.

    Mirrors Pi's ``proper-lockfile`` posture (bounded retry on contention) with
    stdlib only. Acquisition never deadlocks a non-interactive run: after the
    bounded retries it proceeds without the lock rather than blocking forever.
    """

    def __init__(self, target: Path) -> None:
        self._lock_path = target.with_name(target.name + ".lock")
        self._fd: int | None = None

    def __enter__(self) -> "_FileLock":
        for _ in range(_LOCK_RETRIES):
            try:
                self._fd = os.open(
                    str(self._lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
                )
                return self
            except FileExistsError:
                time.sleep(_LOCK_BACKOFF_SECONDS)
            except OSError:
                return self
        return self

    def __exit__(self, *_exc: object) -> None:
        # Only release the lock if we actually acquired it. After contention or
        # an OSError the best-effort path proceeds with ``_fd is None`` (never
        # deadlocking); in that case the lock file belongs to another writer and
        # must not be removed, or we would drop a lock we never held.
        if self._fd is None:
            return
        try:
            os.close(self._fd)
        except OSError:
            pass
        try:
            self._lock_path.unlink()
        except OSError:
            pass


def _apply_path(target: dict[str, Any], parts: list[str], value: Any) -> None:
    key = parts[0]
    if len(parts) == 1:
        target[key] = value
        return
    node = target.get(key)
    if not isinstance(node, dict):
        # A scalar (or absent) intermediate cannot hold a nested key, so it is
        # replaced with a fresh object. This is the one place a nested write may
        # drop a pre-existing non-dict value at the same key; unrelated sibling
        # top-level keys are still preserved by the surrounding re-read-and-merge.
        node = {}
        target[key] = node
    _apply_path(node, parts[1:], value)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass
    fd, temp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".partial"
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        try:
            temp_path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        os.replace(temp_path, path)
    except OSError:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise


def _freeze_settings_value(value: Any) -> Any:
    """Recursively convert loaded JSON into an unmutable equivalent.

    Objects become read-only mappings and arrays become tuples, all the way
    down. Wrapping only the top level would leave
    ``state.scopes["global"]["retry"]["maxRetries"] = 99`` working on a
    published value.
    """

    if isinstance(value, Mapping):
        return MappingProxyType(
            {str(key): _freeze_settings_value(item) for key, item in value.items()}
        )
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_settings_value(item) for item in value)
    return value


def _thaw_settings_value(value: Any) -> Any:
    """Invert :func:`_freeze_settings_value` for values handed to callers.

    Every public accessor returns ordinary ``dict``/``list`` JSON, so the
    internal freezing is invisible at the boundary.
    """

    if isinstance(value, Mapping):
        return {str(key): _thaw_settings_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw_settings_value(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class SettingsState:
    """One complete, immutable snapshot of the loaded settings scopes.

    Holding the per-scope bodies and their load errors together is the point: a
    scope's contents and the diagnostic explaining why it kept its prior value
    are two halves of one fact, and a reader must never see one updated without
    the other.

    The value is immutable **all the way down**: objects become read-only
    mappings and arrays become tuples recursively, so no holder of a published
    state can edit settings outside the lock. Public accessors thaw back to
    ordinary ``dict``/``list`` JSON, so this is invisible at the boundary.
    Writes replace the value rather than editing it.
    """

    scopes: Mapping[str, Mapping[str, Any]]
    errors: Mapping[str, str]
    # Which on-disk revision this value was read from. `publish` refuses a
    # candidate whose epoch is no longer current, so a reload prepared before a
    # concurrent `set_value` cannot revert memory to settings the file no
    # longer holds.
    source_epoch: int = 0

    def __post_init__(self) -> None:
        # Enforce the invariant on the type, not only in the factories: a
        # `MappingProxyType` is a read-only *view*, so the bodies are copied
        # before wrapping or whoever passed them in could still edit a
        # published value outside the lock.
        object.__setattr__(
            self,
            "scopes",
            MappingProxyType(
                {
                    str(name): _freeze_settings_value(body)
                    for name, body in self.scopes.items()
                }
            ),
        )
        object.__setattr__(self, "errors", MappingProxyType(dict(self.errors)))

    def scope_body(self, scope: str) -> dict[str, Any]:
        """A mutable, independent copy of one scope's settings."""

        return cast("dict[str, Any]", _thaw_settings_value(self.scopes.get(scope, {})))

    @classmethod
    def empty(cls) -> "SettingsState":
        return cls(scopes={}, errors={})


@dataclass(frozen=True, slots=True)
class CompactionBudgetSettings:
    """One effective attempt policy, captured under the bound settings guard."""

    enabled: bool
    reserve_tokens: int
    context_window: int | None


class SettingsManager:
    """Layered global+project settings with Pi-equivalent semantics.

    Loads a global ``<config>/settings.json`` and a project
    ``<cwd>/.pipy/settings.json`` (no ``.claude/settings.json``), migrates each
    scope, deep-merges with project precedence, and applies a final CLI/env
    override layer. Writes are field-scoped, lock-guarded, preserve unknown and
    concurrently-written keys, and refuse to clobber a scope that failed to
    load. Direct library callers retain the historical trusted default; product
    startup must pass its resolved project-trust decision explicitly.
    """

    def __init__(
        self,
        *,
        global_path: Path,
        project_path: Path | None = None,
        env: dict[str, str] | os._Environ[str] | None = None,
        overrides: dict[str, Any] | None = None,
        base_defaults: dict[str, Any] | None = None,
        project_trusted: bool = True,
        state_lock: "threading.RLock | None" = None,
    ) -> None:
        self.global_path = Path(global_path)
        self.project_path = Path(project_path) if project_path is not None else None
        self._env = env if env is not None else os.environ
        self._overrides = copy.deepcopy(overrides) if overrides else {}
        # Lowest-precedence layer (below the global file). Imported local-state
        # values live here so they surface through settings when a key is unset
        # while never overriding a value the user set in a settings file.
        self._base_defaults = copy.deepcopy(base_defaults) if base_defaults else {}
        self.project_trusted = bool(project_trusted)
        self._state_lock = state_lock if state_lock is not None else threading.RLock()
        # Orders "touch the file, then publish what that implies" against
        # itself. It is deliberately *not* the session mutex: settings file I/O
        # must not run under the boundary a worker's `set_active_tools` takes.
        # Without it, a reload could read the old file, a concurrent
        # `set_value` could write and publish, and the reload would then
        # publish its stale candidate over the newer one. Lock order is always
        # this lock first, then `_state_lock`; never the reverse.
        self._io_lock = threading.RLock()
        # Bumped on every completed write; a candidate prepared before a bump
        # is stale and is refused by `publish`.
        self._io_epoch = 0
        self._state = SettingsState.empty()
        self.reload()

    @classmethod
    def for_workspace(
        cls,
        workspace_root: Path,
        *,
        env: dict[str, str] | os._Environ[str] | None = None,
        home_dir: Path | None = None,
        overrides: dict[str, Any] | None = None,
        base_defaults: dict[str, Any] | None = None,
        project_trusted: bool = True,
    ) -> "SettingsManager":
        return cls(
            global_path=global_settings_path(env=env, home_dir=home_dir),
            project_path=project_settings_path(workspace_root),
            env=env,
            overrides=overrides,
            base_defaults=base_defaults,
            project_trusted=project_trusted,
        )

    # --- loading -----------------------------------------------------------

    def bind_state_lock(self, lock: "threading.RLock") -> None:
        """Adopt the session's mutex, keeping this manager's identity.

        A caller may build the manager before a session exists, leaving it on a
        private lock. Two boundaries serialize nothing against each other, so
        the composition root binds every guarded owner to the one mutex.

        **Composition-time only**: call while the session is still being
        assembled, before any worker thread can reach this manager.
        """

        with self._state_lock:
            if lock is self._state_lock:
                return
            self._state_lock = lock

    @property
    def state(self) -> "SettingsState":
        """The live settings value. Read once per operation."""

        with self._state_lock:
            return self._state

    def prepare_reload(self) -> "SettingsState":
        """Read both scopes from disk into a candidate value, changing nothing.

        A scope that fails to parse keeps its **prior good state** rather than
        blanking to ``{}`` (matching Pi: a settings/theme load error surfaces a
        diagnostic but the previously-loaded good values stay in effect). On the
        first load there is no prior, so an error falls back to ``{}``.
        Keybindings are handled separately and instead fall back to defaults.

        All file I/O happens here, outside the session mutex, so publication
        itself cannot fail. The returned value records the on-disk epoch it was
        read from; :meth:`publish` refuses it if a write has landed since.
        """

        with self._io_lock:
            source_epoch = self._io_epoch
        prior = self.state
        loaded: dict[str, dict[str, Any]] = {}
        errors: dict[str, str] = {}
        scopes: list[tuple[str, Path | None]] = [
            (SCOPE_GLOBAL, self.global_path),
            (
                SCOPE_PROJECT,
                self.project_path if self.project_trusted else None,
            ),
        ]
        for scope, path in scopes:
            if path is None:
                continue
            raw, err = _load_scope(path)
            if err is not None:
                errors[scope] = err
                loaded[scope] = prior.scope_body(scope)
            else:
                loaded[scope] = raw
        return SettingsState(scopes=loaded, errors=errors, source_epoch=source_epoch)

    def publish(self, state: "SettingsState") -> bool:
        """Make a prepared value live unless it has already been superseded.

        Returns ``True`` when published and ``False`` when the candidate has
        been superseded — by a write, by an external file change picked up by
        another reload, or simply by a second candidate prepared later and
        published first. Every publication advances the epoch, so "superseded"
        means *anything* became live after this candidate was prepared, not
        only a write by this manager. Refusing is the point: publishing a stale
        candidate would silently revert settings and their load errors.

        The comparison, the advance, and the assignment share one critical
        section, so this is a decision, not a check followed by an unguarded
        write.
        """

        with self._io_lock:
            if state.source_epoch != self._io_epoch:
                return False
            self._io_epoch += 1
            with self._state_lock:
                self._state = replace(state, source_epoch=self._io_epoch)
        return True

    def reload(self) -> None:
        """Re-read both scopes and publish the result as one value.

        The read and the publication are ordered against concurrent writes by
        ``_io_lock``, so a reload cannot publish a candidate that was already
        superseded on disk by a ``set_value`` completing in between.
        """

        with self._io_lock:
            self.publish(self.prepare_reload())

    def set_project_trusted(self, trusted: bool) -> None:
        """Change the run-local project gate and reload both scopes."""

        self.project_trusted = bool(trusted)
        self.reload()

    def load_errors(self) -> dict[str, str]:
        return dict(self.state.errors)

    def effective(self) -> dict[str, Any]:
        state = self.state
        merged = deep_merge_settings({}, self._base_defaults)
        merged = deep_merge_settings(merged, state.scope_body(SCOPE_GLOBAL))
        merged = deep_merge_settings(merged, state.scope_body(SCOPE_PROJECT))
        if self._overrides:
            merged = deep_merge_settings(merged, self._overrides)
        return merged

    def raw_scope(self, scope: str) -> dict[str, Any]:
        return self.state.scope_body(scope)

    def merged_file_settings(self) -> dict[str, Any]:
        """Merge of the global+project settings *files* only.

        Excludes both the ``base_defaults`` (imported local-state) layer and the
        CLI/env override layer, so callers can read what the user actually wrote
        in a ``settings.json`` — used by the CLI to resolve provider/model/theme
        precedence (file value wins over the legacy store; store remains the
        fallback) without the store value masking an unset file key.
        """

        state = self.state
        merged = deep_merge_settings({}, state.scope_body(SCOPE_GLOBAL))
        return deep_merge_settings(merged, state.scope_body(SCOPE_PROJECT))

    # --- writing -----------------------------------------------------------

    def _path_for_scope(self, scope: str) -> Path:
        if scope == SCOPE_GLOBAL:
            return self.global_path
        if scope == SCOPE_PROJECT:
            if self.project_path is None:
                raise ValueError("no project settings path configured")
            return self.project_path
        raise ValueError(f"unknown settings scope: {scope!r}")

    def set_value(
        self, dotted_key: str, value: Any, *, scope: str = SCOPE_GLOBAL
    ) -> None:
        """Persist one field (``key`` or ``top.nested``) into ``scope``.

        Re-reads the current on-disk file under a lock, merges only the modified
        field/nested key (preserving unknown and concurrently-written keys), and
        re-serializes pretty-printed. A scope that failed to load is never
        written back over.
        """

        if scope == SCOPE_PROJECT and not self.project_trusted:
            raise RuntimeError("refusing to write project settings while untrusted")
        parts = dotted_key.split(".")
        path = self._path_for_scope(scope)
        # `_io_lock` spans the write and the publication that reflects it, so
        # the in-memory value can never end up ordered differently from the
        # file writes, and a concurrent reload cannot publish a candidate read
        # before this write.
        with self._io_lock:
            errors = self.state.errors
            if scope in errors:
                raise RuntimeError(
                    f"refusing to write {scope} settings: scope failed to load "
                    f"({errors[scope]})"
                )
            with _FileLock(path):
                current, error = _load_scope(path)
                if error is not None:
                    raise RuntimeError(
                        f"refusing to write {scope} settings: on-disk file failed "
                        f"to load ({error})"
                    )
                _apply_path(current, parts, value)
                _atomic_write_json(path, current)
            # Reflect the change in memory so effective() is consistent: apply
            # only the edited field onto the prior value. Publishing the
            # freshly-read `current` wholesale would look more "consistent with
            # disk", but it would also import unrelated keys another process
            # edited since this manager last loaded — and pipy deliberately
            # surfaces external edits on `/reload`, not as a side effect of
            # writing one field
            # (`test_reload_rereads_edited_settings_without_provider_turn`).
            # Copy on write rather than editing the live value in place.
            state = self._state
            scopes = {name: state.scope_body(name) for name in state.scopes}
            scope_raw = scopes.setdefault(scope, {})
            _apply_path(scope_raw, parts, value)
            published = self.publish(
                SettingsState(
                    scopes=scopes,
                    errors=dict(state.errors),
                    source_epoch=self._io_epoch,
                )
            )
            assert published, "set_value holds the io lock across its publication"

    def set_auto_compaction_enabled(self, enabled: bool) -> bool:
        """Persist the effective compaction toggle without defeating precedence.

        RPC uses this narrow owner operation instead of maintaining a transport
        shadow flag. A command-line/environment override is deliberately not
        rewritten: it wins until its caller removes it.
        """

        if type(enabled) is not bool:
            raise TypeError("enabled must be an exact bool")
        # Selection, file replacement, publication, and postcondition share
        # the existing I/O lock.  `set_value` deliberately re-enters it, so a
        # reload cannot change the project/global decision between these steps.
        with self._io_lock:
            current = self.capture_compaction_budget_settings().enabled
            if current == enabled:
                return True
            override = self._overrides.get("compaction")
            if isinstance(override, dict) and "enabled" in override:
                return False
            project = self.raw_scope(SCOPE_PROJECT).get("compaction")
            scope = (
                SCOPE_PROJECT
                if self.project_trusted
                and self.project_path is not None
                and isinstance(project, dict)
                and "enabled" in project
                else SCOPE_GLOBAL
            )
            self.set_value("compaction.enabled", enabled, scope=scope)
            return self.capture_compaction_budget_settings().enabled == enabled

    def set_auto_retry_enabled(self, enabled: bool) -> bool:
        """Persist the effective retry toggle without defeating precedence.

        An already prepared request owns its captured policy.  This method only
        changes the policy observed by a later request capture.
        """

        if type(enabled) is not bool:
            raise TypeError("enabled must be an exact bool")
        with self._io_lock:
            if self.get_retry_enabled() == enabled:
                return True
            override = self._overrides.get("retry")
            if isinstance(override, dict) and "enabled" in override:
                return False
            project = self.raw_scope(SCOPE_PROJECT).get("retry")
            scope = (
                SCOPE_PROJECT
                if self.project_trusted
                and self.project_path is not None
                and isinstance(project, dict)
                and "enabled" in project
                else SCOPE_GLOBAL
            )
            self.set_value("retry.enabled", enabled, scope=scope)
            return self.get_retry_enabled() == enabled

    # --- typed accessors ---------------------------------------------------

    def _get(self, key: str) -> Any:
        return self.effective().get(key)

    def _get_str(self, key: str) -> str | None:
        value = self._get(key)
        return value if isinstance(value, str) else None

    def _get_bool(self, key: str, *, default: bool = False) -> bool:
        value = self._get(key)
        return value if isinstance(value, bool) else default

    def _get_int_in_range(self, key: str, *, low: int, high: int, default: int) -> int:
        value = self._get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            return default
        return value if low <= value <= high else default

    def get_default_tools(self) -> tuple[str, ...] | None:
        """Resolve Pi's initial selection, tolerating malformed persisted values."""
        from pipy_harness.native.tool_capabilities import resolve_default_tools

        effective = self.effective()
        if "defaultTools" not in effective:
            return None
        value = effective["defaultTools"]
        entries = (
            tuple(entry for entry in value if isinstance(entry, str))
            if isinstance(value, list)
            else ()
        )
        return resolve_default_tools(entries)

    def get_codemode_mode(self) -> Literal["on", "only"]:
        """Pi ``codemode.mode``: how ``codemode`` presents the other tools."""

        return "only" if self._get_nested("codemode", "mode") == "only" else "on"

    def get_codemode_inline_budget(self, default: float = 3000) -> float:
        """Pi ``codemode.inlineBudget``: estimated tokens for tool declarations.

        A value that is not a finite, nonnegative number is the default.
        Durable sessions declare none by default (Pi 1.9): scripts look tools
        up with ``api()``.
        """

        value: object = self._get_nested("codemode", "inlineBudget")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return default
        # NaN fails both comparisons.
        return value if 0 <= value < float("inf") else default

    def get_default_provider(self) -> str | None:
        return self._get_str("defaultProvider")

    def get_default_model(self) -> str | None:
        return self._get_str("defaultModel")

    def get_theme(self) -> str | None:
        return self._get_str("theme")

    def get_quiet_startup(self) -> bool | Literal["header"]:
        value = self._get("quietStartup")
        if value == "header":
            return "header"
        return value if isinstance(value, bool) else False

    def get_hide_thinking_block(self) -> bool:
        return self._get_bool("hideThinkingBlock")

    def get_default_thinking_level(self) -> str | None:
        value = self._get_str("defaultThinkingLevel")
        if value in THINKING_LEVELS:
            return value
        return None

    def get_default_project_trust(self) -> Literal["ask", "always", "never"]:
        """Return Pi's global-only `ask|always|never` trust default."""

        value = self.state.scopes.get(SCOPE_GLOBAL, {}).get("defaultProjectTrust")
        return value if value in {"ask", "always", "never"} else "ask"

    def set_default_project_trust(
        self, value: Literal["ask", "always", "never"]
    ) -> None:
        """Persist Pi's trust fallback in global settings only."""

        if value not in {"ask", "always", "never"}:
            raise ValueError("defaultProjectTrust must be ask, always, or never")
        self.set_value("defaultProjectTrust", value, scope=SCOPE_GLOBAL)

    def get_enabled_models(self) -> list[str]:
        value = self._get("enabledModels")
        if isinstance(value, list):
            return [entry for entry in value if isinstance(entry, str)]
        return []

    def get_editor_padding_x(self) -> int:
        return self._get_int_in_range("editorPaddingX", low=0, high=3, default=0)

    def get_autocomplete_max_visible(self) -> int:
        return self._get_int_in_range(
            "autocompleteMaxVisible", low=3, high=20, default=5
        )

    def get_session_dir(self) -> str | None:
        return self._get_str("sessionDir")

    def get_http_idle_timeout_ms(self) -> int:
        """Return the effective HTTP idle timeout in ms (``0`` disables).

        Mirrors Pi's ``getHttpIdleTimeoutMs``: unset resolves to the 300-second
        product default, while an invalid (non-int or negative) value raises a
        clear error at read time rather than at load.
        """

        effective = self.effective()
        if "httpIdleTimeoutMs" not in effective:
            return DEFAULT_HTTP_IDLE_TIMEOUT_MS
        value = effective["httpIdleTimeoutMs"]
        return _parse_timeout_ms(value, setting_name="httpIdleTimeoutMs")

    def get_retry_provider_timeout_ms(self) -> int | None:
        """Return the optional provider timeout override in milliseconds."""

        retry = self._get("retry")
        provider = retry.get("provider") if isinstance(retry, dict) else None
        if not isinstance(provider, dict) or "timeoutMs" not in provider:
            return None
        value = provider["timeoutMs"]
        return _parse_timeout_ms(value, setting_name="retry.provider.timeoutMs")

    def get_effective_provider_timeout_ms(self) -> int:
        """Resolve provider override → product HTTP idle timeout."""

        override = self.get_retry_provider_timeout_ms()
        return self.get_http_idle_timeout_ms() if override is None else override

    def get_websocket_connect_timeout_ms(self) -> int:
        """Return the WebSocket open timeout in ms (``0`` disables)."""

        effective = self.effective()
        if "websocketConnectTimeoutMs" not in effective:
            return DEFAULT_WEBSOCKET_CONNECT_TIMEOUT_MS
        value = effective["websocketConnectTimeoutMs"]
        return _parse_timeout_ms(value, setting_name="websocketConnectTimeoutMs")

    def get_prompt_history_enabled(self) -> bool:
        value = self._get("promptHistory")
        if isinstance(value, dict):
            return value.get("enabled") is True
        return False

    def set_default_provider(self, value: str, *, scope: str = SCOPE_GLOBAL) -> None:
        self.set_value("defaultProvider", value, scope=scope)

    def set_default_model(self, value: str, *, scope: str = SCOPE_GLOBAL) -> None:
        self.set_value("defaultModel", value, scope=scope)

    def set_theme(self, value: str, *, scope: str = SCOPE_GLOBAL) -> None:
        self.set_value("theme", value, scope=scope)

    def set_prompt_history_enabled(
        self, value: bool, *, scope: str = SCOPE_GLOBAL
    ) -> None:
        self.set_value("promptHistory.enabled", bool(value), scope=scope)

    def set_enabled_models(
        self, models: list[str], *, scope: str = SCOPE_GLOBAL
    ) -> None:
        self.set_value("enabledModels", list(models), scope=scope)

    # --- resource enablement ----------------------------------------------

    def _get_str_list(self, key: str) -> list[str]:
        value = self._get(key)
        if isinstance(value, list):
            return [entry for entry in value if isinstance(entry, str)]
        return []

    def get_skills_patterns(self) -> list[str]:
        return self._get_str_list("skills")

    def get_prompts_patterns(self) -> list[str]:
        return self._get_str_list("prompts")

    def get_themes_patterns(self) -> list[str]:
        return self._get_str_list("themes")

    def get_extensions_patterns(self) -> list[str]:
        return self._get_str_list("extensions")

    def builtin_extension_enabled(self, name: str) -> bool:
        """Whether ``extensions`` leaves the built-in extension ``name`` on.

        The user-level array decides unless a ``!``, ``+`` or ``-`` entry of
        the project array matches ``builtin:<name>``, for example
        ``-builtin:mcp`` or ``!builtin:*`` (Pi's override rules). Each
        scope's entries are also tried on the path relative to its file's
        directory, resolved against the workspace, as Pi's are against its
        working directory.
        """

        from pipy_harness.native.resource_enablement import (
            is_builtin_extension_enabled,
        )

        state = self.state

        def patterns(scope: str) -> list[object]:
            value = state.scope_body(scope).get("extensions")
            return value if isinstance(value, list) else []

        return is_builtin_extension_enabled(
            name,
            user_patterns=patterns(SCOPE_GLOBAL),
            project_patterns=patterns(SCOPE_PROJECT),
            user_base_dir=self.global_path.parent,
            project_base_dir=(
                self.project_path.parent if self.project_path is not None else None
            ),
            workspace=self.workspace_root,
        )

    @property
    def workspace_root(self) -> Path | None:
        """The directory whose ``.pipy/settings.json`` is the project file."""

        return (
            self.project_path.parent.parent if self.project_path is not None else None
        )

    def get_enable_skill_commands(self) -> bool:
        return self._get_bool("enableSkillCommands", default=True)

    def get_packages(self) -> list[str]:
        """Configured package sources, project scope first.

        Project sources precede user/global sources so a project package
        wins resource-resolution precedence over a user package. The
        `packages` array is read per scope (string sources and
        `{source, ...}` objects) rather than deep-merged, so both scopes'
        sources are kept. Duplicate sources collapse to the first
        occurrence.
        """

        from pipy_harness.native.package_manager import _package_sources

        ordered: list[str] = []
        seen: set[str] = set()
        for scope in (SCOPE_PROJECT, SCOPE_GLOBAL):
            for source in _package_sources(self.raw_scope(scope)):
                if source not in seen:
                    seen.add(source)
                    ordered.append(source)
        return ordered

    def get_package_entries(self) -> list[object]:
        """Configured `packages` entries (string or object-form), project first.

        Like `get_packages` but preserves object-form `{source, extensions,
        skills, prompts, themes}` filters so per-package resource filters
        survive into runtime composition. Entries are returned with an internal
        scope marker so managed git caches resolve from the configured scope,
        not whichever cache happens to exist first. Deduplicated by source
        string (first occurrence — project scope — wins). A relative path in
        the user settings, which only an earlier install or an edit wrote,
        starts at their directory (as in Pi): it never names a project's file.
        """

        from pipy_harness.native.package_manager import (
            _raw_packages,
            _source_of,
            anchored_source,
        )

        ordered: list[object] = []
        seen: set[str] = set()
        for scope in (SCOPE_PROJECT, SCOPE_GLOBAL):
            for entry in _raw_packages(self.raw_scope(scope)):
                source = _source_of(entry)
                if source is not None and scope == SCOPE_GLOBAL:
                    source = anchored_source(source, self.global_path.parent)
                if source is not None and source not in seen:
                    seen.add(source)
                    if isinstance(entry, str):
                        ordered.append(
                            {"source": source, PACKAGE_ENTRY_SCOPE_KEY: scope}
                        )
                    elif isinstance(entry, dict):
                        scoped = copy.deepcopy(entry)
                        scoped["source"] = source
                        scoped[PACKAGE_ENTRY_SCOPE_KEY] = scope
                        ordered.append(scoped)
                    else:
                        ordered.append(entry)
        return ordered

    # --- changelog / telemetry --------------------------------------------

    def get_last_changelog_version(self) -> str | None:
        return self._get_str("lastChangelogVersion")

    def set_last_changelog_version(
        self, version: str, *, scope: str = SCOPE_GLOBAL
    ) -> None:
        self.set_value("lastChangelogVersion", version, scope=scope)

    def get_or_create_device_id(self) -> object:
        """Pi ``getOrCreateDeviceId``: this installation's stable ID.

        Sent to OpenAI as the agent host ID by Sign in with ChatGPT. Created
        (a random UUID) and saved to the global settings on first use. Project
        settings are ignored so a committed project file cannot give every
        clone the same ID. A non-empty stored value is returned as-is; the
        login validates it.
        """

        with self._io_lock:
            device_id = self.raw_scope(SCOPE_GLOBAL).get("deviceId")
            if not device_id:
                device_id = str(uuid.uuid4())
                self.set_value("deviceId", device_id, scope=SCOPE_GLOBAL)
            return device_id

    def get_collapse_changelog(self) -> bool:
        return self._get_bool("collapseChangelog", default=False)

    def get_enable_install_telemetry(self) -> bool:
        # pipy default is OFF (a local uv-driven project, not a published
        # auto-updating binary); this is the one intentional divergence from
        # Pi's default-on telemetry.
        return self._get_bool("enableInstallTelemetry", default=False)

    def set_resource_patterns(
        self, key: str, patterns: list[str], *, scope: str = SCOPE_GLOBAL
    ) -> None:
        if key not in {"skills", "prompts", "themes", "extensions"}:
            raise ValueError(f"unknown resource array: {key!r}")
        self.set_value(key, list(patterns), scope=scope)

    # --- delivery / transport ---------------------------------------------

    def _get_choice(self, key: str, choices: set[str], default: str) -> str:
        value = self._get_str(key)
        return value if value in choices else default

    def get_transport(self) -> str:
        return self._get_choice("transport", {"auto", "sse", "websocket"}, "auto")

    def get_steering_mode(self) -> str:
        return self._get_choice(
            "steeringMode", {"all", "one-at-a-time"}, "one-at-a-time"
        )

    def get_follow_up_mode(self) -> str:
        return self._get_choice(
            "followUpMode", {"all", "one-at-a-time"}, "one-at-a-time"
        )

    # --- nested objects (compaction / retry / branchSummary) --------------

    def _get_nested(self, top: str, key: str) -> Any:
        node = self._get(top)
        return node.get(key) if isinstance(node, dict) else None

    def _nested_bool(self, top: str, key: str, *, default: bool) -> bool:
        value = self._get_nested(top, key)
        return value if isinstance(value, bool) else default

    def _nested_int(self, top: str, key: str, *, default: int) -> int:
        value: object = self._get_nested(top, key)
        if isinstance(value, bool) or not isinstance(value, int):
            return default
        return value

    def capture_compaction_budget_settings(self) -> CompactionBudgetSettings:
        """Read one effective policy without I/O or callbacks under the mutex."""

        with self._state_lock:
            effective = self.effective()
            node = effective.get("compaction", {})
            if not isinstance(node, dict):
                raise ValueError("compaction must be an object")
            enabled = node.get("enabled", True)
            reserve = node.get("reserveTokens", 16384)
            if type(reserve) is not int or reserve < 0:
                raise ValueError(
                    "compaction.reserveTokens must be a nonnegative integer"
                )
            ceiling = node.get("contextWindow")
            if "contextWindow" in node and (type(ceiling) is not int or ceiling <= 0):
                raise ValueError("compaction.contextWindow must be a positive integer")
            return CompactionBudgetSettings(
                enabled if isinstance(enabled, bool) else True, reserve, ceiling
            )

    def get_compaction_context_window(self) -> int | None:
        """Return the ceiling; raise ValueError for any invalid budget field."""

        return self.capture_compaction_budget_settings().context_window

    def get_compaction_enabled(self) -> bool:
        return self._nested_bool("compaction", "enabled", default=True)

    def get_compaction_reserve_tokens(self) -> int:
        return self._nested_int("compaction", "reserveTokens", default=16384)

    def get_compaction_keep_recent_tokens(self) -> int:
        return self._nested_int("compaction", "keepRecentTokens", default=20000)

    def get_retry_enabled(self) -> bool:
        return self._nested_bool("retry", "enabled", default=True)

    def get_retry_max_retries(self) -> int:
        return self._nested_int("retry", "maxRetries", default=3)

    def get_retry_provider_max_retries(self) -> int | None:
        """Return a valid provider-specific retry count, or inherit globally."""

        retry = self._get("retry")
        provider = retry.get("provider") if isinstance(retry, dict) else None
        if not isinstance(provider, dict):
            return None
        value = provider.get("maxRetries")
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        return value

    def get_retry_base_delay_ms(self) -> int:
        return self._nested_int("retry", "baseDelayMs", default=2000)

    def get_retry_provider_max_retry_delay_ms(self) -> int:
        retry = self._get("retry")
        provider = retry.get("provider") if isinstance(retry, dict) else None
        if isinstance(provider, dict):
            value = provider.get("maxRetryDelayMs")
            if isinstance(value, int) and not isinstance(value, bool):
                return value
        return 60000

    def get_image_auto_resize(self) -> bool:
        """``images.autoResize``: tool result images are resized (Pi
        ``getImageAutoResize``)."""

        return self._nested_bool("images", "autoResize", default=True)

    def get_block_images(self) -> bool:
        """``images.blockImages``: tool result images are withheld from
        every provider request (Pi ``getBlockImages``)."""

        return self._nested_bool("images", "blockImages", default=False)

    def get_branch_summary_reserve_tokens(self) -> int:
        return self._nested_int("branchSummary", "reserveTokens", default=16384)

    def get_branch_summary_skip_prompt(self) -> bool:
        return self._nested_bool("branchSummary", "skipPrompt", default=False)

    def _env_flag(self, name: str) -> bool:
        return str(self._env.get(name, "")).strip() == "1"

    def get_show_hardware_cursor(self) -> bool:
        """Hardware-cursor toggle; falls back to the ``PIPY_HARDWARE_CURSOR`` env."""

        value = self._get("showHardwareCursor")
        if isinstance(value, bool):
            return value
        return self._env_flag("PIPY_HARDWARE_CURSOR")

    def get_show_images(self) -> bool:
        """Pi ``getShowImages``: ``terminal.showImages``, default true."""

        return self._nested_bool("terminal", "showImages", default=True)

    def get_image_width_cells(self) -> int:
        """Pi ``getImageWidthCells``: ``terminal.imageWidthCells`` rounded
        down and at least 1; 60 when it is not a finite number."""

        value: object = self._get_nested("terminal", "imageWidthCells")
        if isinstance(value, bool) or not isinstance(value, int | float):
            return 60
        if isinstance(value, int):
            return max(1, value)
        if not math.isfinite(value):
            return 60
        return max(1, math.floor(value))

    def get_clear_on_shrink(self) -> bool:
        """terminal.clearOnShrink toggle; falls back to ``PIPY_CLEAR_ON_SHRINK`` env."""

        value = self._get_nested("terminal", "clearOnShrink")
        if isinstance(value, bool):
            return value
        return self._env_flag("PIPY_CLEAR_ON_SHRINK")


def retry_policy_from_settings(manager: SettingsManager) -> "RetryPolicy":
    """Map the ``retry.*`` settings onto the provider HTTP ``RetryPolicy``.

    ``retry.maxRetries`` (n retries) becomes ``max_attempts = n + 1``;
    ``retry.baseDelayMs`` and ``retry.provider.maxRetryDelayMs`` convert ms→s.
    ``retry.enabled = false`` yields a single attempt (no retries). Values are
    clamped to the ``RetryPolicy`` bounds so a misconfigured settings file never
    raises at construction time.
    """

    from .retry import RetryPolicy

    if not manager.get_retry_enabled():
        return RetryPolicy(max_attempts=1)

    provider_max_retries = manager.get_retry_provider_max_retries()
    max_retries = (
        manager.get_retry_max_retries()
        if provider_max_retries is None
        else provider_max_retries
    )
    max_attempts = max(1, min(10, max_retries + 1))
    initial = manager.get_retry_base_delay_ms() / 1000.0
    initial = min(30.0, initial) if initial > 0 else 0.5
    max_delay = manager.get_retry_provider_max_retry_delay_ms() / 1000.0
    max_delay = max(initial, min(120.0, max_delay))
    return RetryPolicy(
        max_attempts=max_attempts,
        initial_delay_seconds=initial,
        max_delay_seconds=max_delay,
    )


def settings_report_lines(manager: SettingsManager) -> list[str]:
    """Safe, human-readable resolved-settings lines for the ``/settings`` view.

    Reports the resolved (effective) values for the delivery/transport,
    compaction/retry/branch-summary, and display settings so the surface shows
    what is in effect — including keys pipy accepts and round-trips but does not
    yet honor. Contains no secrets (auth stays in the dedicated auth stores).
    """

    theme = manager.get_theme() or "(default)"
    enabled_models = manager.get_enabled_models()
    models_text = ", ".join(enabled_models) if enabled_models else "(full catalog)"
    return [
        "  settings (resolved):",
        f"    theme: {theme}",
        f"    quietStartup: {manager.get_quiet_startup()}",
        f"    hideThinkingBlock: {manager.get_hide_thinking_block()}",
        f"    promptHistory.enabled: {manager.get_prompt_history_enabled()}",
        f"    transport: {manager.get_transport()}",
        f"    steering: {manager.get_steering_mode()}",
        f"    followUp: {manager.get_follow_up_mode()}",
        f"    scopedModels: {models_text}",
        _compaction_budget_display(manager),
        "    retry: "
        f"enabled={manager.get_retry_enabled()}, "
        f"maxRetries={manager.get_retry_max_retries()}, "
        f"baseDelayMs={manager.get_retry_base_delay_ms()}, "
        "provider.maxRetries="
        f"{manager.get_retry_provider_max_retries() if manager.get_retry_provider_max_retries() is not None else '(inherit)'}, "
        f"provider.maxRetryDelayMs={manager.get_retry_provider_max_retry_delay_ms()}",
        "    branchSummary: "
        f"reserveTokens={manager.get_branch_summary_reserve_tokens()}, "
        f"skipPrompt={manager.get_branch_summary_skip_prompt()}",
        "    codemode: "
        f"mode={manager.get_codemode_mode()}, "
        f"inlineBudget={manager.get_codemode_inline_budget()}",
        f"    defaultThinkingLevel: {manager.get_default_thinking_level() or '(default)'}",
        "    display: "
        f"editorPaddingX={manager.get_editor_padding_x()}, "
        f"autocompleteMaxVisible={manager.get_autocomplete_max_visible()}, "
        f"showHardwareCursor={manager.get_show_hardware_cursor()}, "
        f"clearOnShrink={manager.get_clear_on_shrink()}, "
        f"showImages={manager.get_show_images()}, "
        f"imageWidthCells={manager.get_image_width_cells()}",
        f"    httpIdleTimeoutMs: {_http_idle_timeout_display(manager)}",
        f"    retry.provider.timeoutMs: {_provider_timeout_display(manager)}",
        f"    effectiveProviderTimeoutMs: {_effective_provider_timeout_display(manager)}",
        f"    websocketConnectTimeoutMs: {_websocket_connect_timeout_display(manager)}",
        f"    sessionDir: {manager.get_session_dir() or '(default)'}",
    ]


def _compaction_budget_display(manager: SettingsManager) -> str:
    try:
        policy = manager.capture_compaction_budget_settings()
    except ValueError as exc:
        return f"    compaction: (invalid: {exc})"
    ceiling = (
        "(declared model or unknown)"
        if policy.context_window is None
        else str(policy.context_window)
    )
    return (
        f"    compaction: enabled={policy.enabled}, "
        f"reserveTokens={policy.reserve_tokens} (estimated output allowance), "
        f"contextWindow={ceiling}, "
        f"keepRecentTokens={manager.get_compaction_keep_recent_tokens()}"
    )


def _http_idle_timeout_display(manager: SettingsManager) -> str:
    try:
        value = manager.get_http_idle_timeout_ms()
    except ValueError:
        return "(invalid)"
    return str(value)


def _provider_timeout_display(manager: SettingsManager) -> str:
    try:
        value = manager.get_retry_provider_timeout_ms()
    except ValueError:
        return "(invalid)"
    return "(inherit)" if value is None else str(value)


def _effective_provider_timeout_display(manager: SettingsManager) -> str:
    try:
        return str(manager.get_effective_provider_timeout_ms())
    except ValueError:
        return "(invalid)"


def _websocket_connect_timeout_display(manager: SettingsManager) -> str:
    try:
        return str(manager.get_websocket_connect_timeout_ms())
    except ValueError:
        return "(invalid)"


def _parse_timeout_ms(value: object, *, setting_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(
            f"{setting_name} must be a non-negative integer; got {value!r}"
        )
    return value


def timeout_ms_to_seconds(value: int) -> float | None:
    """Convert a validated millisecond timeout; zero means disabled."""

    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"timeout must be a non-negative integer; got {value!r}")
    return None if value == 0 else value / 1000.0


def local_state_base_defaults(
    *,
    provider: str | None = None,
    model: str | None = None,
    theme: str | None = None,
    prompt_history_enabled: bool | None = None,
) -> dict[str, Any]:
    """Build a base-defaults dict from existing local-state store values.

    Used to surface ``NativeDefaultsStore`` / ``NativeThemeStore`` /
    ``PromptHistoryStore`` values through the settings system as the lowest
    layer, so they show through when no settings file sets the key — without
    rewriting or breaking the runtime-state files. Absent values are omitted so
    they do not mask higher layers.
    """

    base: dict[str, Any] = {}
    if provider is not None:
        base["defaultProvider"] = provider
    if model is not None:
        base["defaultModel"] = model
    if theme is not None:
        base["theme"] = theme
    if prompt_history_enabled is not None:
        base["promptHistory"] = {"enabled": bool(prompt_history_enabled)}
    return base
