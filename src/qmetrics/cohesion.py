"""Deterministic AST-based cohesion metrics (LCOM4) for classes and modules."""

from __future__ import annotations

import ast
import builtins
import math
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable, Sequence

_BUILTIN_NAMES = frozenset(dir(builtins))
_CONTROL_FLOW_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.Match,
)
if hasattr(ast, "TryStar"):
    _CONTROL_FLOW_NODES = _CONTROL_FLOW_NODES + (ast.TryStar,)

_SCOPE_BOUNDARY_NODES = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.Lambda,
)

_EXCLUDED_DUNDER_NAMES = frozenset({"__init__", "__new__", "__init_subclass__"})


@dataclass(frozen=True)
class UnitCohesion:
    """Cohesion result for a single unit (class instance, class static, or module)."""

    name: str
    kind: str  # "class" | "static" | "module"
    lineno: int
    node_count: int
    lcom4: int | None
    cohesion: float | None


@dataclass(frozen=True)
class ModuleCohesion:
    """Aggregated cohesion result for a Python module."""

    units: tuple[UnitCohesion, ...]
    module_cohesion: float | None
    lcom4_max: int | None
    weight: int


def round_half_up(value: float, places: int = 2) -> float:
    """Round a float using Decimal ROUND_HALF_UP to the specified decimal places."""
    quantum = Decimal(10) ** -places
    return float(Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP))


def _unit_cohesion_score(lcom4: int, node_count: int) -> float:
    """Compute normalized cohesion C_unit = 1 - (LCOM4 - 1) / (|V| - 1)."""
    return 1.0 - (lcom4 - 1) / (node_count - 1)


def _connected_components(nodes: Sequence[object], edges: Iterable[tuple[int, int]]) -> int:
    """Count connected components in an undirected graph with nodes indexed 0..n-1."""
    n = len(nodes)
    if n == 0:
        return 0
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for u, v in edges:
        if u != v:
            union(u, v)

    return len({find(i) for i in range(n)})


def _decorator_names(func: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[bool, bool, bool]:
    """Return (is_staticmethod, is_classmethod, is_property) for a method."""
    is_static = False
    is_class = False
    is_prop = False
    for dec in func.decorator_list:
        if isinstance(dec, ast.Name):
            if dec.id == "staticmethod":
                is_static = True
            elif dec.id == "classmethod":
                is_class = True
            elif dec.id == "property":
                is_prop = True
        elif (
            isinstance(dec, ast.Attribute)
            and dec.attr in {"setter", "deleter", "getter"}
            and isinstance(dec.value, ast.Name)
            and dec.value.id == func.name
        ):
            is_prop = True
    return is_static, is_class, is_prop


def _is_dunder(name: str) -> bool:
    return len(name) >= 4 and name.startswith("__") and name.endswith("__")


def _first_param_name(func: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    if func.args.posonlyargs:
        return func.args.posonlyargs[0].arg
    if func.args.args:
        return func.args.args[0].arg
    return None


def _iter_within_scope(node: ast.AST, *, enter_class: bool = False) -> Iterable[ast.AST]:
    """Yield AST nodes within the current scope without crossing nested boundaries."""
    stack: list[ast.AST] = list(ast.iter_child_nodes(node))
    while stack:
        cur = stack.pop()
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(cur, ast.ClassDef) and not enter_class:
            continue
        yield cur
        stack.extend(ast.iter_child_nodes(cur))


def _iter_method_body(func: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterable[ast.AST]:
    """Yield AST nodes in a method body, not entering nested ClassDef."""
    stack: list[ast.AST] = list(func.body)
    while stack:
        cur = stack.pop()
        if isinstance(cur, ast.ClassDef):
            continue
        yield cur
        stack.extend(ast.iter_child_nodes(cur))


def _has_control_flow(func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for node in _iter_method_body(func):
        if isinstance(node, _CONTROL_FLOW_NODES):
            return True
    return False


def _collect_receiver_attrs_and_calls(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    recv_name: str | None,
) -> tuple[set[str], set[str]]:
    """Collect (accessed_attrs, called_methods) on recv_name within func."""
    if recv_name is None:
        return set(), set()

    call_func_nodes: set[int] = set()
    called_methods: set[str] = set()
    for node in _iter_method_body(func):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id == recv_name:
                call_func_nodes.add(id(node.func))
                called_methods.add(node.func.attr)

    attrs: set[str] = set()
    for node in _iter_method_body(func):
        if isinstance(node, ast.Attribute) and id(node) not in call_func_nodes:
            if isinstance(node.value, ast.Name) and node.value.id == recv_name:
                attrs.add(node.attr)

    return attrs, called_methods


_DISALLOWED_ACCESSOR_NODES = (ast.Await, ast.Yield, ast.YieldFrom, ast.Lambda)


def _is_recv_attr(node: ast.AST, recv_name: str) -> bool:
    return isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == recv_name


def _has_disallowed_accessor_node(func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    # `super` and `__class__` name the receiver's class implicitly (#118): matched by Name, so aliases such as
    # `(s := super)()` are caught too. An async comprehension suspends like `await`, but has no ast.Await node.
    return any(
        isinstance(node, _DISALLOWED_ACCESSOR_NODES)
        or (isinstance(node, ast.Name) and node.id in ("super", "__class__"))
        or (isinstance(node, ast.comprehension) and node.is_async)
        for node in _iter_method_body(func)
    )


def _has_class_method_call(func: ast.FunctionDef | ast.AsyncFunctionDef, class_name: str) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == class_name
        for node in _iter_method_body(func)
    )


def _subtree_contains_name(node: ast.AST, name: str) -> bool:
    return any(isinstance(n, ast.Name) and n.id == name for n in ast.walk(node))


def _is_single_attr_accessor(func: ast.FunctionDef | ast.AsyncFunctionDef, class_name: str) -> bool:
    """Check §2.2.A & §9 single-attribute accessor definition."""
    _, _, is_prop = _decorator_names(func)
    if not (is_prop or func.name.startswith("get_") or func.name.startswith("set_")):
        return False
    if _has_control_flow(func) or _has_disallowed_accessor_node(func):
        return False
    recv_name = _first_param_name(func)
    if recv_name is None:
        return False
    attrs, called_methods = _collect_receiver_attrs_and_calls(func, recv_name)
    if called_methods or len(attrs) != 1 or _has_class_method_call(func, class_name):
        return False

    stmts = list(func.body)
    if (
        stmts
        and isinstance(stmts[0], ast.Expr)
        and isinstance(stmts[0].value, ast.Constant)
        and isinstance(stmts[0].value.value, str)
    ):
        stmts = stmts[1:]
    if not stmts:
        return False

    for stmt in stmts:
        if isinstance(stmt, ast.Return):
            if stmt.value is not None and not _is_recv_attr(stmt.value, recv_name):
                return False
        elif isinstance(stmt, ast.Assign):
            if len(stmt.targets) != 1 or not _is_recv_attr(stmt.targets[0], recv_name):
                return False
            if _subtree_contains_name(stmt.value, recv_name):
                return False
        elif isinstance(stmt, ast.AnnAssign):
            if not _is_recv_attr(stmt.target, recv_name):
                return False
            if stmt.value is not None and _subtree_contains_name(stmt.value, recv_name):
                return False
        elif isinstance(stmt, ast.Delete):
            # Deleter: @prop.deleter with `del self.<attr>` is a single-attribute accessor.
            if len(stmt.targets) != 1 or not _is_recv_attr(stmt.targets[0], recv_name):
                return False
        else:
            return False
    return True


def _is_pure_factory(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    class_name: str,
    is_static: bool,
    is_class: bool,
) -> bool:
    """Check §2.2.A pure constructor factory definition."""
    if not (is_static or is_class):
        return False
    if not func.body or _has_control_flow(func):
        return False

    recv_name = _first_param_name(func) if is_class else None
    allowed_ctor_names = {class_name}
    if recv_name:
        allowed_ctor_names.add(recv_name)

    for node in _iter_method_body(func):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            return False
        if isinstance(node, ast.Name) and node.id == "self":
            return False
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id in allowed_ctor_names:
                return False

    last_stmt = func.body[-1]
    if not isinstance(last_stmt, ast.Return) or not isinstance(last_stmt.value, ast.Call):
        return False
    call_func = last_stmt.value.func
    return isinstance(call_func, ast.Name) and call_func.id in allowed_ctor_names


def _extract_target_names(target: ast.AST) -> set[str]:
    names: set[str] = set()
    if isinstance(target, ast.Name):
        names.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            names.update(_extract_target_names(elt))
    elif isinstance(target, ast.Starred):
        names.update(_extract_target_names(target.value))
    return names


def _collect_local_bindings(func: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[set[str], set[str]]:
    """Return (local_shadowed_names, global_names) for func."""
    local_names: set[str] = set()
    for arg in func.args.posonlyargs + func.args.args + func.args.kwonlyargs:
        local_names.add(arg.arg)
    if func.args.vararg:
        local_names.add(func.args.vararg.arg)
    if func.args.kwarg:
        local_names.add(func.args.kwarg.arg)

    global_names: set[str] = set()
    for stmt in func.body:
        for node in _iter_within_scope_inclusive(stmt):
            if isinstance(node, ast.Global):
                global_names.update(node.names)
            elif isinstance(node, ast.Assign):
                for tgt in node.targets:
                    local_names.update(_extract_target_names(tgt))
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                local_names.update(_extract_target_names(node.target))
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                local_names.update(_extract_target_names(node.target))
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if item.optional_vars is not None:
                        local_names.update(_extract_target_names(item.optional_vars))
            elif isinstance(node, ast.ExceptHandler):
                if node.name:
                    local_names.add(node.name)
            elif isinstance(node, ast.NamedExpr):
                local_names.update(_extract_target_names(node.target))
            elif isinstance(node, ast.comprehension):
                local_names.update(_extract_target_names(node.target))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    bound = alias.asname if alias.asname else alias.name.split(".")[0]
                    local_names.add(bound)

    local_names -= global_names
    return local_names, global_names


def _iter_within_scope_inclusive(node: ast.AST) -> Iterable[ast.AST]:
    """Yield node and its descendants without entering nested scope boundaries."""
    stack: list[ast.AST] = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, _SCOPE_BOUNDARY_NODES):
            continue
        yield cur
        stack.extend(ast.iter_child_nodes(cur))


def _collect_symbol_reads(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    mod_symbols: set[str],
) -> tuple[set[str], set[str]]:
    """Return (read_mod_symbols, called_names) for func under §2.3 scoping rules."""
    local_names, global_names = _collect_local_bindings(func)
    reads: set[str] = set()
    calls: set[str] = set()

    for stmt in func.body:
        for node in _iter_within_scope_inclusive(stmt):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id not in local_names:
                    calls.add(node.func.id)
            elif isinstance(node, ast.Name):
                if node.id in local_names:
                    continue
                if isinstance(node.ctx, ast.Load) or (
                    node.id in global_names and isinstance(node.ctx, (ast.Store, ast.Del))
                ):
                    if node.id in mod_symbols:
                        reads.add(node.id)

    return reads, calls


def _collect_module_symbols(tree: ast.Module) -> set[str]:
    """Collect module-own symbols S_mod (§2.3.2)."""
    symbols: set[str] = set()
    stack: list[ast.AST] = list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(node, ast.ClassDef):
            symbols.add(node.name)
            continue
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                symbols.update(_extract_target_names(tgt))
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name):
                symbols.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        else:
            stack.extend(ast.iter_child_nodes(node))
    return symbols - _BUILTIN_NAMES


def _compute_class_instance_lcom4(
    methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef],
) -> int:
    """Compute LCOM4 on V_cls (§2.2.A.3)."""
    name_to_idx = {m.name: i for i, m in enumerate(methods)}
    attr_sets: list[set[str]] = []
    edges: list[tuple[int, int]] = []

    for i, m in enumerate(methods):
        recv = _first_param_name(m)
        attrs, calls = _collect_receiver_attrs_and_calls(m, recv)
        attr_sets.append(attrs)
        for callee in calls:
            j = name_to_idx.get(callee)
            if j is not None and j != i:
                edges.append((i, j))

    for i in range(len(methods)):
        for j in range(i + 1, len(methods)):
            if attr_sets[i] & attr_sets[j]:
                edges.append((i, j))

    return _connected_components(methods, edges)


def analyze_class(
    cls_node: ast.ClassDef,
    mod_symbols: set[str] | None = None,
) -> tuple[UnitCohesion, UnitCohesion | None]:
    """Analyze a ClassDef and return (instance_unit, static_unit_or_none)."""
    v_cls: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    v_inst: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    v_factory: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    v_static: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    static_factories: list[bool] = []

    for item in cls_node.body:
        if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        is_static, is_class, _ = _decorator_names(item)
        if is_static:
            v_static.append(item)
            static_factories.append(_is_pure_factory(item, cls_node.name, True, False))
            continue
        if item.name in _EXCLUDED_DUNDER_NAMES or _is_dunder(item.name):
            continue
        v_cls.append(item)
        if is_class:
            if _is_pure_factory(item, cls_node.name, False, True):
                v_factory.append(item)
        else:
            v_inst.append(item)

    is_dto = (
        len(v_inst) >= 1
        and all(_is_single_attr_accessor(m, cls_node.name) for m in v_inst)
        and (len(v_inst) + len(v_factory) == len(v_cls))
    )

    if len(v_cls) < 2:
        inst_unit = UnitCohesion(
            name=cls_node.name,
            kind="class",
            lineno=cls_node.lineno,
            node_count=len(v_cls),
            lcom4=None,
            cohesion=None,
        )
    else:
        k = _compute_class_instance_lcom4(v_cls)
        if is_dto and k > 1:
            inst_unit = UnitCohesion(
                name=cls_node.name,
                kind="class",
                lineno=cls_node.lineno,
                node_count=len(v_cls),
                lcom4=None,
                cohesion=None,
            )
        else:
            inst_unit = UnitCohesion(
                name=cls_node.name,
                kind="class",
                lineno=cls_node.lineno,
                node_count=len(v_cls),
                lcom4=k,
                cohesion=_unit_cohesion_score(k, len(v_cls)),
            )

    static_unit: UnitCohesion | None = None
    if len(v_static) >= 2:
        if is_dto and all(static_factories):
            static_unit = UnitCohesion(
                name=f"{cls_node.name}.__static__",
                kind="static",
                lineno=cls_node.lineno,
                node_count=len(v_static),
                lcom4=None,
                cohesion=None,
            )
        else:
            s_mod = mod_symbols if mod_symbols is not None else set()
            static_names = {m.name: i for i, m in enumerate(v_static)}
            sym_sets: list[set[str]] = []
            class_top_attrs: set[str] = set()
            for stmt in cls_node.body:
                if isinstance(stmt, ast.Assign):
                    for target in stmt.targets:
                        class_top_attrs.update(_extract_target_names(target))
                elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    class_top_attrs.add(stmt.target.id)

            edges: list[tuple[int, int]] = []
            for i, m in enumerate(v_static):
                reads, _ = _collect_symbol_reads(m, s_mod)
                cls_syms: set[str] = set()
                for node in _iter_method_body(m):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                        if isinstance(node.func.value, ast.Name) and node.func.value.id == cls_node.name:
                            j = static_names.get(node.func.attr)
                            if j is not None and j != i:
                                edges.append((i, j))
                            continue
                    if isinstance(node, ast.Attribute):
                        if isinstance(node.value, ast.Name) and node.value.id == cls_node.name:
                            if node.attr not in static_names and node.attr in class_top_attrs:
                                cls_syms.add(f"{cls_node.name}.{node.attr}")
                sym_sets.append(reads | cls_syms)

            for i in range(len(v_static)):
                for j in range(i + 1, len(v_static)):
                    if sym_sets[i] & sym_sets[j]:
                        edges.append((i, j))

            k_static = _connected_components(v_static, edges)
            static_unit = UnitCohesion(
                name=f"{cls_node.name}.__static__",
                kind="static",
                lineno=cls_node.lineno,
                node_count=len(v_static),
                lcom4=k_static,
                cohesion=_unit_cohesion_score(k_static, len(v_static)),
            )

    return inst_unit, static_unit


def _collect_top_level_functions(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    """Collect module top-level functions (not inside ClassDef or FunctionDef)."""
    funcs: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    stack: list[ast.stmt] = list(reversed(tree.body))
    while stack:
        stmt = stack.pop()
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs.append(stmt)
        elif isinstance(stmt, ast.ClassDef):
            continue
        else:
            children_stmts: list[ast.stmt] = []
            for child in ast.iter_child_nodes(stmt):
                if isinstance(child, ast.stmt):
                    children_stmts.append(child)
                elif isinstance(child, ast.excepthandler):
                    children_stmts.extend(child.body)
                elif hasattr(ast, "match_case") and isinstance(child, ast.match_case):
                    children_stmts.extend(child.body)
            stack.extend(reversed(children_stmts))
    return funcs


def _collect_top_level_classes(tree: ast.Module) -> list[ast.ClassDef]:
    """Collect ClassDef nodes not inside FunctionDef/AsyncFunctionDef."""
    classes: list[ast.ClassDef] = []
    stack: list[ast.stmt] = list(reversed(tree.body))
    while stack:
        stmt = stack.pop()
        if isinstance(stmt, ast.ClassDef):
            classes.append(stmt)
            stack.extend(reversed(stmt.body))
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        else:
            children_stmts: list[ast.stmt] = []
            for child in ast.iter_child_nodes(stmt):
                if isinstance(child, ast.stmt):
                    children_stmts.append(child)
                elif isinstance(child, ast.excepthandler):
                    children_stmts.extend(child.body)
                elif hasattr(ast, "match_case") and isinstance(child, ast.match_case):
                    children_stmts.extend(child.body)
            stack.extend(reversed(children_stmts))
    return classes


def module_lcom4(tree: ast.Module, mod_symbols: set[str] | None = None) -> UnitCohesion:
    """Compute Module-level LCOM4 over top-level functions (§2.3)."""
    funcs = _collect_top_level_functions(tree)
    if len(funcs) < 2:
        return UnitCohesion(
            name="__module__",
            kind="module",
            lineno=funcs[0].lineno if funcs else 1,
            node_count=len(funcs),
            lcom4=None,
            cohesion=None,
        )

    s_mod = mod_symbols if mod_symbols is not None else _collect_module_symbols(tree)
    name_to_indices: dict[str, list[int]] = {}
    for i, f in enumerate(funcs):
        name_to_indices.setdefault(f.name, []).append(i)

    read_sets: list[set[str]] = []
    edges: list[tuple[int, int]] = []
    for i, f in enumerate(funcs):
        reads, calls = _collect_symbol_reads(f, s_mod)
        read_sets.append(reads)
        for callee in calls:
            for j in name_to_indices.get(callee, ()):
                if j != i:
                    edges.append((i, j))

    for i in range(len(funcs)):
        for j in range(i + 1, len(funcs)):
            if read_sets[i] & read_sets[j]:
                edges.append((i, j))

    k = _connected_components(funcs, edges)
    return UnitCohesion(
        name="__module__",
        kind="module",
        lineno=funcs[0].lineno,
        node_count=len(funcs),
        lcom4=k,
        cohesion=_unit_cohesion_score(k, len(funcs)),
    )


def analyze_module_cohesion(source: str | ast.Module) -> ModuleCohesion:
    """Analyze all class, static, and module-level cohesion units in a Python module (§2.4)."""
    tree = ast.parse(source) if isinstance(source, str) else source
    s_mod = _collect_module_symbols(tree)

    units: list[UnitCohesion] = []
    for cls_node in _collect_top_level_classes(tree):
        inst_unit, static_unit = analyze_class(cls_node, s_mod)
        units.append(inst_unit)
        if static_unit is not None:
            units.append(static_unit)

    mod_unit = module_lcom4(tree, s_mod)
    if mod_unit.node_count > 0:
        units.append(mod_unit)

    computable = sorted(
        (u for u in units if u.cohesion is not None and u.lcom4 is not None),
        key=lambda u: u.lineno,
    )
    if not computable:
        return ModuleCohesion(units=tuple(units), module_cohesion=None, lcom4_max=None, weight=0)

    total_weight = sum(u.node_count for u in computable)
    weighted_sum = sum(u.node_count * u.cohesion for u in computable if u.cohesion is not None)
    lcom4_max = max(u.lcom4 for u in computable if u.lcom4 is not None)
    return ModuleCohesion(
        units=tuple(units),
        module_cohesion=weighted_sum / total_weight,
        lcom4_max=lcom4_max,
        weight=total_weight,
    )


def aggregate_repo_cohesion(modules: Sequence[tuple[str, ModuleCohesion]]) -> float | None:
    """Aggregate module cohesion into repo-level cohesion score (0-100) (§2.4)."""
    computable = sorted(
        ((path, m) for path, m in modules if m.module_cohesion is not None and m.weight > 0),
        key=lambda item: item[0],
    )
    if not computable:
        return None
    total_weight = sum(m.weight for _, m in computable)
    weighted_sum = math.fsum(m.weight * m.module_cohesion for _, m in computable if m.module_cohesion is not None)
    return 100.0 * (weighted_sum / total_weight)
