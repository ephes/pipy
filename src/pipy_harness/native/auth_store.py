"""Pipy auth store + per-request auth/header resolution (M6).

Pipy analogue of Pi's ``AuthStorage`` (auth-storage.ts) +
``ModelRegistry.getApiKeyAndHeaders`` (model-registry.ts) +
``resolveConfigValue`` (resolve-config-value.ts) + ``env-api-keys.ts``.

Resolution priority for a per-request API key (Pi's order):

1. runtime ``--api-key`` override
2. stored ``api_key`` in ``auth.json`` (resolved as literal/env-name/``!command``;
   a command runs once per process, as Pi caches it)
3. stored OAuth token (refresh-on-expiry is the OAuth layer's job, M7)
4. provider env var(s)
5. the provider's ``models.json`` ``apiKey`` (literal/env-name/``!command``),
   resolved by the catalog layer *after* the auth-store path

Secrets, ``!command`` values, refresh tokens, and ``Authorization`` headers are
never archived. Status checks never execute ``!command`` values and never
refresh tokens. Stdlib only (``json``/``subprocess``/``os``/``stat``).
"""

from __future__ import annotations

import fcntl
import json
import os
import selectors
import signal
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Protocol

from pipy_harness.native.fuzzy import js_trim

CommandRunner = Callable[[str], str | None]
OAuthTokenResolver = Callable[[str, Mapping[str, object]], str | None]


class CredentialLookup(Protocol):
    """Read-only credential input to the existing resolution policy."""

    def get(self, provider: str) -> dict[str, object] | None: ...


# --------------------------------------------------------------------------- #
# resolve_config_value (literal / env-name / !command)
# --------------------------------------------------------------------------- #


_read_command_output = os.read
_COMMAND_TIMEOUT = 10.0
# Node's default `maxBuffer` of `execSync`, which Pi runs the command with.
_COMMAND_OUTPUT_LIMIT = 1024 * 1024
_COMMAND_CLEANUP_GRACE = 0.2
_COMMAND_CLEANUP_POLL = 0.01
# Bound separately so cleanup keeps real time when the lookup clock is replaced.
_cleanup_monotonic = time.monotonic
_cleanup_sleep = time.sleep


def _command_group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _wait_for_command_group(process: subprocess.Popen[bytes]) -> bool:
    """Wait up to the cleanup grace for the reaped child's whole group to exit."""
    deadline = _cleanup_monotonic() + _COMMAND_CLEANUP_GRACE
    while True:
        # Reap the direct child first: an unreaped leader keeps its group alive.
        if process.poll() is not None and not _command_group_alive(process.pid):
            return True
        if _cleanup_monotonic() >= deadline:
            return False
        _cleanup_sleep(_COMMAND_CLEANUP_POLL)


def _stop_command(process: subprocess.Popen[bytes]) -> None:
    """Terminate the owned group, including children holding capture pipes.

    Surviving descendants get the TERM grace even when the direct child has
    already exited; KILL follows only if the group outlives it.
    """
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
        except OSError:
            pass
        if _wait_for_command_group(process):
            return
    process.wait(timeout=_COMMAND_CLEANUP_GRACE)


def _capture_command(process: subprocess.Popen[bytes], deadline: float) -> bytes | None:
    """The command's stdout; ``None`` past the deadline or the output limit."""

    assert process.stdout is not None
    output = bytearray()
    with selectors.DefaultSelector() as selector:
        os.set_blocking(process.stdout.fileno(), False)
        selector.register(process.stdout, selectors.EVENT_READ)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            for key, _ in selector.select(remaining):
                chunk = _read_command_output(
                    key.fd, min(65536, _COMMAND_OUTPUT_LIMIT - len(output) + 1)
                )
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                output.extend(chunk)
                if len(output) > _COMMAND_OUTPUT_LIMIT:
                    return None
    return bytes(output)


def _default_run_command(command: str) -> str | None:
    try:
        process = subprocess.Popen(  # noqa: S602 - explicit user-configured command
            command,
            shell=True,
            # As Pi (`stdio: ["ignore", "pipe", "ignore"]`): the command gets
            # no stdin, so it can neither take a piped prompt or RPC input
            # nor wait for the terminal.
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            # As Pi: stderr is not read, so it does not count toward the limit.
            stderr=subprocess.DEVNULL,
            process_group=0,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    completed = False
    try:
        deadline = time.monotonic() + _COMMAND_TIMEOUT
        output = _capture_command(process, deadline)
        if output is None:
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        returncode = process.wait(timeout=remaining)
        completed = True
        if returncode != 0:
            return None
        # Node's execSync decodes with replacement characters and Pi trims
        # with String.prototype.trim, which also drops U+FEFF.
        value = js_trim(output.decode("utf-8", errors="replace"))
        return value or None
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    finally:
        if not completed:
            try:
                _stop_command(process)
            except (OSError, subprocess.SubprocessError):
                pass
        if process.stdout is not None:
            process.stdout.close()


def resolve_config_value(
    value: str,
    *,
    env: Mapping[str, str],
    run_command: CommandRunner | None = None,
) -> str | None:
    """Resolve a config value: ``!command`` -> stdout, env-name -> env, else literal.

    Mirrors Pi's ``resolveConfigValue``: ``process.env[config] || config``.
    """

    if value.startswith("!"):
        runner = run_command or _default_run_command
        result = runner(value[1:])
        if result is None:
            return None
        stripped = js_trim(result)
        return stripped or None
    return env.get(value) or value


# Pi ``commandResultCache`` (resolve-config-value.ts): what a stored
# ``!command`` printed, or ``None`` when it failed, by the value, for the
# lifetime of the process. The lock is held while a command runs, so threads
# that ask for the same key at once run it once.
_stored_command_results: dict[str, str | None] = {}
_stored_command_lock = threading.Lock()


def resolve_stored_key(
    value: str,
    *,
    env: Mapping[str, str],
    run_command: CommandRunner | None = None,
) -> str | None:
    """Resolve the ``key`` of an ``auth.json`` ``api_key`` entry as
    :func:`resolve_config_value` does, running a ``!command`` once per
    process: later calls get its first result, also a failure.

    Pi's ``AuthStorage.read`` resolves a stored key with the cached
    ``resolveConfigValue``; a ``models.json`` ``apiKey`` and the headers are
    resolved uncached (``resolveConfigValueOrThrow``), so those stay with
    :func:`resolve_config_value`.
    """

    if not value.startswith("!"):
        return resolve_config_value(value, env=env)
    with _stored_command_lock:
        if value not in _stored_command_results:
            _stored_command_results[value] = resolve_config_value(
                value, env=env, run_command=run_command
            )
        return _stored_command_results[value]


def clear_stored_command_results() -> None:
    """Forget every stored ``!command`` result (Pi ``clearConfigValueCache``,
    for tests)."""

    with _stored_command_lock:
        _stored_command_results.clear()


# --------------------------------------------------------------------------- #
# Provider env-credential detection (env-api-keys.ts analogue, pipy names)
# --------------------------------------------------------------------------- #


# API-key env vars per provider (env-api-keys.ts parity, pipy provider names).
# Providers that require OAuth tokens (openai-codex) have no env entry: env
# lookup "will not return API keys for providers that require OAuth tokens".
_API_KEY_ENV_VARS: dict[str, tuple[str, ...]] = {
    "openai": ("OPENAI_API_KEY",),
    "openai-completions": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_OAUTH_TOKEN", "ANTHROPIC_API_KEY"),
    "google": ("GEMINI_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
    "mistral": ("MISTRAL_API_KEY",),
    "azure-openai": ("AZURE_OPENAI_API_KEY",),
    "cloudflare": ("CLOUDFLARE_API_KEY",),
    "github-copilot": ("COPILOT_GITHUB_TOKEN",),
    "xai": ("XAI_API_KEY",),
    "google-vertex": ("GOOGLE_CLOUD_API_KEY",),
}

_AMBIENT_AUTHENTICATED = "<authenticated>"


def find_env_keys(provider: str, env: Mapping[str, str]) -> list[str] | None:
    """Names of configured API-key env vars for a provider (excludes ambient)."""

    names = _API_KEY_ENV_VARS.get(provider)
    if not names:
        return None
    found = [name for name in names if env.get(name)]
    return found or None


def _bedrock_ambient(env: Mapping[str, str]) -> bool:
    return bool(
        env.get("AWS_PROFILE")
        or (env.get("AWS_ACCESS_KEY_ID") and env.get("AWS_SECRET_ACCESS_KEY"))
        or env.get("AWS_BEARER_TOKEN_BEDROCK")
        or env.get("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI")
        or env.get("AWS_CONTAINER_CREDENTIALS_FULL_URI")
        or env.get("AWS_WEB_IDENTITY_TOKEN_FILE")
    )


def _vertex_adc(env: Mapping[str, str]) -> bool:
    gac = env.get("GOOGLE_APPLICATION_CREDENTIALS")
    if gac:
        has_creds = Path(gac).expanduser().exists()
    else:
        # Fall back to the default ADC path (env-api-keys.ts).
        has_creds = (
            Path.home() / ".config" / "gcloud" / "application_default_credentials.json"
        ).exists()
    has_project = bool(env.get("GOOGLE_CLOUD_PROJECT") or env.get("GCLOUD_PROJECT"))
    has_location = bool(env.get("GOOGLE_CLOUD_LOCATION"))
    return has_creds and has_project and has_location


def env_api_key(provider: str, env: Mapping[str, str]) -> str | None:
    """API key (or ``<authenticated>`` for ambient creds) from env, or ``None``.

    Mirrors ``getEnvApiKey`` plus the provider-specific ambient sources for
    Amazon Bedrock and Google Vertex ADC.
    """

    keys = find_env_keys(provider, env)
    if keys:
        return env.get(keys[0])

    if provider == "google-vertex" and _vertex_adc(env):
        return _AMBIENT_AUTHENTICATED
    if provider == "amazon-bedrock" and _bedrock_ambient(env):
        return _AMBIENT_AUTHENTICATED
    return None


# --------------------------------------------------------------------------- #
# models.json provider request config (auth-relevant subset)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class ProviderAuthRequestConfig:
    api_key: str | None = None
    headers: Mapping[str, str] | None = None
    auth_header: bool = False


# --------------------------------------------------------------------------- #
# Auth store
# --------------------------------------------------------------------------- #


def default_auth_store_path() -> Path:
    configured = os.environ.get("PIPY_AUTH_DIR")
    base = (
        Path(configured).expanduser()
        if configured
        else Path.home() / ".local" / "state" / "pipy" / "auth"
    )
    return base / "auth.json"


class _FrozenAuthList(tuple[object, ...]):
    def __eq__(self, other: object) -> bool:
        return type(other) is _FrozenAuthList and tuple.__eq__(self, other)

    __ne__ = object.__ne__
    __hash__ = tuple.__hash__


def _freeze_auth_value(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {str(key): _freeze_auth_value(item) for key, item in value.items()}
        )
    if isinstance(value, _FrozenAuthList):
        return value
    if isinstance(value, list):
        return _FrozenAuthList(_freeze_auth_value(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze_auth_value(item) for item in value)
    return value


def _detach_auth_value(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _detach_auth_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_detach_auth_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_detach_auth_value(item) for item in value)
    return value


def _thaw_auth_value(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _thaw_auth_value(item) for key, item in value.items()}
    if isinstance(value, _FrozenAuthList):
        return [_thaw_auth_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_thaw_auth_value(item) for item in value)
    if isinstance(value, list):
        return [_thaw_auth_value(item) for item in value]
    return value


def _detach_auth_data(value: Mapping[str, object]) -> dict[str, object]:
    return {
        str(provider): _detach_auth_value(entry) for provider, entry in value.items()
    }


def _freeze_auth_data(value: Mapping[str, object]) -> Mapping[str, object]:
    return MappingProxyType(
        {provider: _freeze_auth_value(entry) for provider, entry in value.items()}
    )


_EMPTY_AUTH_RELOAD_DATA: Mapping[str, object] = MappingProxyType({})


@dataclass(slots=True)
class AuthStoreReloadValue:
    """Redacted owner token and detached live-shape replacement."""

    expected_owner_token: object | None = field(repr=False)
    replacement_owner_token: object | None = field(repr=False)
    data: Mapping[str, object] = field(repr=False)
    validated_data: Mapping[str, object] = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.expected_owner_token) is not object:
            raise TypeError("expected_owner_token must be an exact object")
        if type(self.replacement_owner_token) is not object:
            raise TypeError("replacement_owner_token must be an exact object")
        self.data = _detach_auth_data(self.data)
        self.validated_data = _freeze_auth_data(self.validated_data)


class AuthStore:
    """Owner-only JSON credential store keyed by provider name.

    This synchronous owner is confined to the single session thread and is not
    thread-safe. ``path`` is immutable by contract after construction; callers
    mutate credentials only through ``set()``, ``remove()``, and ``reload()``.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_auth_store_path()
        self._data: Mapping[str, object] = {}
        self._reload_identity = object()
        self._load()

    def _read_data(self) -> dict[str, object]:
        return _read_auth_file(self.path)

    def _load(self) -> None:
        self._data = self._read_data()
        self._reload_identity = object()

    def reload(self) -> None:
        self._load()

    def capture_reload_expected(self) -> object:
        return self._reload_identity

    def prepare_reload_data_from_snapshot(
        self, expected_owner_token: object
    ) -> AuthStoreReloadValue:
        replacement = self._read_data()
        prepared = AuthStoreReloadValue(
            expected_owner_token=expected_owner_token,
            replacement_owner_token=object(),
            data=replacement,
            validated_data=replacement,
        )
        if not self.validate_prepared_reload_data(prepared):
            raise ValueError("invalid prepared auth replacement")
        return prepared

    def prepare_reload_data(self) -> AuthStoreReloadValue:
        return self.prepare_reload_data_from_snapshot(self.capture_reload_expected())

    def validate_prepared_reload_data(self, prepared: object) -> bool:
        return (
            type(prepared) is AuthStoreReloadValue
            and _freeze_auth_data(prepared.data) == prepared.validated_data
        )

    def reload_data_matches_expected(self, prepared: object) -> bool:
        return (
            type(prepared) is AuthStoreReloadValue
            and prepared.expected_owner_token is self._reload_identity
        )

    def publish_reload_data(self, prepared: AuthStoreReloadValue) -> None:
        if prepared.expected_owner_token is None:
            return
        self._data = prepared.data
        self._reload_identity = prepared.replacement_owner_token
        prepared.data = _EMPTY_AUTH_RELOAD_DATA
        prepared.validated_data = _EMPTY_AUTH_RELOAD_DATA
        prepared.expected_owner_token = None
        prepared.replacement_owner_token = None

    def get(self, provider: str) -> dict[str, object] | None:
        entry = self._data.get(provider)
        if not isinstance(entry, Mapping):
            return None
        return {str(name): _thaw_auth_value(value) for name, value in entry.items()}

    def set(self, provider: str, entry: Mapping[str, object]) -> None:
        """Pi ``AuthStorage.modify``: a locked single-key merge into the file.

        The file is re-read under the auth-file lock, so an entry another
        writer changed meanwhile (a rotated OAuth refresh token persisted by a
        worker thread or another process) is kept, not reverted. Raises
        :class:`AuthFileUnreadableError` when the file exists but is damaged.
        """

        detached = _detach_auth_value(entry)
        with auth_file_lock(self.path):
            merged = _read_auth_file_for_update(self.path)
            merged[provider] = detached
            _write_auth_file(self.path, merged)
        self._data = merged
        self._reload_identity = object()

    def remove(self, provider: str) -> bool:
        """Pi ``AuthStorage.delete``: a locked single-key removal."""

        with auth_file_lock(self.path):
            merged = _read_auth_file_for_update(self.path)
            removed = provider in merged or provider in self._data
            if not removed:
                return False
            merged.pop(provider, None)
            _write_auth_file(self.path, merged)
        self._data = merged
        self._reload_identity = object()
        return True


@dataclass(frozen=True, repr=False)
class CredentialSnapshot:
    """Detached lookup for workers; no mutable AuthStore or refresh authority."""

    _entries: Mapping[str, object]

    def get(self, provider: str) -> dict[str, object] | None:
        entry = self._entries.get(provider)
        if not isinstance(entry, Mapping):
            return None
        return {str(key): _thaw_auth_value(value) for key, value in entry.items()}


def read_credential_snapshot(path: Path) -> CredentialSnapshot:
    """Read under the existing auth lock; resolution/refresh stays off the lock."""
    with auth_file_lock(path):
        return CredentialSnapshot(_freeze_auth_data(_read_auth_file(path)))


_AUTH_FILE_THREAD_LOCK = threading.Lock()


@contextmanager
def auth_file_lock(path: Path) -> Iterator[None]:
    """Exclusive lock over one ``auth.json`` across threads and processes.

    Pi serializes auth-file changes with ``proper-lockfile``; pipy takes an
    in-process lock plus ``fcntl.flock`` on an ``auth.json.lock`` sidecar.
    """

    with _AUTH_FILE_THREAD_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass
        lock_path = path.with_name(f"{path.name}.lock")
        fd = os.open(str(lock_path), os.O_CREAT | os.O_WRONLY, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


class AuthFileUnreadableError(OSError):
    """``auth.json`` exists but cannot be read, so nothing may be written."""


def _read_auth_file_for_update(path: Path) -> dict[str, object]:
    """The entries a write must keep. Only a missing or empty file has none.

    Raises :class:`AuthFileUnreadableError` for anything else that is not a
    JSON object: written back as empty, it would lose every other login.
    """

    try:
        # Pi ``stripBom``: a leading byte order mark is not part of the JSON.
        text = path.read_text(encoding="utf-8").removeprefix("\ufeff")
        body = json.loads(text) if text.strip() else {}
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as exc:
        reason = f"invalid JSON at line {exc.lineno}, column {exc.colno}"
    except UnicodeDecodeError:
        reason = "not UTF-8 text"
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
    else:
        if isinstance(body, dict):
            return _detach_auth_data(body)
        reason = "not a JSON object"
    # Never chained: the decoder's error carries the file's text.
    raise AuthFileUnreadableError(
        f"{path} was left unchanged because it cannot be read ({reason}). "
        "Repair or move the file, then try again."
    )


def _read_auth_file(path: Path) -> dict[str, object]:
    try:
        return _read_auth_file_for_update(path)
    except AuthFileUnreadableError:
        return {}


def _write_auth_file(path: Path, data: Mapping[str, object]) -> None:
    temporary = path.with_name(f"{path.name}.partial")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(_thaw_auth_value(data), handle, indent=2, sort_keys=True)
        handle.write("\n")
    temporary.chmod(stat.S_IRUSR | stat.S_IWUSR)
    temporary.replace(path)
    path.chmod(stat.S_IRUSR | stat.S_IWUSR)


def modify_stored_credential(
    path: Path,
    provider: str,
    modify: Callable[[dict[str, object] | None], Mapping[str, object] | None],
) -> dict[str, object] | None:
    """Pi ``AuthStorage.modify`` for one provider entry of ``auth.json``.

    Under the auth-file lock, reads the current entry, calls ``modify`` with it
    and, when ``modify`` returns a replacement, writes only that key. Returns
    the replacement, or the current entry when ``modify`` returns ``None``.
    Thread-agnostic: it never touches an :class:`AuthStore` instance.
    """

    with auth_file_lock(path):
        data = _read_auth_file_for_update(path)
        entry = data.get(provider)
        current = dict(entry) if isinstance(entry, dict) else None
        replacement = modify(current)
        if replacement is None:
            return current
        detached = _detach_auth_value(replacement)
        assert isinstance(detached, dict)
        data[provider] = detached
        _write_auth_file(path, data)
        return dict(detached)


# --------------------------------------------------------------------------- #
# Availability + status
# --------------------------------------------------------------------------- #


def provider_available(
    provider: str,
    *,
    store: CredentialLookup,
    env: Mapping[str, str],
    models_json_config: ProviderAuthRequestConfig | None = None,
) -> bool:
    """Pi's ``hasAuth`` analogue, extended to consult models.json keys."""

    if store.get(provider) is not None:
        return True
    if env_api_key(provider, env):
        return True
    # Only a models.json apiKey counts as an auth source (Pi: hasConfiguredAuth
    # checks providerRequestConfigs.apiKey !== undefined). Request headers alone
    # are not auth.
    if models_json_config is not None and models_json_config.api_key:
        return True
    return False


@dataclass(frozen=True, slots=True)
class AuthStatus:
    configured: bool
    source: str | None = None
    label: str | None = None


def provider_auth_status(
    provider: str,
    *,
    store: CredentialLookup,
    env: Mapping[str, str],
    models_json_config: ProviderAuthRequestConfig | None = None,
    runtime_api_key: str | None = None,
    run_command: CommandRunner | None = None,  # accepted but never invoked here
) -> AuthStatus:
    """Auth status with source labels. Never executes ``!command`` or refreshes.

    Mirrors Pi's ``getAuthStatus`` (stored/runtime/environment) extended with
    the model-registry ``models_json_key``/``models_json_command`` labels.
    """

    del run_command  # status must not execute commands
    # AuthStorage.getAuthStatus order (stored/runtime/environment), then the
    # ModelRegistry.getProviderAuthStatus models.json layer. Ambient credentials
    # (Bedrock/Vertex) are intentionally NOT labelled here — Pi's status only
    # reports actual API-key env vars from findEnvKeys.
    if store.get(provider) is not None:
        return AuthStatus(configured=True, source="stored")
    if runtime_api_key:
        return AuthStatus(configured=False, source="runtime", label="--api-key")
    keys = find_env_keys(provider, env)
    if keys:
        return AuthStatus(configured=False, source="environment", label=keys[0])
    if models_json_config is not None and models_json_config.api_key:
        api_key = models_json_config.api_key
        if api_key.startswith("!"):
            return AuthStatus(configured=True, source="models_json_command")
        if env.get(api_key):
            # The configured value names an env var that is set.
            return AuthStatus(configured=True, source="environment", label=api_key)
        return AuthStatus(configured=True, source="models_json_key")
    return AuthStatus(configured=False)


# --------------------------------------------------------------------------- #
# Per-request auth resolution
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class ResolvedRequestAuth:
    ok: bool
    api_key: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    configured_headers: dict[str, str] = field(default_factory=dict, repr=False)
    # The ``!command`` of each configured header one supplied.
    header_commands: dict[str, str] = field(default_factory=dict, repr=False)


def _stored_api_key(
    store: CredentialLookup,
    provider: str,
    env: Mapping[str, str],
    run_command: CommandRunner | None,
    oauth_token_resolver: OAuthTokenResolver | None,
) -> str | None:
    cred = store.get(provider)
    if cred is None:
        return None
    cred_type = cred.get("type")
    if cred_type == "api_key":
        key = cred.get("key")
        if isinstance(key, str):
            return resolve_stored_key(key, env=env, run_command=run_command)
        return None
    if cred_type == "oauth":
        if oauth_token_resolver is not None:
            return oauth_token_resolver(provider, cred)
        access = cred.get("access")
        return access if isinstance(access, str) else None
    return None


def _resolve_request_api_key(
    provider: str,
    *,
    store: CredentialLookup,
    env: Mapping[str, str],
    runtime_api_key: str | None,
    models_json_config: ProviderAuthRequestConfig | None,
    run_command: CommandRunner | None,
    oauth_token_resolver: OAuthTokenResolver | None,
) -> str | None:
    """Resolve only the prioritized credential sources for one request."""

    if runtime_api_key:
        return runtime_api_key
    api_key = _stored_api_key(store, provider, env, run_command, oauth_token_resolver)
    if api_key is not None:
        return api_key
    api_key = env_api_key(provider, env)
    if api_key is not None:
        return api_key
    if models_json_config is not None and models_json_config.api_key:
        return resolve_config_value(
            models_json_config.api_key, env=env, run_command=run_command
        )
    return None


def _resolve_request_headers(
    *,
    models_json_config: ProviderAuthRequestConfig | None,
    model_headers: Mapping[str, str] | None,
    env: Mapping[str, str],
    run_command: CommandRunner | None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Resolve models.json headers before model headers, preserving overwrites;
    and the ``!command`` of each header one supplied."""

    headers: dict[str, str] = {}
    commands: dict[str, str] = {}
    configured_headers = (
        models_json_config.headers if models_json_config is not None else None
    )
    for raw_headers in (configured_headers, model_headers):
        if raw_headers:
            for name, raw in raw_headers.items():
                resolved = resolve_config_value(raw, env=env, run_command=run_command)
                if resolved is not None:
                    headers[name] = resolved
                    commands.pop(name, None)
                    if raw.startswith("!"):
                        commands[name] = raw
    return headers, commands


def _finalize_request_auth(
    provider: str,
    *,
    api_key: str | None,
    headers: dict[str, str],
    header_commands: dict[str, str],
    auth_header: bool,
) -> ResolvedRequestAuth:
    """Apply authHeader's failure/overwrite contract to resolved values."""

    configured_headers = dict(headers)
    if auth_header:
        if not api_key:
            # Pi returns ok:false when authHeader is set but no key resolves.
            return ResolvedRequestAuth(
                ok=False, error=f'No API key found for "{provider}"'
            )
        headers["Authorization"] = f"Bearer {api_key}"
    return ResolvedRequestAuth(
        ok=True,
        api_key=api_key,
        headers=headers,
        configured_headers=configured_headers,
        header_commands=header_commands,
    )


def resolve_request_auth(
    provider: str,
    *,
    store: CredentialLookup,
    env: Mapping[str, str],
    runtime_api_key: str | None = None,
    models_json_config: ProviderAuthRequestConfig | None = None,
    model_headers: Mapping[str, str] | None = None,
    env_for_headers: Mapping[str, str] | None = None,
    run_command: CommandRunner | None = None,
    oauth_token_resolver: OAuthTokenResolver | None = None,
) -> ResolvedRequestAuth:
    """Resolve the API key + headers for a request using Pi's priority order."""

    api_key = _resolve_request_api_key(
        provider,
        store=store,
        env=env,
        runtime_api_key=runtime_api_key,
        models_json_config=models_json_config,
        run_command=run_command,
        oauth_token_resolver=oauth_token_resolver,
    )
    headers, header_commands = _resolve_request_headers(
        models_json_config=models_json_config,
        model_headers=model_headers,
        env=env_for_headers if env_for_headers is not None else env,
        run_command=run_command,
    )
    return _finalize_request_auth(
        provider,
        api_key=api_key,
        headers=headers,
        header_commands=header_commands,
        auth_header=(
            models_json_config.auth_header if models_json_config is not None else False
        ),
    )
