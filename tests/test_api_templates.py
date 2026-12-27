"""The API must accept every template the pipeline implements."""
from fastapi.testclient import TestClient

from api import main


class _Reached(Exception):
    pass


class _StubPipeline:
    def __init__(self):
        self.templates = []

    def run(self, template, **kwargs):
        self.templates.append(template)
        raise _Reached


def test_valid_templates_include_collaboration_network():
    assert "collaboration_network" in main.VALID_TEMPLATES


def test_collaboration_network_is_not_rejected(monkeypatch):
    stub = _StubPipeline()
    monkeypatch.setattr(main, "_pipeline", stub)
    client = TestClient(main.app, raise_server_exceptions=False)  # lifespan not run
    client.post(
        "/query",
        json={"template": "collaboration_network", "question": "q", "topic": "datalog"},
    )
    assert stub.templates == ["collaboration_network"]


def test_unknown_template_is_rejected(monkeypatch):
    stub = _StubPipeline()
    monkeypatch.setattr(main, "_pipeline", stub)
    client = TestClient(main.app, raise_server_exceptions=False)
    resp = client.post("/query", json={"template": "nope", "question": "q"})
    assert resp.status_code == 400
    assert stub.templates == []
