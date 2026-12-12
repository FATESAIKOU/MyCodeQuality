"""#139 C-30: mcqreport's import boundary, checked by AST over every module in src/mcqreport/.

Unlike the single-file scans elsewhere, this walks the whole package. mcqreport must not import mcqweekly,
qmetrics or taskquality, nor any third-party package. The modules added in #139 (PR-2a) also take a stdlib
whitelist and may not read the clock or the environment. `os` in those modules is limited to `os.path` and `os.sep`,
and the module itself may not be aliased, `from`-imported, or reached through getattr/eval/exec/__import__ (M2).
"""

import ast
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src" / "mcqreport"
FORBIDDEN_ROOTS = {"mcqweekly", "qmetrics", "taskquality"}
NEW_MODULES = ("wfparse", "drift_policy", "drift_rules", "drift", "drift_gate", "private_path")
NEW_STDLIB_WHITELIST = {
    "__future__", "argparse", "collections", "dataclasses", "hashlib", "json", "os", "pathlib", "re", "stat",
    "typing",
}
FORBIDDEN_CALLS = {
    ("datetime", "now"), ("datetime", "utcnow"), ("datetime", "today"), ("date", "today"),
    ("time", "time"), ("time", "monotonic"), ("time", "sleep"),
    ("os", "environ"), ("os", "getenv"),
}
OS_ALLOWED_ATTRIBUTES = frozenset({"path", "sep"})
DYNAMIC_NAMES = frozenset({"getattr", "eval", "exec", "__import__", "globals", "vars"})


def _imports(tree: ast.AST) -> list[str]:
    """Top-level module names of every import in the tree. Relative imports stay inside the package."""
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.append(node.module.split(".")[0])
    return names


def _base_name(node: ast.AST):
    """The name just left of the last attribute: `datetime` in datetime.now and in datetime.datetime.now."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _forbidden_attributes(tree: ast.AST) -> list[tuple[str, str]]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            pair = (_base_name(node.value), node.attr)
            if pair in FORBIDDEN_CALLS:
                found.append(pair)
    return found


def _os_aliases_and_from_imports(tree: ast.AST) -> list[str]:
    """`import os as x` and `from os import y` (other than os.path) hide what is used; both are refused."""
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            problems.extend("aliases os" for alias in node.names if alias.name == "os" and alias.asname)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "os":
            problems.extend(f"from os import {alias.name}" for alias in node.names if alias.name != "path")
        elif isinstance(node, ast.ImportFrom) and any(alias.name == "os" for alias in node.names):
            # #154 ⑤: `from os.path import os as z` (or from pathlib, or any module) binds os under an alias.
            problems.append(f"from {node.module} import os")
    return problems


def _os_attributes(tree: ast.AST) -> list[str]:
    """Attributes of the name `os` other than the allowed ones (os.path and os.sep)."""
    return [
        f"uses os.{node.attr}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os"
        and node.attr not in OS_ALLOWED_ATTRIBUTES
    ]


def _os_reach(tree: ast.AST) -> list[str]:
    """Other ways to reach os: a bare `os` name (aliased, passed on) and any attribute named `os` (`os.path.os`,
    or `x = path.os` after `from os import path`). Only `os.path` and `os.sep` may use the name directly."""
    allowed = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os"
        and node.attr in OS_ALLOWED_ATTRIBUTES
    }
    problems = [
        "uses bare os" for node in ast.walk(tree)
        if isinstance(node, ast.Name) and node.id == "os" and id(node) not in allowed
    ]
    problems.extend(
        "reaches os through .os" for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == "os"
    )
    return problems


def _dynamic_calls(tree: ast.AST) -> list[str]:
    return [
        f"calls {node.func.id}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in DYNAMIC_NAMES
    ]


def _violations(source: str, *, new_module: bool) -> list[str]:
    tree = ast.parse(source)
    problems = []
    for name in _imports(tree):
        if name in FORBIDDEN_ROOTS:
            problems.append(f"imports {name}")
        elif name == "mcqreport" or name in sys.stdlib_module_names:
            if new_module and name not in NEW_STDLIB_WHITELIST and name != "mcqreport":
                problems.append(f"imports {name} (not on the new-module whitelist)")
        else:
            problems.append(f"imports non-stdlib {name}")
    if new_module:
        problems.extend(f"uses {a}.{b}" for a, b in _forbidden_attributes(tree))
        problems.extend(_os_aliases_and_from_imports(tree))
        problems.extend(_os_attributes(tree))
        problems.extend(_os_reach(tree))
        problems.extend(_dynamic_calls(tree))
    return problems


def _module_paths():
    return sorted(SRC.glob("*.py"))


@pytest.mark.parametrize("path", _module_paths(), ids=lambda p: p.name)
def test_c30_package_module_respects_the_import_boundary(path):
    new = path.stem in NEW_MODULES
    assert _violations(path.read_text(encoding="utf-8"), new_module=new) == []


def test_c30_new_modules_exist():
    for stem in NEW_MODULES:
        assert (SRC / f"{stem}.py").is_file(), stem


def test_c30_scanner_catches_each_kind_of_violation():
    assert _violations("import mcqweekly.safety\n", new_module=False) == ["imports mcqweekly"]
    assert _violations("from qmetrics.core import x\n", new_module=False) == ["imports qmetrics"]
    assert _violations("import taskquality\n", new_module=True) == ["imports taskquality"]
    assert _violations("import requests\n", new_module=False) == ["imports non-stdlib requests"]
    assert _violations("import csv\n", new_module=True) == ["imports csv (not on the new-module whitelist)"]
    # The clock and environment calls are flagged in addition to the import itself, which is not whitelisted.
    assert "uses datetime.now" in _violations("import datetime\nx = datetime.now()\n", new_module=True)
    assert "uses time.time" in _violations("import time\nt = time.time()\n", new_module=True)
    assert "uses os.environ" in _violations("import os\nv = os.environ\n", new_module=True)
    assert "uses datetime.now" in _violations("import datetime\nx = datetime.datetime.now()\n", new_module=True)
    # M2: the environment is reachable without the literal `os.environ` spelling; each of these is refused.
    assert "from os import environ" in _violations("from os import environ\n", new_module=True)
    assert "aliases os" in _violations("import os as o\nv = o.environ\n", new_module=True)
    assert 'calls getattr' in _violations('import os\nv = getattr(os, "environ")\n', new_module=True)
    assert "uses os.environ" in _violations("import os\nv = os.environ\n", new_module=True)
    assert "uses os.getcwd" in _violations("import os\nv = os.getcwd()\n", new_module=True)
    assert _violations("import os\nimport os.path\np = os.path.join('a', 'b')\ns = os.sep\n", new_module=True) == []
    assert _violations("from os import path\n", new_module=True) == []
    assert "calls __import__" in _violations('m = __import__("os")\n', new_module=True)


def test_c30_relative_imports_are_not_flagged():
    assert _violations("from . import drift\nfrom .drift_rules import X\n", new_module=True) == []


def test_c30_public_check_covers_the_whole_package():
    checked = {p.name for p in _module_paths()}
    assert {"wfparse.py", "drift_policy.py", "drift_rules.py", "drift.py", "drift_gate.py", "private_path.py",
            "cli.py"} <= checked


def test_c30_scanner_refuses_os_bound_by_a_from_import_of_another_module():
    """#154 ⑤: `from <module> import os as z` binds os under an alias and is refused whatever the module is."""
    from_os_path_alias = "from os.path import os as z\nv = z.environ\n"
    from_pathlib_alias = "from pathlib import os as z\nv = z.environ\n"
    from_os_path_call = "from os.path import os as z; z.system('x')\n"
    for source in (from_os_path_alias, from_pathlib_alias, from_os_path_call):
        assert _violations(source, new_module=True), source


def test_c30_scanner_refuses_the_aliased_and_chained_environ_routes():
    """#154 ⑤: the environment reached through a name bound to os, or through a chain that starts at os.path or
    `from os import path`. Each sample reads os.environ and must be flagged."""
    alias = "import os\no = os\nv = o.environ\n"
    chained_os_path = "import os\nv = os.path.os.environ\n"
    from_os_path = "from os import path\nv = path.os.environ\n"
    alias_of_path_os = "from os import path\nx = path.os\nv = x.environ\n"
    for source in (alias, chained_os_path, from_os_path, alias_of_path_os):
        assert _violations(source, new_module=True), source
    assert "uses os.environ" in _violations(chained_os_path, new_module=True)
    assert "uses os.environ" in _violations(from_os_path, new_module=True)
