import ast
import re
import sys
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def imported_modules(path: Path) -> set[str]:
    modules = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module)
    return {module.partition(".")[0] for module in modules}


def test_each_package_that_the_code_imports_is_declared():
    modules = set().union(
        *map(imported_modules, (ROOT / "src" / "lightnovel_get").rglob("*.py"))
    )
    outside = modules - set(sys.stdlib_module_names) - {"lightnovel_get"}
    projects = packages_distributions()
    used = {
        normal(project)
        for module in outside
        for project in projects.get(module, [module])
    }
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = {
        normal(re.match(r"[A-Za-z0-9._-]+", line)[0])
        for line in pyproject["project"]["dependencies"]
    }

    assert used - declared == set(), f"not declared: {sorted(used - declared)}"
