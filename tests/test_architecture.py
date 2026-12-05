import ast
from importlib.util import resolve_name
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "folio"
FORBIDDEN_DEPENDENCIES = {
    "documents": {"routers", "services", "storage", "store", "tools"},
    "storage": {"routers", "services", "tools"},
    "tools": {"routers", "services"},
}


def _imported_modules(node: ast.AST, package: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        module = resolve_name("." * node.level + (node.module or ""), package)
        if module == "folio":
            return [f"{module}.{alias.name}" for alias in node.names]
        return [module]
    return []


def test_lower_layers_do_not_import_forbidden_layers():
    violations = []
    for layer, forbidden in FORBIDDEN_DEPENDENCIES.items():
        for path in sorted((SOURCE / layer).rglob("*.py")):
            relative_path = path.relative_to(SOURCE)
            package = ".".join(("folio", *relative_path.parent.parts))
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                for module in _imported_modules(node, package):
                    if module.startswith("folio.") and module.split(".")[1] in forbidden:
                        violations.append(f"{relative_path}:{node.lineno} imports {module}")

    assert not violations, "\n".join(violations)
