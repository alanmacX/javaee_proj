import ast
from importlib.util import resolve_name
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "folio"
FORBIDDEN_DEPENDENCIES = {
    "documents": {"routers", "services", "storage", "store", "tools"},
    "storage": {"routers", "services", "tools"},
    "tools": {"routers", "services"},
    "services": {"routers"},
    "routers": {"storage", "tools"},
}
WORKSPACE_SCOPED_STORAGE_FILES = (
    "conversations.py",
    "library.py",
    "results.py",
    "tasks.py",
)
GLOBAL_STORAGE_METHODS = frozenset({"has_active_tasks", "interrupt_pending_jobs"})


def _imported_modules(node: ast.AST, package: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        module = resolve_name("." * node.level + (node.module or ""), package)
        if module == "folio":
            return [f"{module}.{alias.name}" for alias in node.names]
        return [module]
    return []


def test_layers_respect_dependency_direction():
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


def test_store_facade_contains_no_sql_implementation():
    tree = ast.parse((SOURCE / "store.py").read_text(encoding="utf-8"), filename="store.py")
    methods = [
        node.name
        for cls in tree.body
        if isinstance(cls, ast.ClassDef) and cls.name == "Store"
        for node in cls.body
        if isinstance(node, ast.FunctionDef)
    ]
    assert not methods, f"store.py must stay a pure facade, found methods: {methods}"


def test_workspace_scoped_storage_methods_require_workspace_parameter():
    violations = []
    for filename in WORKSPACE_SCOPED_STORAGE_FILES:
        path = SOURCE / "storage" / filename
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for node in cls.body:
                if not isinstance(node, ast.FunctionDef):
                    continue
                if node.name.startswith("_") or node.name in GLOBAL_STORAGE_METHODS:
                    continue
                args = [arg.arg for arg in node.args.args]
                if len(args) < 2 or args[1] != "workspace":
                    signature = f"{cls.name}.{node.name}({', '.join(args)})"
                    violations.append(f"storage/{filename}:{node.lineno} {signature}")
    assert not violations, "\n".join(violations)
