"""Fresh-interpreter coverage for entry points used by durable children."""

import subprocess
import sys
from pathlib import Path


def test_storage_import_and_public_reexports_in_a_fresh_interpreter():
    subprocess.run([sys.executable, "-I", __file__], check=True, timeout=30)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from pipy_harness.native.durable.storage import Storage

    assert Storage.__module__ == "pipy_harness.native.durable.storage"
    if sys.version_info >= (3, 15):
        assert "pipy_harness.native.providers.openrouter" not in sys.modules
        assert "pipy_harness.runner" not in sys.modules

    from pipy_harness import durable_product_api
    from pipy_harness.cli import main
    from pipy_harness.sdk import create_durable_product_session

    assert create_durable_product_session is (
        durable_product_api.create_durable_product_session
    )
    if sys.version_info >= (3, 15):
        assert "pipy_harness.native.mcp.options" not in sys.modules
    assert main(["durable", "--help"]) == 0
    if sys.version_info >= (3, 15):
        assert "pipy_harness.native.coding.session" not in sys.modules

    from pipy_harness import HarnessRunner, product_api
    from pipy_harness.adapters import CodingSessionAdapter
    from pipy_harness.adapters import native as adapter_module
    from pipy_harness.native import OpenRouterChatCompletionsProvider
    from pipy_harness.native.providers import openrouter
    from pipy_harness.runner import HarnessRunner as Runner
    from pipy_harness.sdk import ProductSession

    assert HarnessRunner is Runner
    assert ProductSession is product_api.ProductSession
    assert CodingSessionAdapter is adapter_module.CodingSessionAdapter
    assert (
        OpenRouterChatCompletionsProvider
        is openrouter.OpenRouterChatCompletionsProvider
    )
