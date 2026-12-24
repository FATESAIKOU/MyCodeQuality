"""Synthetic unit tests for deterministic AST cohesion metrics (LCOM4)."""

from __future__ import annotations

from qmetrics.cohesion import (
    aggregate_repo_cohesion,
    analyze_module_cohesion,
    round_half_up,
)


def test_class_lcom4_excludes_dunder_and_init_and_requires_two_nodes() -> None:
    src = """
class SingleMethod:
    def __init__(self, x):
        self.x = x

    def __repr__(self):
        return f"{self.x}"

    def compute(self):
        return self.x + 1
"""
    res = analyze_module_cohesion(src)
    assert len(res.units) == 1
    assert res.units[0].lcom4 is None
    assert res.units[0].cohesion is None
    assert res.module_cohesion is None


def test_class_lcom4_shared_attr_and_method_call_edges() -> None:
    src = """
class Order:
    def __init__(self, a, b):
        self.a = a
        self.b = b

    def step1(self):
        return self.a + 1

    def step2(self):
        return self.step1() * 2

    def unrelated(self):
        return self.b
"""
    res = analyze_module_cohesion(src)
    unit = res.units[0]
    assert unit.node_count == 3
    assert unit.lcom4 == 2
    assert round_half_up(unit.cohesion or 0.0, 2) == 0.5


def test_class_lcom4_dto_point_example_exempted_to_null() -> None:
    src = """
class Point:
    def __init__(self, x, y, z, w, v):
        self._x = x
        self._y = y
        self._z = z
        self._w = w
        self._v = v

    @property
    def x(self):
        return self._x

    @property
    def y(self):
        return self._y

    @property
    def z(self):
        return self._z

    @property
    def w(self):
        return self._w

    @property
    def v(self):
        return self._v
"""
    res = analyze_module_cohesion(src)
    assert res.units[0].lcom4 is None
    assert res.units[0].cohesion is None
    assert res.module_cohesion is None


def test_class_lcom4_dto_point_row_with_classmethod_factory_exempted_to_null() -> None:
    src = """
class PointRow:
    def __init__(self, x, y, z, w, v):
        self._x = x
        self._y = y
        self._z = z
        self._w = w
        self._v = v

    @property
    def x(self):
        return self._x

    @property
    def y(self):
        return self._y

    @property
    def z(self):
        return self._z

    @property
    def w(self):
        return self._w

    @property
    def v(self):
        return self._v

    @classmethod
    def from_row(cls, row):
        data = dict(row)
        return cls(**data)
"""
    res = analyze_module_cohesion(src)
    assert res.units[0].node_count == 6
    assert res.units[0].lcom4 is None
    assert res.units[0].cohesion is None
    assert res.module_cohesion is None


def test_class_lcom4_dto_cache_paired_accessors_kept_as_one() -> None:
    src = """
class Cache:
    def get_value(self):
        return self._cache

    def set_value(self, val):
        self._cache = val
"""
    res = analyze_module_cohesion(src)
    unit = res.units[0]
    assert unit.node_count == 2
    assert unit.lcom4 == 1
    assert unit.cohesion == 1.0
    assert res.module_cohesion == 1.0


def test_class_lcom4_non_dto_service_with_factory_includes_factory_node() -> None:
    src = """
class Service:
    def __init__(self, cfg):
        self.cfg = cfg

    def load(self):
        return self.cfg

    def run(self):
        return self.load()

    def validate(self):
        return self.cfg is not None

    @classmethod
    def from_cfg(cls, cfg):
        return cls(cfg)
"""
    res = analyze_module_cohesion(src)
    unit = res.units[0]
    assert unit.node_count == 4
    assert unit.lcom4 == 2
    assert round_half_up(unit.cohesion or 0.0, 2) == 0.67


def test_class_static_group_cohesion_and_dto_static_factory_exemption() -> None:
    src = """
class MathUtil:
    SCALE = 2

    @staticmethod
    def add(a, b):
        return a + b

    @staticmethod
    def add_scaled(a, b):
        return MathUtil.add(a, b) * MathUtil.SCALE

    @staticmethod
    def unrelated():
        return 42


class DtoWithStaticFactories:
    @property
    def x(self):
        return self._x

    @staticmethod
    def from_a(a):
        return DtoWithStaticFactories(a)

    @staticmethod
    def from_b(b):
        return DtoWithStaticFactories(b)
"""
    res = analyze_module_cohesion(src)
    math_static = [u for u in res.units if u.name == "MathUtil.__static__"][0]
    assert math_static.node_count == 3
    assert math_static.lcom4 == 2
    assert math_static.cohesion == 0.5

    dto_static = [u for u in res.units if u.name == "DtoWithStaticFactories.__static__"][0]
    assert dto_static.lcom4 is None
    assert dto_static.cohesion is None


def test_module_lcom4_conditional_defs_and_scoping_rules() -> None:
    src = """
import os

SHARED_CFG = 1
OTHER_CFG = 2
FLAG = True

if FLAG:
    def branch_fn():
        return SHARED_CFG
else:
    def branch_fn():
        return OTHER_CFG

def caller():
    return branch_fn()

def shadowed_local(SHARED_CFG):
    return SHARED_CFG + 1

def global_writer():
    global OTHER_CFG
    OTHER_CFG = 3
"""
    res = analyze_module_cohesion(src)
    mod_unit = [u for u in res.units if u.kind == "module"][0]
    # Nodes: branch_fn (0), branch_fn (1), caller (2), shadowed_local (3), global_writer (4)
    # Edges: caller -> branch_fn(0), branch_fn(1); global_writer <-> branch_fn(1) via OTHER_CFG
    # shadowed_local is isolated. So 2 connected components.
    assert mod_unit.node_count == 5
    assert mod_unit.lcom4 == 2
    assert mod_unit.cohesion == 0.75


def test_module_and_repo_aggregation_with_cache_example_and_rounding() -> None:
    src_a = """
class Cache:
    def get_value(self):
        return self._cache

    def set_value(self, val):
        self._cache = val

def f1():
    return 1

def f2():
    return 2
"""
    mod_a = analyze_module_cohesion(src_a)
    assert mod_a.module_cohesion == 0.5
    assert mod_a.lcom4_max == 2
    assert mod_a.weight == 4

    src_b = """
def g1():
    return 1
"""
    mod_b = analyze_module_cohesion(src_b)
    assert mod_b.module_cohesion is None

    repo_score = aggregate_repo_cohesion([("b.py", mod_b), ("a.py", mod_a)])
    assert repo_score == 50.0
    assert aggregate_repo_cohesion([("b.py", mod_b)]) is None

    # ROUND_HALF_UP check (not banker's rounding)
    assert round_half_up(2.675, 2) == 2.68
    assert round_half_up(0.12345, 4) == 0.1235


def test_factory_with_cls_constant():
    src = """
class D:
    K = 1
    DEFAULTS = {"x": 1}

    def get_x(self):
        return self._x

    @classmethod
    def make(cls):
        return cls(cls.K)

    @classmethod
    def from_defaults(cls):
        return cls(**cls.DEFAULTS)
"""
    mod = analyze_module_cohesion(src)
    assert len(mod.units) == 1
    u = mod.units[0]
    assert u.name == "D"
    assert u.lcom4 is None
    assert u.cohesion is None


def test_accessor_rejects_computation_and_calls():
    src = """
SCALE = 2

def helper(v):
    return v

class Computed:
    def get_a(self):
        return self._a + 1

    def get_b(self):
        return self._b.strip()

class HelperCall:
    def get_a(self):
        return helper(self._a)

    def get_b(self):
        return self._b * SCALE
"""
    mod = analyze_module_cohesion(src)
    by_name = {u.name: u for u in mod.units}
    assert by_name["Computed"].lcom4 == 2
    assert by_name["Computed"].cohesion == 0.0
    assert by_name["HelperCall"].lcom4 == 2
    assert by_name["HelperCall"].cohesion == 0.0


def test_long_elif_chain_no_recursion_error():
    lines = ["if cond0:", "    def f0(): return 0"]
    for i in range(1, 1005):
        lines.append(f"elif cond{i}:")
        lines.append(f"    def f{i}(): return {i}")
    src = "\n".join(lines)
    mod = analyze_module_cohesion(src)
    mod_units = [u for u in mod.units if u.kind == "module"]
    assert len(mod_units) == 1
    assert mod_units[0].node_count == 1005


def test_static_group_ignores_inherited_class_attr():
    import ast
    from qmetrics.cohesion import analyze_class

    src = """
class Base:
    K = 1

class U(Base):
    @staticmethod
    def a():
        return U.K

    @staticmethod
    def b():
        return U.K

    @staticmethod
    def c():
        return 9
"""
    tree = ast.parse(src)
    u_node = tree.body[1]
    _, static_unit = analyze_class(u_node, set())
    assert static_unit is not None
    assert static_unit.lcom4 == 3
    assert static_unit.cohesion == 0.0


def test_decorator_setter_name_must_match_method():
    src = """
class C:
    @d.setter
    def foo(self):
        return self._x

    @d.getter
    def bar(self):
        return self._y
"""
    mod = analyze_module_cohesion(src)
    assert len(mod.units) == 1
    assert mod.units[0].lcom4 == 2
    assert mod.units[0].cohesion == 0.0


def test_property_setter_deleter_matching_name_exempted():
    src = """
class C:
    @property
    def x(self):
        return self._x

    @x.setter
    def x(self, v):
        self._x = v

    @x.deleter
    def x(self):
        del self._x

    @property
    def y(self):
        return self._y
"""
    mod = analyze_module_cohesion(src)
    assert len(mod.units) == 1
    assert mod.units[0].lcom4 is None
    assert mod.units[0].cohesion is None


def test_static_group_shares_own_class_attr():
    import ast
    from qmetrics.cohesion import analyze_class

    src = """
class U:
    K = 1

    @staticmethod
    def a():
        return U.K

    @staticmethod
    def b():
        return U.K

    @staticmethod
    def c():
        return 9
"""
    tree = ast.parse(src)
    u_node = tree.body[0]
    _, static_unit = analyze_class(u_node, set())
    assert static_unit is not None
    assert static_unit.lcom4 == 2
    assert static_unit.cohesion == 0.5


def test_non_pure_classmethod_not_exempted():
    src = """
class D:
    def get_a(self):
        return self._a

    def get_b(self):
        return self._b

    @classmethod
    def helper(cls):
        return cls.build()
"""
    mod = analyze_module_cohesion(src)
    assert len(mod.units) == 1
    assert mod.units[0].lcom4 == 3
    assert mod.units[0].cohesion == 0.0


def test_async_def_accessor_exempted():
    src = """
class AsyncDTO:
    async def get_a(self):
        return self._a

    async def get_b(self):
        return self._b
"""
    mod = analyze_module_cohesion(src)
    assert len(mod.units) == 1
    assert mod.units[0].lcom4 is None
    assert mod.units[0].cohesion is None


def test_augassign_shares_instance_attr():
    src = """
class Counter:
    def inc(self):
        self._x += 1

    def add(self, n):
        self._x += n
"""
    mod = analyze_module_cohesion(src)
    assert len(mod.units) == 1
    assert mod.units[0].lcom4 == 1
    assert mod.units[0].cohesion == 1.0


def test_nested_def_lambda_comprehension_and_getattr():
    src = """
class Nested:
    def m1(self):
        def inner():
            return self._x
        return inner()

    def m2(self):
        fn = lambda: self._x
        return [fn() for _ in range(2)]

    def m3(self):
        return getattr(self, "_y")
"""
    mod = analyze_module_cohesion(src)
    assert len(mod.units) == 1
    # m1 and m2 share self._x; m3 uses getattr (not self._x) -> 2 components
    assert mod.units[0].lcom4 == 2
    assert mod.units[0].cohesion == 0.5


def test_inherited_class_instance_methods():
    src = """
class Base:
    def base_m(self):
        return self._x

class Child(Base):
    def child_a(self):
        return self._x

    def child_b(self):
        return self._x + 1
"""
    mod = analyze_module_cohesion(src)
    by_name = {u.name: u for u in mod.units}
    assert by_name["Child"].lcom4 == 1
    assert by_name["Child"].cohesion == 1.0


def test_dto_point_norm_exempt() -> None:
    """§9 裁決 2 範例 2: PointNorm with v.strip() and int(v) is DTO-exempt (null)."""
    src = """
class PointNorm:
    def set_a(self, v):
        self._a = v.strip()

    def get_a(self):
        return self._a

    def set_b(self, v):
        self._b = int(v)

    def get_b(self):
        return self._b
"""
    mod = analyze_module_cohesion(src)
    assert len(mod.units) == 1
    u = mod.units[0]
    assert u.name == "PointNorm"
    assert u.lcom4 is None
    assert u.cohesion is None


def test_dto_box_calls_class_method_not_exempt() -> None:
    """§9 裁決 2 範例 1: Box calling Box.norm(v) is not DTO-exempt (0.67)."""
    src = """
class Box:
    @staticmethod
    def norm(v):
        return v.strip()

    def set_a(self, v):
        self._a = Box.norm(v)

    def get_a(self):
        return self._a

    def set_b(self, v):
        self._b = v

    def get_b(self):
        return self._b
"""
    mod = analyze_module_cohesion(src)
    by_name = {u.name: u for u in mod.units}
    assert by_name["Box"].lcom4 == 2
    assert round(by_name["Box"].cohesion, 2) == 0.67


def test_dto_self_call_box_not_exempt() -> None:
    """§9 裁決 2 範例 3: SelfCallBox calling self._clean(v) is not DTO-exempt (0.67)."""
    src = """
class SelfCallBox:
    def _clean(self, v):
        return v.strip()

    def set_a(self, v):
        self._a = self._clean(v)

    def get_a(self):
        return self._a

    def get_b(self):
        return self._b
"""
    mod = analyze_module_cohesion(src)
    assert len(mod.units) == 1
    u = mod.units[0]
    assert u.lcom4 == 2
    assert round(u.cohesion, 2) == 0.67


def test_dto_setter_cls_free_name_exempt() -> None:
    """§9 裁決 2: cls.<m>() in an instance accessor is a free name and allowed."""
    src = """
class FreeClsDto:
    def set_a(self, v):
        self._a = cls.norm(v)

    def get_a(self):
        return self._a

    def set_b(self, v):
        self._b = v

    def get_b(self):
        return self._b
"""
    mod = analyze_module_cohesion(src)
    assert len(mod.units) == 1
    assert mod.units[0].lcom4 is None
    assert mod.units[0].cohesion is None


def test_dto_setter_disallowed_syntax_not_exempt() -> None:
    """§9 裁決 2: await, yield, yield from, AugAssign, lambda, rhs self are not exempt."""
    cases = [
        "    async def set_a(self, v):\n        self._a = await load(v)",
        "    def set_a(self, v):\n        self._a = yield v",
        "    def set_a(self, v):\n        self._a = yield from gen(v)",
        "    def set_a(self, v):\n        self._a += v",
        "    def set_a(self, v):\n        self._a = lambda y: y + 1",
        "    def set_a(self, v):\n        self._a = self._b = v",
        "    def set_a(self, v):\n        self._a, self._b = v",
        "    def set_a(self, v):\n        self._a = self._b",
        "    def set_a(self, v):\n        self._a = f(self)",
        "    def set_a(self, v):\n        self._a: int = f(self)",
    ]
    for setter in cases:
        src = f"""
class NonDto:
{setter}

    def get_a(self):
        return self._a

    def set_b(self, v):
        self._b = v

    def get_b(self):
        return self._b
"""
        mod = analyze_module_cohesion(src)
        assert mod.units[0].cohesion is not None, f"Expected non-DTO for:\n{setter}"


# #118 accessor contract (C-1 … C-8, C-10): W(RHS) is the setter-right-hand-side fixture from the design (§5).
# Accessor = class unit lcom4 None; non-accessor = lcom4 2, cohesion 0.67.


def _w_src(set_rhs: str, *, ann: bool = False, is_async: bool = False, get_ret: str = "self._a") -> str:
    target = "self._a: object" if ann else "self._a"
    set_kw = "async def" if is_async else "def"
    return f"""
class C(Base):
    {set_kw} set_a(self, v):
        {target} = {set_rhs}
    def get_a(self):
        return {get_ret}
    def set_b(self, v):
        self._b = v
    def get_b(self):
        return self._b
"""


def _instance_unit(src: str):
    import ast
    from qmetrics.cohesion import analyze_class

    return analyze_class(ast.parse(src).body[0], set())[0]


def _assert_accessor(src: str) -> None:
    unit = _instance_unit(src)
    assert unit.lcom4 is None
    assert unit.cohesion is None


def _assert_non_accessor(src: str) -> None:
    unit = _instance_unit(src)
    assert unit.lcom4 == 2
    assert round_half_up(unit.cohesion or 0.0, 2) == 0.67


def test_c1_ifexp_in_setter_stays_accessor() -> None:
    _assert_accessor(_w_src("v if v else None"))
    _assert_accessor(_w_src("v if v else None", ann=True))


def test_c2_boolop_in_setter_stays_accessor() -> None:
    _assert_accessor(_w_src("v or 0"))


def test_c3_sync_comprehensions_stay_accessor() -> None:
    _assert_accessor(_w_src("[x for x in v]"))
    _assert_accessor(_w_src("{x for x in v}"))
    _assert_accessor(_w_src("{x: 1 for x in v}"))
    _assert_accessor(_w_src("sum(x for x in v)"))


def test_c4_walrus_in_setter_stays_accessor() -> None:
    _assert_accessor(_w_src("(t := v.strip())"))


def test_c5_super_in_setter_is_non_accessor() -> None:
    _assert_non_accessor(_w_src("super().norm(v)"))
    _assert_non_accessor(_w_src("super().norm(v)", ann=True))
    _assert_non_accessor(_w_src("int(super().norm(v))"))
    _assert_non_accessor(_w_src("super().default"))
    _assert_non_accessor(_w_src("super(Base, v).norm(v)"))
    # alias: `super` is matched as a Name, not only as Call.func
    _assert_non_accessor(_w_src("(s := super)().norm(v)"))


def test_c6_async_comprehensions_in_async_setter_are_non_accessor() -> None:
    _assert_non_accessor(_w_src("[x async for x in v]", is_async=True))
    _assert_non_accessor(_w_src("{x async for x in v}", is_async=True))
    _assert_non_accessor(_w_src("{x: 1 async for x in v}", is_async=True))
    _assert_non_accessor(_w_src("(x async for x in v)", is_async=True))


def test_c7_getter_with_expression_return_is_non_accessor() -> None:
    _assert_non_accessor(_w_src("v", get_ret="self._a or 0"))
    _assert_non_accessor(_w_src("v", get_ret="self._a if self._a else 0"))


def test_c8_pure_factory_with_comprehension_or_super_still_exempted() -> None:
    comp = """
class C:
    def get_a(self):
        return self._a

    def get_b(self):
        return self._b

    @classmethod
    def make(cls, d):
        return cls(**{k: v for k, v in d.items()})
"""
    sup = """
class C(Base):
    def get_a(self):
        return self._a

    def get_b(self):
        return self._b

    @classmethod
    def make(cls, d):
        return cls(**super().defaults())
"""
    _assert_accessor(comp)
    _assert_accessor(sup)


def test_c10_dunder_class_in_setter_is_non_accessor() -> None:
    _assert_non_accessor(_w_src("__class__.norm(v)"))
    _assert_non_accessor(_w_src("(c := __class__).norm(v)"))
    _assert_accessor(_w_src("v.__class__"))
