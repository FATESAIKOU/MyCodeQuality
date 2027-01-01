"""Daily main-branch quality and arch scores (#261). Design: docs/design-notes/261-daily-scores.md.

Reads local clones without explicit fetches, clock, or local time zone. Each JST day takes the
newest first-parent commit of the branch committed before the next JST midnight, so a day with no
new commit carries the previous day's commit (`changed: false`).
"""

import datetime as dt
import json
import os
import re
import unicodedata

from qmetrics import DAILY_SCHEMA_VERSION, REPO_SCHEMA_VERSION, __version__, code_quality, gitio, repo

CONFIG_KIND = "qmetrics-daily-config"
OUTPUT_KIND = "qmetrics-daily"
JST = dt.timezone(dt.timedelta(hours=9), "+09:00")
ONE_DAY = dt.timedelta(days=1)
DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _bad(message):
    return gitio.ToolError("bad_config", message)


def _fields(obj, allowed, label):
    """An object with exactly the allowed keys (no unknown, none missing)."""
    if not isinstance(obj, dict):
        raise _bad(f"{label} must be an object")
    extra = set(obj) - set(allowed)
    missing = set(allowed) - set(obj)
    if extra or missing:
        raise _bad(f"{label} keys: unknown {sorted(extra)}, missing {sorted(missing)}")


def _text(value, label):
    """A non-empty string of at most 4096 characters with no control, surrogate or line/paragraph separator (C-20)."""
    if (not isinstance(value, str) or not value or len(value) > 4096
            or any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in value)):
        raise _bad(f"{label} must be a non-empty string of at most 4096 characters without control characters")
    return value


def _rel(value, label, allow_root=False):
    """A normalized relative path: no empty, '.' or '..' segments (so no './', '//', trailing '/')."""
    _text(value, label)
    if allow_root and value == ".":
        return value
    if any(p in ("", ".", "..") for p in value.split("/")):
        raise _bad(f"{label} must be a normalized relative path: {value!r}")
    return value


def check_config(cfg):
    """Raise exit-2 ToolErrors for any config rule the design lists; returns None."""
    _fields(cfg, {"kind", "schema_version", "repos"}, "config")
    if cfg["kind"] != CONFIG_KIND:
        raise _bad(f"kind must be {CONFIG_KIND!r}")
    if type(cfg["schema_version"]) is not int or cfg["schema_version"] != DAILY_SCHEMA_VERSION:
        raise _bad(f"schema_version must be {DAILY_SCHEMA_VERSION}")
    if not isinstance(cfg["repos"], list) or not cfg["repos"]:
        raise _bad("repos must be a non-empty list")
    names = set()
    for r in cfg["repos"]:
        _fields(r, {"name", "dir", "branch", "targets"}, "repo")
        name = _text(r["name"], "repo name")
        if name in names:
            raise _bad(f"duplicate repo name: {name}")
        names.add(name)
        _rel(r["dir"], "repo dir")
        _text(r["branch"], "branch")
        if not isinstance(r["targets"], list) or not r["targets"]:
            raise _bad(f"{name}: targets must be a non-empty list")
        target_names = set()
        for t in r["targets"]:
            _fields(t, {"name", "src", "tests"}, "target")
            tname = _text(t["name"], "target name")
            if tname in target_names:
                raise _bad(f"{name}: duplicate target name: {tname}")
            target_names.add(tname)
            src = _rel(t["src"], "src", allow_root=True)
            if not isinstance(t["tests"], list) or not t["tests"]:
                raise _bad(f"{name}:{tname}: tests must be a non-empty list")
            for item in t["tests"]:
                _rel(item, "tests item")
                if src == item or src.startswith(item + "/"):
                    raise _bad(f"{name}:{tname}: src {src!r} is inside tests item {item!r}")


def load_config(path):
    """Read and validate the config file."""
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError, RecursionError) as e:
        raise _bad(f"cannot read config: {e}")
    check_config(cfg)
    return cfg


def parse_day(text, label):
    if not isinstance(text, str) or not DAY_RE.fullmatch(text):
        raise gitio.ToolError("bad_date", f"{label} must be YYYY-MM-DD")
    try:
        day = dt.date.fromisoformat(text)
        if day in (dt.date.min, dt.date.max):
            raise ValueError("date cannot be shifted by one day")
        return day
    except ValueError:
        raise gitio.ToolError("bad_date", f"{label} is not a real date: {text}")


def _cutoff(day):
    """Unix seconds of the next JST midnight: a commit before it belongs to `day` or earlier."""
    return int(dt.datetime.combine(day + ONE_DAY, dt.time(), tzinfo=JST).timestamp())


def _first_parent_chain(git, sha):
    out = git.text("log", "--first-parent", "--format=%H %ct", sha)
    return [(h, int(ct)) for h, ct in (line.split() for line in out.splitlines())]


def _rev_at(chain, cutoff):
    """Newest first-parent commit committed before cutoff; None when there is none (C-2, C-4)."""
    return next((h for h, ct in chain if ct < cutoff), None)


def measure_target(git, rev, target):
    """repo.analyze for one target at rev, tests excluded, with the fields `qmetrics repo` writes (used by #262)."""
    res = repo.analyze(git, rev, target["src"], None, exclude=tuple(target["tests"]))
    return {**res, "src": target["src"], "tool_version": __version__, "schema_version": REPO_SCHEMA_VERSION}


def tree_sha(git, rev, src):
    return git.text("rev-parse", f"{rev}^{{tree}}" if src == "." else f"{rev}:{src}")


def _summary(res):
    """The per-target numbers a daily row needs (the analyze dict itself is not kept)."""
    legacy = code_quality.legacy_quality(res)
    arch = code_quality.arch_quality(res)
    reason = code_quality.unavailable_reason(res)
    return {
        "lines": res["totals"]["lines"],
        "modules": None if res["arch"] is None else res["arch"]["modules"],
        "quality_score": legacy,
        "quality_reason": None if legacy is not None else reason,
        "arch_score": arch,
        "arch_reason": None if arch is not None else reason,
    }


def _measured(git, rev, target, memo):
    """_summary of measure_target, computed once per (src, tests, src tree) (C-17)."""
    key = (target["src"], tuple(target["tests"]), tree_sha(git, rev, target["src"]))
    if key not in memo:
        memo[key] = _summary(measure_target(git, rev, target))
    return memo[key]


def _cell(git, day, name, target, rev, memo, measure):
    cell = {"date": day.isoformat(), "repo": name, "target": target["name"], "rev": rev,
            "counted": False, "lines": 0, "modules": 0, "quality_score": None, "arch_score": None,
            "quality_reason": "no_commit", "arch_reason": "no_commit"}
    if rev is None:
        return cell
    if not repo.source_blobs(git, rev, target["src"], tuple(target["tests"])):
        cell["quality_reason"] = cell["arch_reason"] = "not_applicable"
        return cell
    cell["counted"] = True
    if measure:
        cell.update(_measured(git, rev, target, memo))
    return cell


def _unmeasured(git, rev):
    """Non-.py blobs of the whole tree at rev, by lower-cased extension: files and bytes (C-19)."""
    if rev is None:
        return []
    counts = {}
    for rec in gitio.split_z(git.out("ls-tree", "-r", "-l", "-z", rev)):
        meta, _, path = rec.partition("\t")
        _, typ, _, size = meta.split()
        if typ != "blob" or path.endswith(".py"):
            continue
        ext = os.path.splitext(path)[1].lower() or "(none)"
        files, total = counts.get(ext, (0, 0))
        counts[ext] = (files + 1, total + int(size))
    return [{"ext": ext, "files": files, "bytes": total} for ext, (files, total) in sorted(counts.items())]


def _combine(members, any_commit):
    """One total over counted cells (design 6). Each dimension: null with the first cell's reason when
    some cell is null; not_applicable when Σlines is 0; otherwise the lines-weighted mean (C-6, C-7, C-13)."""
    members = sorted(members, key=lambda c: (c["repo"], c["target"]))
    lines = sum(c["lines"] for c in members)
    out = {"lines": lines, "quality_score": None, "arch_score": None,
           "quality_reason": None, "arch_reason": None}
    if not members:
        reason = "not_applicable" if any_commit else "no_commit"
        out["quality_reason"] = out["arch_reason"] = reason
        return out
    for dim in ("quality", "arch"):
        key, reason_key = f"{dim}_score", f"{dim}_reason"
        first = next((c[reason_key] for c in members if c[key] is None), None)
        if first is not None:
            out[reason_key] = first
        elif lines == 0:
            out[reason_key] = "not_applicable"
        else:
            out[key] = sum(c[key] * c["lines"] for c in members) / lines
    return out


def run(config, clones, start, end):
    """The daily report dict (no tool_version or python_version; the CLI adds them)."""
    check_config(config)
    first, last = parse_day(start, "start"), parse_day(end, "end")
    if first > last:
        raise gitio.ToolError("bad_date", "start is after end")
    window = [first + ONE_DAY * i for i in range((last - first).days + 1)]
    allp = [first - ONE_DAY] + window
    memo = {}
    states = {}
    with gitio.make_home() as home:
        for r in config["repos"]:
            git = open_clone(clones, r, home)
            gitio.preflight(git)
            chain = _first_parent_chain(git, gitio.resolve_commit(git, r["branch"]))
            revs = {d: _rev_at(chain, _cutoff(d)) for d in allp}
            targets = sorted(r["targets"], key=lambda t: t["name"])
            cells = {}
            for d in allp:
                for t in targets:
                    cells[(d, t["name"])] = _cell(git, d, r["name"], t, revs[d], memo, measure=d >= first)
            states[r["name"]] = {
                "branch": r["branch"], "revs": revs, "cells": cells, "targets": targets,
                "unmeasured": _unmeasured(git, revs[last]),
            }
    return _report(states, window)


def open_clone(clones, r, home):
    path = os.path.join(clones, r["dir"])
    if not os.path.isdir(path):
        raise gitio.ToolError("clone_missing", f"no clone for {r['name']} at {r['dir']}")
    git = gitio.Git(path, home)
    if os.path.realpath(git.root) != os.path.realpath(path):
        raise gitio.ToolError("clone_missing", f"{r['dir']} is not the top of a git clone")
    return git


def _counted_names(st, d):
    return [t["name"] for t in st["targets"] if st["cells"][(d, t["name"])]["counted"]]


def _report(states, window):
    names = sorted(states)
    rows, totals = [], []
    for d in window:
        prev = d - ONE_DAY
        for name in names:
            st = states[name]
            for t in st["targets"]:
                cell = st["cells"][(d, t["name"])]
                changed = cell["rev"] is not None and cell["rev"] != st["revs"][prev]
                rows.append(_row(cell, changed))
            members = [st["cells"][(d, t["name"])] for t in st["targets"]]
            counted = [c for c in members if c["counted"]]
            total = _combine(counted, any(c["rev"] is not None for c in members))
            total.update({"date": d.isoformat(), "repo": name,
                          "targets": [c["target"] for c in counted],
                          "scope_changed": _counted_names(st, d) != _counted_names(st, prev)})
            totals.append(total)
        everything = [c for name in names for c in
                      (states[name]["cells"][(d, t["name"])] for t in states[name]["targets"])]
        counted = [c for c in everything if c["counted"]]
        total = _combine(counted, any(c["rev"] is not None for c in everything))
        scope = sorted(f"{n}:{t}" for n in names for t in _counted_names(states[n], d))
        scope_before = sorted(f"{n}:{t}" for n in names for t in _counted_names(states[n], prev))
        total.update({"date": d.isoformat(), "repo": None,
                      "targets": [f"{c['repo']}:{c['target']}" for c in counted],
                      "scope_changed": scope != scope_before})
        totals.append(total)
    return {
        "kind": OUTPUT_KIND,
        "schema_version": DAILY_SCHEMA_VERSION,
        "legacy_version": code_quality.LEGACY_VERSION,
        "arch_version": code_quality.ARCH_VERSION,
        "window": {"start": window[0].isoformat(), "end": window[-1].isoformat(), "tz": "+09:00"},
        "repos": [{"name": n, "branch": states[n]["branch"], "unmeasured": states[n]["unmeasured"]}
                  for n in names],
        "rows": rows,
        "totals": totals,
    }


def _row(cell, changed):
    row = {k: v for k, v in cell.items() if k != "counted"}
    row["changed"] = changed
    return row
