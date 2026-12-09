from dataclasses import FrozenInstanceError, asdict
from types import SimpleNamespace

import pytest

from llm.public_config import model_config
from llm_client import LLMClient


def test_snapshot_is_stable_across_runtime_changes():
    client = LLMClient({"api_format": "cli", "model": "fallback", "cli_model": "first"})
    before = client.config_snapshot
    client.cli_model = "second"
    assert before.cli_model == "first" and client.config_snapshot.cli_model == "second"
    with pytest.raises(FrozenInstanceError):
        before.model = "changed"


def test_partial_client_snapshot_reads_only_public_fields():
    class Probe(SimpleNamespace):
        @property
        def api_key(self):
            raise AssertionError("a public snapshot must not access credentials")

    view = model_config(Probe(model="demo"))
    assert view.model == "demo" and view.cli_cmd is None
    assert "api_key" not in asdict(view)
