"""C-2..C-7 of docs/design-notes/140-parametrize-conventions.md: gate --allow-label."""
import json

import pytest

from qmetrics import cli

OK = "quality:arch-ok"


def rep(c=0, d=0):
    return {"counts": {"crossing_1000": c, "ast_dup": d, "crossing_50": 3}}


def run(tmp_path, capsys, report=None, event="pull_request", labels=None, allow=None):
    f = tmp_path / "q.json"
    f.write_text(json.dumps(report if report is not None else rep()))
    argv = ["gate", "--file", str(f), "--event", event]
    if labels is not None:
        argv += ["--labels-json", json.dumps(labels)]
    for a in allow or []:
        argv.append(f"--allow-label={a}")
    rc = cli.main(argv)
    out = capsys.readouterr()
    return rc, out.out, out.err


# C-2: without the flag, the default label behaves exactly as before.
def test_c2_default_message_is_unchanged(tmp_path, capsys):
    rc, out, err = run(tmp_path, capsys, rep(c=1), labels=[OK])
    assert (rc, err) == (0, "")
    assert out == "notice: count above 0: crossing_1000=1; allowed by label quality:arch-ok\n"


def test_c2_default_fail_message_is_unchanged(tmp_path, capsys):
    rc, out, _ = run(tmp_path, capsys, rep(c=1), labels=[])
    assert rc == 1
    assert out == ("gate: FAIL count above 0: crossing_1000=1; "
                   "an architect may allow it with label quality:arch-ok\n")


# C-3: a custom label allows; the default label no longer does once the flag is given.
def test_c3_custom_label_allows(tmp_path, capsys):
    rc, out, _ = run(tmp_path, capsys, rep(c=1), labels=["team:ok"], allow=["team:ok"])
    assert rc == 0
    assert out == "notice: count above 0: crossing_1000=1; allowed by label team:ok\n"


def test_c3_default_label_does_not_allow_when_flag_given(tmp_path, capsys):
    rc, out, _ = run(tmp_path, capsys, rep(c=1), labels=[OK], allow=["team:ok"])
    assert rc == 1
    assert "an architect may allow it with label team:ok" in out


# C-4: repeatable; first in the given order wins; FAIL lists all labels in order.
def test_c4_second_label_allows(tmp_path, capsys):
    rc, out, _ = run(tmp_path, capsys, rep(c=1), labels=["B"], allow=["A", "B"])
    assert rc == 0 and out.endswith("allowed by label B\n")


def test_c4_both_present_uses_first_in_given_order(tmp_path, capsys):
    rc, out, _ = run(tmp_path, capsys, rep(c=1), labels=["B", "A"], allow=["A", "B"])
    assert rc == 0 and out.endswith("allowed by label A\n")


def test_c4_fail_message_lists_all_labels(tmp_path, capsys):
    rc, out, _ = run(tmp_path, capsys, rep(c=1), labels=[], allow=["A", "B"])
    assert rc == 1
    assert out.endswith("an architect may allow it with one of the labels: A, B\n")


# C-5: exact match only, for custom labels too.
@pytest.mark.parametrize("label", ["Team:OK", "team:ok2", "team:o", "xteam:ok", "team:ok ", "ok"])
def test_c5_near_labels_do_not_allow(tmp_path, capsys, label):
    rc, _, _ = run(tmp_path, capsys, rep(c=1), labels=[label], allow=["team:ok"])
    assert rc == 1


# C-6: blank allow label is a tool error on every event, before the event check.
@pytest.mark.parametrize("bad", ["", "   ", "\t"])
@pytest.mark.parametrize("event", ["pull_request", "push"])
def test_c6_blank_allow_label_is_bad_arguments(tmp_path, capsys, bad, event):
    rc, out, err = run(tmp_path, capsys, rep(), event=event, allow=[bad])
    assert rc == 2
    assert out == ""
    assert err == "qmetrics: error bad_arguments: --allow-label must be a non-empty string\n"


# C-6a: a label beginning with '-' works in the =form.
def test_c6a_leading_dash_label_with_equals_form(tmp_path, capsys):
    rc, out, _ = run(tmp_path, capsys, rep(c=1), labels=["-x"], allow=["-x"])
    assert rc == 0 and out.endswith("allowed by label -x\n")


# C-7: decide reads no environment and no network; same input gives same output.
def test_c7_decide_is_deterministic_and_pure(tmp_path, monkeypatch):
    from qmetrics import gate

    f = tmp_path / "q.json"
    f.write_text(json.dumps(rep(c=1)))

    def boom(*a, **k):
        raise AssertionError("decide must not touch environment or network")

    monkeypatch.setattr("os.environ", {})
    monkeypatch.setattr("socket.socket", boom)
    a = gate.decide(str(f), "pull_request", "[]", allow_labels=["team:ok"])
    b = gate.decide(str(f), "pull_request", "[]", allow_labels=["team:ok"])
    assert a == b == (1, ["gate: FAIL count above 0: crossing_1000=1; "
                          "an architect may allow it with label team:ok"])


# A label with a leading space is valid (non-blank after trim) and matches by the original string.
def test_leading_space_label_matches_original_string_only(tmp_path, capsys):
    rc, out, err = run(tmp_path, capsys, rep(c=1), labels=["a"], allow=[" a"])
    assert (rc, err) == (1, "")
    assert out == ("gate: FAIL count above 0: crossing_1000=1; "
                   "an architect may allow it with label  a\n")


def test_leading_space_label_passes_when_the_same_string_is_present(tmp_path, capsys):
    rc, out, err = run(tmp_path, capsys, rep(c=1), labels=[" a"], allow=[" a"])
    assert (rc, err) == (0, "")
    assert out == "notice: count above 0: crossing_1000=1; allowed by label  a\n"
