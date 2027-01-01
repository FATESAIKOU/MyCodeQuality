"""qmetrics CLI: `qmetrics diff` with three ways to name the base and head commits."""

import argparse
import json
import re
import sys

from qmetrics import REPO_SCHEMA_VERSION, SCHEMA_VERSION, __version__
from qmetrics import daily, gate, gitio, metrics, repo

EXIT_TOOL_ERROR = 2


def build_parser():
    p = argparse.ArgumentParser(prog="qmetrics", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("diff", help="static quality numbers for one base..head diff")
    d.add_argument("--repo", default=".", help="path inside the working tree (default: .)")
    d.add_argument("--merge", metavar="COMMIT", help="merge commit: base is its first parent")
    d.add_argument("--pr-base", metavar="REV", help="PR mode: base end (base = merge-base)")
    d.add_argument("--pr-head", metavar="REV", help="PR mode: head end")
    d.add_argument("--base", metavar="SHA", help="explicit base (needs --head)")
    d.add_argument("--head", metavar="SHA", help="explicit head (needs --base)")
    d.add_argument("--src", default="src")
    d.add_argument("--tests", default="tests")
    d.add_argument("--json", action="store_true", help="print the JSON report instead of the summary")
    g = sub.add_parser("gate", help="Q1: fail on crossing_1000 / ast_dup unless the PR carries an allow label (default: quality:arch-ok)")
    g.add_argument("--file", required=True, help="JSON report from `qmetrics diff --json`")
    g.add_argument("--event", required=True, help="GitHub event name; only pull_request is judged")
    g.add_argument("--labels-json", default="[]", help="JSON array of PR label names (default: [])")
    g.add_argument("--allow-label", action="append", metavar="LABEL", default=None,
                   help="label that lets a failing PR pass; repeatable; exact match; use the =form for a leading '-' (default: quality:arch-ok)")
    r = sub.add_parser("repo", help="static quality metrics for an entire repo at a rev")
    r.add_argument("--repo", default=".", help="path inside the working tree (default: .)")
    r.add_argument("--rev", default="HEAD", help="commit to measure (default: HEAD)")
    r.add_argument("--src", default="src", help="source directory (default: src)")
    r.add_argument("--tests", default="tests", help="tests directory (default: tests)")
    r.add_argument("--top-modules", type=int, default=5, help="number of worst modules to list (default: 5)")
    r.add_argument("--json", action="store_true", help="print the JSON report instead of the summary")
    dl = sub.add_parser("daily", help="daily quality and arch scores of main branches over a JST date window")
    dl.add_argument("--config", required=True, metavar="FILE", help="daily config (kind qmetrics-daily-config)")
    dl.add_argument("--clones", required=True, metavar="DIR", help="directory holding the local clones named by dir")
    dl.add_argument("--start", required=True, metavar="YYYY-MM-DD", help="first JST day, inclusive")
    dl.add_argument("--end", required=True, metavar="YYYY-MM-DD", help="last JST day, inclusive")
    dl.add_argument("--out", metavar="FILE", help="write the JSON to FILE instead of stdout")
    return p


def pick_mode(a):
    modes = []
    if a.merge:
        modes.append("merge")
    if a.pr_base or a.pr_head:
        modes.append("pr")
    if a.base or a.head:
        modes.append("given")
    if len(modes) != 1:
        raise gitio.ToolError("bad_arguments", "give exactly one of: --merge | --pr-base+--pr-head | --base+--head")
    if modes[0] == "pr" and not (a.pr_base and a.pr_head):
        raise gitio.ToolError("bad_arguments", "PR mode needs both --pr-base and --pr-head")
    if modes[0] == "given" and not (a.base and a.head):
        raise gitio.ToolError("bad_arguments", "--base and --head must be given together")
    return modes[0]


def run_diff(a):
    mode = pick_mode(a)
    with gitio.make_home() as home:
        git = gitio.Git(a.repo, home)
        warnings = gitio.preflight(git)  # (g) before any base is resolved
        if mode == "merge":
            base, head = gitio.first_parent(git, a.merge)
            basis = "first_parent"
        elif mode == "pr":
            base, head = gitio.merge_base(git, a.pr_base, a.pr_head)
            basis = "merge_base"
        else:
            base, head = gitio.resolve_commit(git, a.base), gitio.resolve_commit(git, a.head)
            basis = "given"
        result = metrics.analyze(git, base, head, a.src, a.tests)
        return {
            "schema_version": SCHEMA_VERSION,
            "tool_version": __version__,
            "python_version": f"{sys.version_info.major}.{sys.version_info.minor}",
            "git_version": git.version(),
            "base": base, "head": head, "basis": basis,
            "src": a.src, "tests": a.tests,
            **result,
            "warnings": warnings,
        }


def run_repo(a):
    top_modules = getattr(a, "top_modules", 5)
    if top_modules < 0:
        raise gitio.ToolError("bad_arguments", "--top-modules must be >= 0")
    with gitio.make_home() as home:
        git = gitio.Git(a.repo, home)
        warnings = gitio.preflight(git, history=False)
        rev = gitio.resolve_commit(git, a.rev)
        result = repo.analyze(git, rev, a.src, a.tests, top_modules=top_modules)
        codes = result.pop("warnings")  # analyze's codes join preflight's: one sorted, de-duplicated list
        return {
            "kind": "qmetrics-repo",
            "schema_version": REPO_SCHEMA_VERSION,
            "tool_version": __version__,
            "python_version": f"{sys.version_info.major}.{sys.version_info.minor}",
            "git_version": git.version(),
            "rev": rev,
            "src": a.src,
            "tests": a.tests,
            **result,
            "warnings": sorted(set(warnings) | set(codes)),
        }


def run_daily(a):
    report = daily.run(daily.load_config(a.config), a.clones, a.start, a.end)
    return {
        "tool_version": __version__,
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}",
        **report,
    }


def render_json(report):
    return json.dumps(report, sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def show(v):
    if v is None:
        return "unknown"
    return str(v).lower() if isinstance(v, bool) else str(v)


def _fmt_score(v):
    return "unknown" if v is None else f"{v:.2f}"


def _render_arch_score(asc):
    if asc is None:
        return []
    if asc["score"] is None:
        return [f"arch_score: unknown ({asc['formula_version']})"]
    c = asc["components"]
    out = [
        f"arch_score: {asc['score']:.2f} ({asc['formula_version']}; "
        f"cohesion={_fmt_score(c['cohesion'])}, cycle={_fmt_score(c['cycle'])}, "
        f"coupling={_fmt_score(c['coupling'])}, complexity={_fmt_score(c['complexity'])})"
    ]
    worst = asc.get("worst_modules") or []
    if worst:
        out.append(f"worst_modules (top {len(worst)}):")
        for m in worst:
            reasons = ", ".join(m["reasons"])
            out.append(
                f"  {m['score']:.2f}  {m['path']}  [{reasons}]  "
                f"lcom4={show(m['lcom4_max'])} fan_out={m['fan_out']} complex={m['complex_functions']}"
            )
    return out


def render_repo_summary(r):
    out = [
        f"qmetrics repo {r['tool_version']} (schema {r['schema_version']}, python {r['python_version']}, git {r['git_version']})",
        f"rev {r['rev']}",
    ]
    if r["parse_failures"]:
        out.append(f"INCOMPLETE: {len(r['parse_failures'])} parse failure(s); null values are undetermined")
    if not r["applicable"]:
        out.append(f"not applicable: no .py files under {r['src']}")
    else:
        tot = r["totals"]
        out.append(f"totals: files={show(tot['files'])} lines={show(tot['lines'])} functions={show(tot['functions'])} tests={show(tot['tests'])}")
        if r["counts"]:
            out += [f"{k}: {show(v)}" for k, v in sorted(r["counts"].items())]
        if r["findings"]:
            for f in r["findings"]:
                fn = f" {f['function']}" if f["function"] else ""
                out.append(f"  {f['kind']} {f['file']}{fn} {f['value']}")
    out.extend(_render_arch_score(r.get("arch_score")))
    for f in r["parse_failures"]:
        out.append(f"parse_failure ({f['scope']}): {f['file']} -> undetermined")
    out += [f"warning: {w}" for w in r["warnings"]]
    return "\n".join(out) + "\n"


def render_summary(r):
    out = [f"qmetrics {r['tool_version']} (schema {r['schema_version']}, python {r['python_version']},"
           f" git {r['git_version']})",
           f"base {r['base']} ({r['basis']})", f"head {r['head']}"]
    if r["parse_failures"]:
        out.append(f"INCOMPLETE: {len(r['parse_failures'])} parse failure(s); null values are"
                   " undetermined, listed events are a lower bound")
    if not r["applicable"]:
        out.append(f"not applicable: no .py files under {r['src']}")
    else:
        out.append(f"code_change: {show(r['code_change'])}")
        out += [f"{k}: {show(v)}" for k, v in sorted(r["counts"].items())]
        out.append(f"grew_over50: {show(r['grew_over50'])}")
        for e in r["events"]:
            if e["kind"] != "changed_function":
                out.append(f"  {e['kind']} {e['file']} {e['function'] or '-'} {e['before']} -> {e['after']}")
    out.append(f"tests_touched: {str(r['tests_touched']).lower()}")
    out.append(f"net_new_tests: {show(r['net_new_tests'])}")
    for f in r["parse_failures"]:
        out.append(f"parse_failure ({f['scope']}, {f['side']}): {f['file']} -> undetermined")
    out += [f"warning: {w}" for w in r["warnings"]]
    return "\n".join(out) + "\n"


def _one_line(text):
    """Tool errors are one stderr line: escape control characters (a path may contain a newline)."""
    return re.sub(r"[\x00-\x1f\x7f]", lambda m: repr(m.group())[1:-1], text)


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.cmd == "gate":
        try:
            rc, lines = gate.decide(args.file, args.event, args.labels_json,
                                    allow_labels=args.allow_label)
        except gitio.ToolError as e:
            print(f"qmetrics: error {e.code}: {_one_line(e.message)}", file=sys.stderr)
            return EXIT_TOOL_ERROR
        sys.stdout.write("\n".join(lines) + "\n")
        return rc
    if args.cmd == "daily":
        try:
            text = render_json(run_daily(args))
        except gitio.ToolError as e:
            print(f"qmetrics: error {e.code}: {_one_line(e.message)}", file=sys.stderr)
            return EXIT_TOOL_ERROR
        if args.out:
            try:
                with open(args.out, "w", encoding="utf-8") as f:
                    f.write(text)
            except OSError as e:
                print(f"qmetrics: error write_failed: {_one_line(str(e))}", file=sys.stderr)
                return EXIT_TOOL_ERROR
        else:
            sys.stdout.write(text)
        return 0
    if args.cmd == "repo":
        try:
            report = run_repo(args)
        except gitio.ToolError as e:
            print(f"qmetrics: error {e.code}: {_one_line(e.message)}", file=sys.stderr)
            return EXIT_TOOL_ERROR
        sys.stdout.write(render_json(report) if args.json else render_repo_summary(report))
        return 0
    try:
        report = run_diff(args)
    except gitio.ToolError as e:
        print(f"qmetrics: error {e.code}: {_one_line(e.message)}", file=sys.stderr)
        return EXIT_TOOL_ERROR
    sys.stdout.write(render_json(report) if args.json else render_summary(report))
    return 0
