import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("attach_evidence", Path(__file__).resolve().parents[1] / "scripts" / "attach_evidence.py")
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

DOCS = [
    {"doc_id": "1", "type": "publication", "year": "2020", "title": "Graphs", "people": ["Kesselbrook Alma", "Jarnfeld Carla"]},
    {"doc_id": "2", "type": "project", "year": "2021", "title": "More graphs", "people": ["Kesselbrook Alma"]},
]


def test_attaches_documents_without_changing_names_or_order():
    out = _mod.attach_evidence(["Alma Kesselbrook", "Carla Järnfeld"], DOCS)
    assert [a["name"] for a in out] == ["Alma Kesselbrook", "Carla Järnfeld"]
    assert [d["doc_id"] for d in out[0]["documents"]] == ["1", "2"]
    assert out[1]["document_count"] == 1


def test_marks_names_without_documents():
    out = _mod.attach_evidence(["Nora Nowhere", ""], DOCS)
    assert [a["supported"] for a in out] == [False, False]
