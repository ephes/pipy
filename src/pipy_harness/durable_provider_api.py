"""Provider profiles an embedding program builds for its durable sessions.

:class:`DurableProviderProfile` takes an exact catalog row. These two
functions build that row, so a caller needs neither pipy's catalog nor its
registry of extension providers.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace

from pipy_harness.native.auth_store import default_auth_store_path
from pipy_harness.native.catalog import ContextWindowSource
from pipy_harness.native.durable import extension_provider
from pipy_harness.native.durable.generation_backoff import (
    DEFAULT_RETRY,
    GenerationRetry,
)
from pipy_harness.native.durable.product_values import DurableProviderProfile
from pipy_harness.native.extension_types import ExtensionProvider, RegisteredProvider
from pipy_harness.native.provider import ProviderPort


def custom_provider_profile(
    provider: str,
    model: str,
    factory: Callable[[], ProviderPort],
    *,
    context_window: int = 128_000,
    retry: GenerationRetry = DEFAULT_RETRY,
) -> DurableProviderProfile:
    """The profile of a model the embedding program provides itself.

    ``factory`` builds a port for every attempt, also when a request is sent
    again after a restart; the port's results must name ``provider`` and
    ``model``. ``retry`` covers requests a crash cut off and transient
    failures, which ``metadata={"retryable": True}`` marks; an exception from
    ``complete()`` ends the run. A store keeps these two names: reopen it with a profile of the
    same names. ``context_window`` is the size in tokens compaction works
    with. The model takes text only.

    ``factory`` stays registered until the process ends, so reuse a profile
    instead of building one for each request. The profile is for the durable
    factories (``create_durable_product_session`` and the like).
    """
    if any(type(name) is not str or not name for name in (provider, model)):
        raise ValueError("provider and model must be nonempty strings")
    if not callable(factory):
        raise ValueError("factory must be callable")
    if type(context_window) is not int or context_window <= 0:
        raise ValueError("context_window must be a positive integer")
    registered = RegisteredProvider(
        ExtensionProvider(provider, model, (model,), lambda _context: factory()),
        "sdk",
    )
    bound = extension_provider.bind(registered, model)
    try:
        return DurableProviderProfile(
            replace(
                bound,
                context_window=context_window,
                context_window_source=ContextWindowSource.CONFIGURED,
            ),
            # Named only: no credential is read for such a provider.
            auth_path=default_auth_store_path().absolute(),
            env={},
            retry=retry,
        )
    except BaseException:
        extension_provider.unbind(bound)
        raise


def catalog_provider_profile(
    provider: str,
    model: str,
    *,
    env: Mapping[str, str],
    like: str | None = None,
    thinking: str | None = None,
    retry: GenerationRetry = DEFAULT_RETRY,
) -> DurableProviderProfile:
    """The profile of a model in pipy's catalog, with pipy's own login.

    The catalog is the built-in one with the user's ``models.json``; the
    login is the auth file ``pipy`` itself uses. ``env`` replaces the process's
    environment for API keys and for the variables that place ``models.json``
    (without them: the process's home directory). ``like`` names a model of
    ``provider`` whose row serves a ``model`` the catalog does not list yet.
    An unknown model or thinking level or an unreadable ``models.json``
    raises ``ValueError``.
    """
    # Loading the catalog and the pricing is work only this caller needs.
    from pipy_harness.native.catalog_state import ProviderCatalogState
    from pipy_harness.native.repl.turn_leaves import pricing_from_cost
    from pipy_harness.native.thinking import validate_thinking_level

    if thinking is not None:
        level, problem = validate_thinking_level(thinking)
        if level is None:
            raise ValueError(problem)
    catalog = ProviderCatalogState(env=env)
    if catalog.error is not None:
        raise ValueError(catalog.error)
    spec = catalog.find(provider, model)
    if spec is None and like is not None:
        row = catalog.find(provider, like)
        if row is not None:
            spec = replace(
                row,
                model_id=model,
                display_name=model,
                context_window_source=ContextWindowSource.FALLBACK,
            )
    if spec is None:
        tried = model if like is None else f"{model} or {like}"
        raise ValueError(f"pipy's catalog has no model {tried} of {provider}")
    assert catalog.auth_store is not None
    return DurableProviderProfile(
        spec,
        auth_path=catalog.auth_store.path.absolute(),
        env=env,
        config=catalog._models_json_auth(spec.provider_name),
        thinking=thinking,
        pricing=pricing_from_cost(spec.cost),
        retry=retry,
    )
