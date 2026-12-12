"""Conventions, default config, ticket reference and verdict matching for taskquality."""

import re
from dataclasses import dataclass

from taskquality.formats import ToolError, parse_pr_id

DEFAULT_CONFIG = {
    "kind": "taskquality-config",
    "schema_version": 1,
    "ticket_ref_keywords": [
        "closes",
        "close",
        "closed",
        "fixes",
        "fix",
        "fixed",
        "resolves",
        "resolve",
        "resolved",
        "refs",
        "ref",
    ],
    "verdict_sources": ["comments"],
    "github_review_role": "審查",
    "verdict_pattern": r"^(?P<role>\S*審查)：(?P<model>[^（）\s]+(?: (?!結論：)[^（）\s]+)*)(?:(?:（(?P<note>[^）]*)） ?)| )結論：(?P<verdict>[^（]+?)(?:（[^）]*）)?（(?:(?![0-9a-f]{7})(?!head )[^）;；])*head (?P<head>[0-9a-f]{7,40})(?:[；;，,][^）]*)?）",
    "review_roles": ["審查"],
    "pass_verdicts": ["可以 merge", "通過"],
    "fail_verdicts": ["要修", "要退回", "要退回設計"],
    "rework_keywords": ["修正", "fix", "fixes", "follow-up", "revert"],
    "ci_workflows": None,
    "ci_green_conclusions": ["success", "neutral", "skipped"],
}


def heads_match(h1: str, h2: str) -> bool:
    """Return True if h1 and h2 are prefixes of each other (case-insensitive)."""
    h1_l = h1.lower()
    h2_l = h2.lower()
    return h1_l.startswith(h2_l) or h2_l.startswith(h1_l)


def match_ticket_ref(
    title: str | None,
    body: str | None,
    pr_repo: str,
    ticket: str,
    keywords: list[str],
) -> bool:
    """Check if title or body contains `<keyword>[:]? <ref>` pointing to ticket."""
    ticket_repo, ticket_num = parse_pr_id(ticket)
    text = (title or "") + "\n" + (body or "")
    if not text.strip() or not keywords:
        return False

    kw_pat = "|".join(re.escape(k) for k in sorted(keywords, key=len, reverse=True))
    ref_pat = (
        r"(?:https?://[^\s/]+/(?P<url_repo>[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+)/issues/(?P<url_num>\d+)"
        r"|(?P<full_repo>[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+)#(?P<full_num>\d+)"
        r"|#(?P<short_num>\d+))"
    )
    pattern = re.compile(
        r"(?i)(?:^|[\s\W]|(?<=[\u4e00-\u9fff]))(?P<kw>" + kw_pat + r")(?::)?\s+" + ref_pat
    )

    for m in pattern.finditer(text):
        if m.group("url_num"):
            repo = m.group("url_repo")
            num = int(m.group("url_num"))
        elif m.group("full_num"):
            repo = m.group("full_repo")
            num = int(m.group("full_num"))
        else:
            repo = pr_repo
            num = int(m.group("short_num"))

        if repo.lower() == ticket_repo.lower() and num == ticket_num:
            return True

    return False


def detect_rework(
    pr: dict,
    ticket_prs: list[dict],
    rework_keywords: list[str],
) -> bool:
    """Detect if PR title or body references an earlier merged PR of the same ticket after a rework keyword."""
    title = pr.get("title") or ""
    body = pr.get("body") or ""
    text = title + "\n" + body
    if not text.strip() or not rework_keywords:
        return False

    pr_repo, _ = parse_pr_id(pr["id"])
    created_at = pr["created_at"]

    kw_pat = "|".join(re.escape(k) for k in sorted(rework_keywords, key=len, reverse=True))
    ref_pat = (
        r"(?:https?://[^\s/]+/(?P<url_repo>[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+)/pull/(?P<url_num>\d+)"
        r"|(?P<full_repo>[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+)#(?P<full_num>\d+)"
        r"|#(?P<short_num>\d+))"
    )
    pattern = re.compile(
        r"(?i)(?:^|[\s\W]|(?<=[\u4e00-\u9fff]))(?P<kw>" + kw_pat + r")(?::)?\s*" + ref_pat
    )

    # Pre-index ticket_prs by lowercase id
    prs_by_id = {p["id"].lower(): p for p in ticket_prs}

    for m in pattern.finditer(text):
        if m.group("url_num"):
            repo = m.group("url_repo")
            num = int(m.group("url_num"))
        elif m.group("full_num"):
            repo = m.group("full_repo")
            num = int(m.group("full_num"))
        else:
            repo = pr_repo
            num = int(m.group("short_num"))

        target_id = f"{repo.lower()}#{num}"
        target_pr = prs_by_id.get(target_id)
        if target_pr and target_pr.get("merged_at"):
            if target_pr["merged_at"] < created_at:
                return True

    return False


VERDICT_LINE_PREFIX_RE = re.compile(r"^\S*審查：")
STRUCTURE_NOTE_MARKERS = ("架構", "結構")

# §2.1 / §2.3: built-in grammar has two patterns; the arch one is picked by role (§3.1)
ARCH_VERDICT_PATTERN = r"^(?P<role>\S*審查)：(?:(?P<model>[^（）\s]+(?: (?!結論：)[^（）\s]+)*)(?:(?:（(?P<note>[^）]*)） ?)| ))?結論：(?P<verdict>[^（]+?)(?:（[^）]*）)?（(?:(?![0-9a-f]{7})(?!head )[^）;；])*head (?P<head>[0-9a-f]{7,40})(?:[；;，,][^）]*)?）"
ARCH_ROLE_PREFIXES = ("架構", "結構", "架構師")
ARCH_ROLE_SUFFIX = "審查"


def is_builtin_grammar(config: dict) -> bool:
    """True when verdict_pattern is exactly the built-in string (§2.4).

    Only then does the whitelist (§4) apply; a custom pattern keeps the v0.7.1 behaviour.
    """
    return config["verdict_pattern"] == DEFAULT_CONFIG["verdict_pattern"]


@dataclass(frozen=True)
class ArchSettings:
    """Resolved review wording (#140): built once per config by arch_settings, then passed down."""

    prefixes: tuple  # arch role prefixes; empty means no architecture dispatch
    suffix: str  # arch role suffix; the role must end with it
    role_re: re.Pattern  # ^(\S*<suffix>)：, the role capture for every line
    arch_re: re.Pattern | None  # compiled arch_verdict_pattern; None when the grammar has none
    markers: tuple  # structure_note_markers; empty disables the structure-note rule


def arch_settings(config: dict) -> ArchSettings:
    """Resolve the architecture wording for one config (#140, §3.2).

    A missing key takes the current built-in value; for a custom grammar that value is "no architecture
    dispatch". Raises config_bad_shape for prefixes without an arch pattern, and bad_pattern when the arch
    pattern does not compile (validate_config already checks both for loaded configs; this covers the rest).
    """
    builtin = is_builtin_grammar(config)
    if "arch_role_prefixes" in config:
        prefixes = tuple(config["arch_role_prefixes"])
    else:
        prefixes = ARCH_ROLE_PREFIXES if builtin else ()
    suffix = config.get("arch_role_suffix", ARCH_ROLE_SUFFIX)
    markers = tuple(config.get("structure_note_markers", STRUCTURE_NOTE_MARKERS))
    if "arch_verdict_pattern" in config:
        pattern = config["arch_verdict_pattern"]
    else:
        pattern = ARCH_VERDICT_PATTERN if builtin else None
    if prefixes and pattern is None:
        raise ToolError("config_bad_shape", "arch_role_prefixes needs arch_verdict_pattern with a custom verdict_pattern")
    try:
        arch_re = re.compile(pattern) if pattern is not None else None
    except re.error as e:
        raise ToolError("bad_pattern", f"cannot compile arch_verdict_pattern: {e}") from e
    role_re = re.compile(r"^(\S*" + re.escape(suffix) + ")：")
    return ArchSettings(prefixes=prefixes, suffix=suffix, role_re=role_re, arch_re=arch_re, markers=markers)


def _is_arch_role_line(line: str, settings: ArchSettings) -> bool:
    """§3.1: role starts with an arch prefix and ends with the arch suffix (not merely contains it)."""
    m = settings.role_re.match(line)
    if m is None or not settings.prefixes:
        return False
    role = m.group(1)
    return role.startswith(settings.prefixes) and role.endswith(settings.suffix)


def evaluate_review_line(line: str, config: dict, *, compiled=None, settings=None) -> dict:
    """Classify one comment first line (§2.5). Reads nothing outside `line` and `config`.

    Keys: parsed, role, model, note, verdict_class, head, counts_as_review, unparsed,
    nonstandard, structure_note, and the internal verdict_raw / unrecognized_verdict.
    `unrecognized_verdict` is only for the score guard (§4); it is never reported as a vector field.
    `settings` is the arch_settings(config) result; callers in a loop pass it in, otherwise it is computed here.
    """
    if settings is None:
        settings = arch_settings(config)
    # §2.1: the arch pattern applies only to an arch role (the prefixes come from config, see arch_settings)
    arch = _is_arch_role_line(line, settings)
    verdict_re = settings.arch_re if arch else (compiled or re.compile(config["verdict_pattern"]))
    result = {
        "parsed": False, "role": None, "model": None, "note": None, "verdict_class": None,
        "head": None, "counts_as_review": False, "unparsed": False, "nonstandard": False,
        "structure_note": False, "verdict_raw": None, "unrecognized_verdict": False,
    }
    m = verdict_re.match(line)
    if m is None:
        result["unparsed"] = VERDICT_LINE_PREFIX_RE.match(line) is not None
        return result
    # the arch pattern may omit the model (§2.3); the general pattern never does
    required = ("role", "verdict", "head") if arch else ("role", "model", "verdict", "head")
    if any(m.group(g) is None for g in required):
        # v0.7.1: a line with a missing required group is skipped silently
        return result

    role = m.group("role")
    model = m.group("model") if "model" in verdict_re.groupindex else None
    if model is None:
        model = ""  # §2.3: an arch line without a model has model "" (not null)
    note = m.group("note") if "note" in verdict_re.groupindex else None
    verdict_raw = m.group("verdict").strip()
    head = m.group("head").lower()
    head_end = m.end("head")
    if verdict_raw in config["pass_verdicts"]:
        v_kind = "pass"
    elif verdict_raw in config["fail_verdicts"]:
        v_kind = "fail"
    else:
        v_kind = "other"
    result.update(parsed=True, role=role, model=model, note=note, head=head,
                  verdict_class=v_kind, verdict_raw=verdict_raw)

    if role not in config["review_roles"]:
        return result
    if note and any(marker in note for marker in settings.markers):
        result.update(structure_note=True)
        return result
    if v_kind == "other" and is_builtin_grammar(config):
        # Countable candidate whose conclusion is not whitelisted: not a usable verdict (§4.1)
        result.update(parsed=False, role=None, model=None, note=None, verdict_class=None,
                      head=None, verdict_raw=None, unparsed=True, unrecognized_verdict=True)
        return result

    result.update(counts_as_review=True)
    if line[head_end : head_end + 1] in ("；", ";", "，", ","):
        result.update(nonstandard=True)
    return result


def extract_verdicts_detailed(
    pr: dict,
    input_prs_override: dict | None,
    config: dict,
) -> dict:
    """Extract review verdicts sequence V and the N37 PR-level counters.

    Returns a dict with:
    - `source`: verdicts_source string
    - `verdicts`: V_list, or None when input explicitly provides verdicts as null
    - `post_merge_verdicts`: review verdicts of a merged PR whose `at` is after `merged_at`
    - `unparsed_verdict_lines`: comment first lines that look like verdict lines
      (`^\\S*審查：`) but give no usable verdict (no pattern match, or conclusion not whitelisted)
    - `structure_note_verdicts`: verdict lines dropped because their `note`
      group mentions architecture/structure (only when the pattern has a `note` group)
    - `unrecognized_verdict_lines`: internal count for the score guard (§4.1); pre-merge only
    """
    pr_id = pr["id"]
    settings = arch_settings(config)  # once per call, not per line (#140 §4)
    unparsed_verdict_lines = 0
    structure_note_verdicts = 0
    nonstandard_verdict_lines = 0
    unrecognized_at = []

    if input_prs_override and pr_id in input_prs_override and "verdicts" in input_prs_override[pr_id]:
        verdicts_source = "input"
        raw_v = input_prs_override[pr_id]["verdicts"]
        if raw_v is None:
            V = None
        else:
            # raw_v is a list of dicts: at, role, model, verdict, head
            V = []
            for idx, item in enumerate(raw_v):
                if item.get("role") in config["review_roles"]:
                    V.append({
                        "at": item["at"],
                        "idx": idx,
                        "role": item["role"],
                        "model": item.get("model"),
                        "verdict": item["verdict"],
                        "head": item["head"].lower(),
                    })
            V.sort(key=lambda x: (x["at"], x["idx"]))
    else:
        verdicts_source = "+".join(s for s in ["comments", "reviews"] if s in config["verdict_sources"])
        V = []
        verdict_re = re.compile(config["verdict_pattern"])

        if "comments" in config["verdict_sources"]:
            for c in pr.get("comments", []):
                r = evaluate_review_line(c.get("first_line") or "", config, compiled=verdict_re, settings=settings)
                if r["unparsed"]:
                    unparsed_verdict_lines += 1
                if r["structure_note"]:
                    structure_note_verdicts += 1
                if r["nonstandard"]:
                    nonstandard_verdict_lines += 1
                if r["unrecognized_verdict"]:
                    unrecognized_at.append(c["created_at"])
                if r["counts_as_review"]:
                    V.append({
                        "at": c["created_at"],
                        "source_order": 0,
                        "id": c["id"],
                        "role": r["role"],
                        "model": r["model"],
                        "verdict": r["verdict_class"],
                        "head": r["head"],
                    })

        if "reviews" in config["verdict_sources"]:
            for r in pr.get("reviews", []):
                st = r.get("state")
                if st == "APPROVED":
                    v_kind = "pass"
                elif st == "CHANGES_REQUESTED":
                    v_kind = "fail"
                else:
                    continue
                role = config["github_review_role"]
                if role in config["review_roles"]:
                    V.append({
                        "at": r["submitted_at"],
                        "source_order": 1,
                        "id": r["id"],
                        "role": role,
                        "model": None,
                        "verdict": v_kind,
                        "head": r["commit_id"].lower(),
                    })

        V.sort(key=lambda x: (x["at"], x["source_order"], x["id"]))

    # N37 decision 3: only verdicts at or before merged_at count; later ones are separate.
    post_merge_verdicts = 0
    merged_at = pr.get("merged_at")
    # §4.1: the guard counts only pre-merge unrecognized lines (all of them when not merged)
    if merged_at is None:
        unrecognized_verdict_lines = len(unrecognized_at)
    else:
        unrecognized_verdict_lines = sum(1 for at in unrecognized_at if at <= merged_at)
    if V and merged_at is not None:
        kept = [v for v in V if v["at"] <= merged_at]
        post_merge_verdicts = len(V) - len(kept)
        V = kept

    return {
        "source": verdicts_source,
        "verdicts": V,
        "post_merge_verdicts": post_merge_verdicts,
        "structure_note_verdicts": structure_note_verdicts,
        "unparsed_verdict_lines": unparsed_verdict_lines,
        "nonstandard_verdict_lines": nonstandard_verdict_lines,
        "unrecognized_verdict_lines": unrecognized_verdict_lines,
    }
