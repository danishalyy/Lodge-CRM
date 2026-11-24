#!/usr/bin/env python3
"""Discover all router sources. Static guard checks supplement real RLS/role tests."""
from pathlib import Path
import ast
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
PUBLIC_AUTH = {
    "/api/v1/auth/invitations/preview",
    "/api/v1/auth/login",
    "/api/v1/guest/auth/login",
    "/api/v1/auth/activate",
    "/api/v1/auth/password-reset/request",
    "/api/v1/auth/password-reset/confirm",
}


def string_value(node, constants):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in constants:
        return constants[node.id]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return string_value(node.left, constants) + string_value(node.right, constants)
    raise ValueError("route path must be a resolvable string")


def discover_routes(directory):
    routes = []
    issues = []
    for filename in sorted(Path(directory).rglob("*.py")):
        source = filename.read_text()
        tree = ast.parse(source)
        constants = {}
        constructors = {"FastAPI", "APIRouter"}
        routers = {"app", "router"}
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module == "fastapi":
                constructors.update(
                    alias.asname or alias.name
                    for alias in node.names
                    if alias.name in {"FastAPI", "APIRouter"}
                )
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
                if (
                    isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Name)
                    and node.value.func.id in constructors
                ):
                    routers.update(
                        target.id for target in targets if isinstance(target, ast.Name)
                    )
                try:
                    value = string_value(node.value, constants)
                except ValueError:
                    continue
                for target in targets:
                    if isinstance(target, ast.Name):
                        constants[target.id] = value
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            text = ast.get_source_segment(source, node) or ""
            for dec in node.decorator_list:
                if not (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and isinstance(dec.func.value, ast.Name)
                    and dec.func.value.id in routers
                    and dec.func.attr in METHODS | {"api_route"}
                ):
                    continue
                try:
                    path = string_value(dec.args[0], constants)
                    methods = [dec.func.attr.upper()]
                    if dec.func.attr == "api_route":
                        value = next(
                            x.value for x in dec.keywords if x.arg == "methods"
                        )
                        methods = ast.literal_eval(value)
                        if not isinstance(methods, list) or not all(
                            isinstance(m, str) and m.lower() in METHODS for m in methods
                        ):
                            raise ValueError()
                except (ValueError, IndexError, StopIteration):
                    issues.append(
                        f"{filename.name}:{node.lineno}: cannot audit route path or methods"
                    )
                    continue
                for method in methods:
                    routes.append(
                        (
                            method.upper(),
                            path,
                            node.name,
                            ast.get_source_segment(source, dec) or "",
                            text,
                        )
                    )
    return routes, issues


def guard_issues(routes):
    issues = []
    for method, path, name, dec, src in routes:
        if path.startswith("/api/v1/lodges/{lodge_id}"):
            if (
                "Depends(require_permission" not in src
                and "Depends(require_lodge_access" not in src
            ):
                issues.append(f"{method} {path}: missing lodge authorization")
            if (
                method in {"POST", "PATCH", "PUT", "DELETE"}
                and "write=True" not in src
                and "ensure_subscription_write_allowed" not in src
            ):
                issues.append(f"{method} {path}: missing subscription write guard")
        if (
            path.startswith("/api/v1/guest/")
            and path != "/api/v1/guest/auth/login"
            and not any(
                guard in re.sub(r"\s+", "", src)
                for guard in ["Depends(identity)", "Depends(context)"]
            )
        ):
            issues.append(f"{method} {path}: missing guest ownership guard")
        if (
            path.startswith("/api/v1/platform/")
            and "Depends(require_super_admin)" not in src
        ):
            issues.append(f"{method} {path}: missing super-admin guard")
        if (
            method in {"POST", "PATCH", "PUT", "DELETE"}
            and path not in PUBLIC_AUTH
            and "require_csrf" not in dec
        ):
            issues.append(f"{method} {path}: missing CSRF")
    return issues


def main():
    routes, issues = discover_routes(ROOT / "apps/api/app")
    issues += guard_issues(routes)
    print(f"API routes audited: {len(routes)}")
    print(f"Guard issues: {len(issues)}")
    for issue in issues:
        print(" -", issue)
    web = ROOT / "apps/web"
    keys = re.findall(r"\['([^']+)','", (web / "lib/modules.ts").read_text())
    missing = [
        key for key in keys if not (web / "app" / "(app)" / key / "page.tsx").exists()
    ]
    print(f"Visible modules audited: {len(keys)}; missing pages: {len(missing)}")
    for key in missing:
        print(" - missing page", key)
    if issues or missing:
        return 1
    print("FULL STATIC QA AUDIT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
