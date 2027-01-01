"""Repository-wide static code quality metrics at a single commit."""

from collections import defaultdict
from qmetrics import arch_score, cognitive, cohesion, imports, metrics

COMPLEX_THRESHOLD = 15  # a scoring unit above this cognitive complexity is a complex function


def source_blobs(git, rev, src, exclude=()):
    """path -> blob sha of the .py files under src at rev, minus those at or under an excluded path."""
    return {f: sha for f, sha in metrics.list_tree(git, rev, metrics.prefix_of(src)).items()
            if not any(f == e or f.startswith(e + "/") for e in exclude)}


def analyze(git, rev, src, tests, top_modules=5, exclude=()):
    sp = metrics.prefix_of(src)

    src_blobs = source_blobs(git, rev, src, exclude)
    # tests=None: no test modules are read and tests_count is None (daily mode, #261)
    tests_blobs = {} if tests is None else metrics.list_tree(git, rev, metrics.prefix_of(tests))

    all_shas = list(src_blobs.values()) + list(tests_blobs.values())
    texts = git.read_blobs(all_shas)

    cache = {}

    def text_of(sha):
        return texts[sha].decode("utf-8", "replace") if sha else ""

    def tree_of(sha):
        if sha not in cache:
            cache[sha] = metrics.parse(texts[sha])
        return cache[sha]

    src_failures = []
    for f in sorted(src_blobs):
        _, ok = tree_of(src_blobs[f])
        if not ok:
            src_failures.append({"file": f, "scope": "src"})

    tests_failures = []
    for f in sorted(tests_blobs):
        _, ok = tree_of(tests_blobs[f])
        if not ok:
            tests_failures.append({"file": f, "scope": "tests"})

    parse_failures = sorted(src_failures + tests_failures, key=lambda x: (x["file"], x["scope"]))

    applicable = bool(src_blobs)

    files_count = len(src_blobs)
    lines_count = sum(len(metrics.lines_of(text_of(src_blobs[f]))) for f in src_blobs)

    if tests is None or tests_failures:
        tests_count = None
    else:
        tests_count = sum(metrics.count_tests(tree_of(tests_blobs[f])[0]) for f in tests_blobs)

    if src_failures:
        totals = {
            "files": files_count,
            "lines": lines_count,
            "functions": None,
            "tests": tests_count,
            "cognitive_units": None,
            "cognitive": None,
        }
        return {
            "applicable": applicable,
            "totals": totals,
            "counts": None,
            "ratios": None,
            "findings": None,
            "arch": None,
            "arch_score": arch_score.null_result(),
            "parse_failures": parse_failures,
            "warnings": [],
        }

    if not applicable:
        totals = {
            "files": 0,
            "lines": 0,
            "functions": 0,
            "tests": tests_count,
            "cognitive_units": 0,
            "cognitive": 0,
        }
        counts = {
            "long_files": 0,
            "long_functions": 0,
            "deep_functions": 0,
            "ast_dup_functions": 0,
            "dup_windows": 0,
            "smell_events": 0,
            "complex_functions": 0,
            "dup_lines": 0,
        }
        ratios = {
            "long_files": None,
            "long_functions": None,
            "deep_functions": None,
            "ast_dup_functions": None,
            "complex_functions": None,
            "dup_lines": None,
        }
        return {
            "applicable": False,
            "totals": totals,
            "counts": counts,
            "ratios": ratios,
            "findings": [],
            "arch": {
                "modules": 0, "edges": 0, "cycles": 0, "modules_in_cycles": 0,
                "max_fan_in": 0, "max_fan_out": 0, "unresolved_internal_like": 0,
                "unresolved_self_prefix": 0, "shadowed_files": [], "packages": [],
            },
            "arch_score": arch_score.null_result(),
            "parse_failures": parse_failures,
            "warnings": [],
        }

    findings = []
    long_files = 0
    file_windows = {}
    file_window_lines = {}
    window_files = defaultdict(set)
    shape_groups = defaultdict(list)
    all_funcs = []
    cog_units = 0
    cog_total = 0
    complex_functions = 0
    trees = {}
    cog_units_by_path = {}
    complex_functions_by_path = {}
    functions_by_path = {}
    cohesion_by_path = {}

    for f in sorted(src_blobs):
        text = text_of(src_blobs[f])
        lines = metrics.lines_of(text)
        n_lines = len(lines)
        if n_lines > 1000:
            long_files += 1
            findings.append({"kind": "long_file", "file": f, "function": None, "value": n_lines})

        wlines = metrics.window_lines(lines)
        file_window_lines[f] = wlines
        wins = set(wlines)
        file_windows[f] = wins
        for w in wins:
            window_files[w].add(f)

        tree, _ = tree_of(src_blobs[f])
        trees[f] = tree
        cohesion_by_path[f] = cohesion.analyze_module_cohesion(tree)
        fn_dict = metrics.funcs(tree)
        functions_by_path[f] = len(fn_dict)
        for (qname, k), (start, end, d, sh) in sorted(fn_dict.items()):
            fn_len = end - start + 1
            all_funcs.append((f, qname, fn_len, d, sh))
            if fn_len > 50:
                findings.append({"kind": "long_function", "file": f, "function": qname, "value": fn_len})
            if d >= 4:
                findings.append({"kind": "deep_function", "file": f, "function": qname, "value": d})
            if sh is not None:
                shape_groups[sh].append((f, qname))

        file_cog_units = 0
        file_complex_functions = 0
        for (qname, _), value in cognitive.scores(tree).items():
            cog_units += 1
            file_cog_units += 1
            cog_total += value
            if value > COMPLEX_THRESHOLD:
                complex_functions += 1
                file_complex_functions += 1
                findings.append({"kind": "complex_function", "file": f, "function": qname, "value": value})
        cog_units_by_path[f] = file_cog_units
        complex_functions_by_path[f] = file_complex_functions

    long_functions = sum(1 for _, _, fn_len, _, _ in all_funcs if fn_len > 50)
    deep_functions = sum(1 for _, _, _, d, _ in all_funcs if d >= 4)

    # ast_dup_functions
    ast_dup_functions = 0
    for sh, group in shape_groups.items():
        if len(group) >= 2:
            ast_dup_functions += len(group) - 1
            for f, qname in group:
                findings.append({
                    "kind": "ast_dup_function",
                    "file": f,
                    "function": qname,
                    "value": len(group),
                })

    # dup_windows
    counted_windows = {w for w, files in window_files.items() if len(files) >= 2}
    dup_windows = len(counted_windows)
    for f in sorted(src_blobs):
        shared = file_windows[f] & counted_windows
        if shared:
            findings.append({
                "kind": "dup_windows",
                "file": f,
                "function": None,
                "value": len(shared),
            })

    # dup_lines: distinct (file, line) rows covered by a counted window (a row shared by
    # several windows counts once; blank and comment rows are never in a window)
    dup_lines = len({(f, n) for f in src_blobs for w, ns in file_window_lines[f].items()
                     if w in counted_windows for n in ns})

    smell_events = long_files + long_functions + deep_functions + ast_dup_functions + dup_windows

    counts = {
        "long_files": long_files,
        "long_functions": long_functions,
        "deep_functions": deep_functions,
        "ast_dup_functions": ast_dup_functions,
        "dup_windows": dup_windows,
        "smell_events": smell_events,
        "complex_functions": complex_functions,
        "dup_lines": dup_lines,
    }

    totals = {
        "files": files_count,
        "lines": lines_count,
        "functions": len(all_funcs),
        "tests": tests_count,
        "cognitive_units": cog_units,
        "cognitive": cog_total,
    }

    ratios = {
        "long_files": {"num": long_files, "den": totals["files"]} if totals["files"] > 0 else None,
        "long_functions": {"num": long_functions, "den": totals["functions"]} if totals["functions"] > 0 else None,
        "deep_functions": {"num": deep_functions, "den": totals["functions"]} if totals["functions"] > 0 else None,
        "ast_dup_functions": {"num": ast_dup_functions, "den": totals["functions"]} if totals["functions"] > 0 else None,
        "complex_functions": {"num": complex_functions, "den": cog_units} if cog_units > 0 else None,
        "dup_lines": {"num": dup_lines, "den": totals["lines"]} if totals["lines"] > 0 else None,
    }

    arch = imports.analyze(trees, sp)
    findings += arch["findings"]
    findings.sort(key=lambda x: (x["kind"], x["file"], x["function"] or "", x["value"]))

    score_payload = arch_score.compute_arch_score(
        applicable=True,
        src_failures=src_failures,
        arch=arch["arch"],
        module_details=arch["module_details"],
        cohesion_by_path=cohesion_by_path,
        cog_units_by_path=cog_units_by_path,
        complex_functions_by_path=complex_functions_by_path,
        functions_by_path=functions_by_path,
        total_cog_units=cog_units,
        total_complex_functions=complex_functions,
        top_n=top_modules,
    )

    return {
        "applicable": True,
        "totals": totals,
        "counts": counts,
        "ratios": ratios,
        "findings": findings,
        "arch": arch["arch"],
        "arch_score": score_payload,
        "parse_failures": parse_failures,
        "warnings": arch["warnings"],
    }
