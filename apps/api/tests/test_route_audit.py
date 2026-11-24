"""Guard audit includes new modules, router aliases and constant-based paths."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "audit", Path(__file__).resolve().parents[3] / "scripts/qa_full_audit.py"
)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def test_new_router_file_and_alias_cannot_escape_audit(tmp_path):
    (tmp_path / "new_module.py").write_text(
        'from fastapi import APIRouter as Router\napi = Router()\nBASE="/api/v1/lodges/{lodge_id}"\n@api.post(BASE+"/new-operation")\ndef create(): pass\n'
    )
    routes, errors = audit.discover_routes(tmp_path)
    assert not errors and len(routes) == 1
    issues = audit.guard_issues(routes)
    assert any("missing lodge authorization" in issue for issue in issues)
    assert any("missing CSRF" in issue for issue in issues)


def test_unresolved_route_is_reported_instead_of_omitted(tmp_path):
    (tmp_path / "unknown.py").write_text(
        "from fastapi import APIRouter\nrouter=APIRouter()\n@router.get(dynamic_path())\ndef data(): pass\n"
    )
    routes, errors = audit.discover_routes(tmp_path)
    assert not routes and errors and "cannot audit" in errors[0]
