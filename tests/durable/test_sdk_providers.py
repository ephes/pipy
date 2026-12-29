"""The SDK's own profiles: a program's model and a model of the catalog."""

from __future__ import annotations

import ast
import asyncio
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from pipy_harness import sdk
from pipy_harness.native.catalog import ContextWindowSource
from pipy_harness.native.durable import extension_provider

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "sdk.md"


class Port:
    """A model answering ``prefix: text`` or failing with ``error``."""

    name, model_id, supports_tool_calls = "own", "m", False

    def __init__(
        self, error: str = "", prefix: str = "own", retryable: bool = False
    ) -> None:
        self.error, self.prefix, self.retryable = error, prefix, retryable

    def complete(self, request: Any, **_sinks: Any) -> sdk.ProviderResult:
        now = datetime.now(UTC)
        return sdk.ProviderResult(
            sdk.HarnessStatus.FAILED if self.error else sdk.HarnessStatus.SUCCEEDED,
            self.name,
            self.model_id,
            now,
            now,
            final_text=None
            if self.error
            else f"{self.prefix}: {request.messages[-1].content.value}",
            error_type="Own" if self.error else None,
            error_message=self.error or None,
            metadata={"retryable": True} if self.retryable else None,
        )


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PIPY_AUTH_DIR", str(tmp_path / "auth"))
    for name in ("PIPY_CONFIG_HOME", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def test_the_guides_example_runs_on_sdk_imports_alone(home: Path) -> None:
    text = GUIDE.read_text(encoding="utf-8")
    found = re.search(
        r"<!-- tests/durable/test_sdk_providers\.py.*?-->\n```python\n(.*?)```",
        text,
        re.S,
    )
    assert found is not None
    source = found.group(1)
    modules = {
        node.module if isinstance(node, ast.ImportFrom) else name.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in node.names
    }
    assert "pipy_harness.sdk" in modules
    assert modules - {"pipy_harness.sdk"} <= sys.stdlib_module_names
    example: dict[str, Any] = {"__name__": "sdk_guide_example"}
    exec(compile(source, str(GUIDE), "exec"), example)
    assert asyncio.run(example["main"](home)) == [
        "Berlin",
        "",
        "sunny in Berlin",
        "It is sunny in Berlin.",
        "Hamburg",
        "",
        "sunny in Hamburg",
        "It is sunny in Hamburg.",
    ]


def _ask(path: Path, profile: sdk.DurableProviderProfile, text: str) -> str:
    start = (
        sdk.open_durable_sync_session
        if path.exists()
        else sdk.create_durable_sync_session
    )
    with start(path, workspace=path.parent, profile=profile, tools={}) as session:
        session.submit(text)
        session.resume()
        last: Any = session.completed().messages[-1].decode()
        return str(last.content.value)


def test_a_custom_profile_builds_a_port_per_attempt_and_retries(home: Path) -> None:
    ports = [Port(error="broken", retryable=True), Port(), Port()]
    built: list[Port] = []

    def factory() -> Port:
        built.append(ports[len(built)])
        return built[-1]

    profile = sdk.custom_provider_profile(
        "own", "m", factory, retry=sdk.GenerationRetry(True, 1, 0)
    )
    path = home / "own.sqlite"
    assert _ask(path, profile, "one") == "own: one"
    # Another profile of the same names reopens the store.
    again = sdk.custom_provider_profile("own", "m", factory)
    assert _ask(path, again, "two") == "own: two"
    assert built == ports


def test_a_failure_not_marked_transient_is_not_sent_again(home: Path) -> None:
    built: list[Port] = []

    def factory() -> Port:
        built.append(Port(error="broken"))
        return built[-1]

    profile = sdk.custom_provider_profile(
        "own", "m", factory, retry=sdk.GenerationRetry(True, 5, 0)
    )
    assert _ask(home / "own.sqlite", profile, "one") == ""
    assert len(built) == 1


def test_two_custom_profiles_of_one_name_keep_their_own_factory(home: Path) -> None:
    one = sdk.custom_provider_profile("own", "m", lambda: Port(prefix="one"))
    two = sdk.custom_provider_profile("own", "m", lambda: Port(prefix="two"))
    assert _ask(home / "1.sqlite", one, "hi") == "one: hi"
    assert _ask(home / "2.sqlite", two, "hi") == "two: hi"


def test_a_custom_profile_states_its_window_and_reads_no_credential(home: Path) -> None:
    driver = sdk.custom_provider_profile("own", "m", Port, context_window=9)._driver
    assert driver.spec.context_window == driver.spec.declared_context_window == 9
    assert (driver.env, driver.config, driver.runtime_api_key) == ({}, None, None)
    assert not (home / "auth").exists()


@pytest.mark.parametrize(
    ("arguments", "options"),
    [
        (("", "m", Port), {}),
        (("own", "", Port), {}),
        (("own", "m", Port()), {}),
        (("own", "m", Port), {"context_window": 0}),
        (("own", "m", Port), {"context_window": True}),
        (("own", "m", Port), {"retry": 3}),
    ],
)
def test_a_wrong_custom_profile_refuses_and_leaves_nothing_registered(
    home: Path, arguments: Any, options: Any
) -> None:
    before = dict(extension_provider._bound)
    with pytest.raises(ValueError):
        sdk.custom_provider_profile(*arguments, **options)
    assert extension_provider._bound == before


def test_the_ordinary_factory_refuses_a_custom_profile(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PIPY_DURABLE_DEFAULT", "1")
    profile = sdk.custom_provider_profile("own", "m", Port)
    with pytest.raises(sdk.DurableOrdinaryUnsupported, match="extension_providers"):
        sdk.create_product_session(workspace=home, provider=profile)


def test_a_catalog_profile_takes_the_row_the_login_and_the_given_env(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "not-passed-on")
    env = {"HOME": str(home)}
    driver = sdk.catalog_provider_profile(
        "openai-codex", "gpt-6.1-sol", env=env, thinking="low"
    )._driver
    assert driver.spec.context_window_source is ContextWindowSource.BUILTIN
    assert (driver.spec.model_id, driver.thinking) == ("gpt-6.1-sol", "low")
    assert driver.auth_path == home / "auth" / "auth.json"
    assert driver.env == env
    assert driver.pricing is not None and driver.pricing.input_per_million > 0


def test_like_serves_only_a_model_the_catalog_does_not_list(home: Path) -> None:
    def spec(model: str, like: str | None) -> Any:
        return sdk.catalog_provider_profile(
            "openai-codex", model, env={"HOME": str(home)}, like=like
        )._driver.spec

    known = spec("gpt-6.1-sol", None)
    newer = spec("gpt-99-new", "gpt-6.1-sol")
    assert (newer.model_id, newer.display_name) == ("gpt-99-new", "gpt-99-new")
    assert (newer.api, newer.base_url) == (known.api, known.base_url)
    assert newer.context_window_source is ContextWindowSource.FALLBACK
    assert spec("gpt-6.1-sol", "gpt-99-new") == known
    for model, like in (("gpt-99-new", None), ("gpt-99-new", "gpt-98")):
        with pytest.raises(ValueError, match="no model gpt-99-new"):
            spec(model, like)


def test_a_catalog_profile_refuses_an_unknown_thinking_level(home: Path) -> None:
    with pytest.raises(ValueError, match="hgih"):
        sdk.catalog_provider_profile(
            "openai-codex", "gpt-6.1-sol", env={}, thinking="hgih"
        )


def test_a_catalog_profile_reads_models_json_through_env(home: Path) -> None:
    config = home / ".pipy"
    config.mkdir()
    path = config / "models.json"
    path.write_text(
        json.dumps(
            {
                "providers": {
                    "local": {
                        "baseUrl": "http://127.0.0.1:9/v1",
                        "api": "openai-completions",
                        "apiKey": "local-key",
                        "models": [{"id": "small"}],
                    }
                }
            }
        )
    )
    env = {"HOME": str(home), "PIPY_CONFIG_HOME": str(config)}
    driver = sdk.catalog_provider_profile("local", "small", env=env)._driver
    assert driver.spec.base_url == "http://127.0.0.1:9/v1"
    assert driver.config is not None and driver.config.api_key == "local-key"
    path.write_text("{")
    with pytest.raises(ValueError, match="models.json"):
        sdk.catalog_provider_profile("local", "small", env=env)
