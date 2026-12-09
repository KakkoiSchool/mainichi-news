import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_hosted_digest.py"


def loaded_script():
    spec = importlib.util.spec_from_file_location("run_hosted_digest", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_worker_records_become_personalized_unsubscribe_links(monkeypatch):
    module = loaded_script()
    records = {
        "subscribers": [
            {"email": "first@example.test", "token": "a" * 64},
            {"email": "second@example.test", "token": "b" * 64},
        ]
    }
    monkeypatch.setattr(
        module, "portal_request", lambda *args, **kwargs: json.dumps(records).encode()
    )
    links, legacy = module.get_subscribers("https://news.example.test", "secret")
    assert legacy is None
    assert links == {
        "first@example.test": "https://news.example.test/unsubscribe?token=" + "a" * 64,
        "second@example.test": "https://news.example.test/unsubscribe?token=" + "b" * 64,
    }


def test_empty_worker_subscriber_object_is_not_treated_as_legacy(monkeypatch):
    module = loaded_script()
    monkeypatch.setattr(
        module, "portal_request", lambda *args, **kwargs: b'{"subscribers": []}'
    )
    links, legacy = module.get_subscribers("https://news.example.test", "secret")
    assert links == {}
    assert legacy is None


def test_legacy_string_records_keep_admin_delivery(monkeypatch):
    module = loaded_script()
    records = ["first@example.test", "second@example.test"]
    monkeypatch.setattr(
        module, "portal_request", lambda *args, **kwargs: json.dumps(records).encode()
    )
    links, legacy = module.get_subscribers("https://news.example.test", "secret")
    assert links is None
    assert legacy == records


def test_legacy_empty_string_list_keeps_admin_delivery(monkeypatch):
    module = loaded_script()
    monkeypatch.setattr(module, "portal_request", lambda *args, **kwargs: b"[]")
    links, legacy = module.get_subscribers("https://news.example.test", "secret")
    assert links is None
    assert legacy == []


def test_invalid_worker_object_is_rejected(monkeypatch):
    module = loaded_script()
    monkeypatch.setattr(
        module, "portal_request", lambda *args, **kwargs: b'{"subscribers": "nope"}'
    )
    with pytest.raises(TypeError):
        module.get_subscribers("https://news.example.test", "secret")


def test_mixed_records_are_rejected(monkeypatch):
    module = loaded_script()
    records = ["first@example.test", {"email": "second@example.test", "token": "b" * 64}]
    monkeypatch.setattr(
        module, "portal_request", lambda *args, **kwargs: json.dumps(records).encode()
    )
    with pytest.raises(ValueError):
        module.get_subscribers("https://news.example.test", "secret")
