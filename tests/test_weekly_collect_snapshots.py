"""collect writes the snapshot that collect-arch-delta reads (#191): end to end, not a hand-made snapshots/ directory.

Every case runs `collect` first and never creates snapshots/ by hand. Synthetic only: the fake gh from test_weekly_collect,
a fake gh for collect-arch-delta (no PRs, so it makes no call), and fixed artifacts for acme/alpha.
"""

import json
import os
import stat

from mcqweekly.cli import main
from mcqweekly.run import load_valid_snapshot
from mcqweekly.shared import snapshot_name
from test_collect_arch_delta import FORMULA
from test_weekly_collect import FakeGh, R1, artifact_row, artifact_zip, collect, snapshot_for, task_name
from weekly_helpers import FROM, TO

TICKET = f"{R1}#1"
SNAP = f"snapshots/{snapshot_name(TICKET)}.json"


class ArchGh:
    """collect-arch-delta runner: answers only the rate-limit probe. The snapshot has no PRs, so nothing else is asked."""

    def __init__(self):
        self.calls: list[list[str]] = []

    def __call__(self, argv):
        self.calls.append(list(argv))
        return json.dumps({"resources": {"core": {"remaining": 5000, "reset": 100}}}), "", 0

    def run_bytes(self, argv):
        self.calls.append(list(argv))
        return b"", "unexpected", 1


def _formula(tmp_path):
    path = tmp_path / "formula.json"
    path.write_text(json.dumps(FORMULA), encoding="utf-8")
    return path


def _arch(tmp_path, gh=None):
    argv = ["collect-arch-delta", "--work", str(tmp_path / "w"), "--formula", str(_formula(tmp_path)), "--min-interval", "0"]
    return main(argv, runner=gh if gh is not None else ArchGh())


def _collect_one(tmp_path, *, zip_id=300, gh=None):
    gh = gh or FakeGh(listing={R1: [[artifact_row(zip_id, task_name(R1, 1))]]}, zips={zip_id: artifact_zip(R1, 1)})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 0
    return gh


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def test_collect_then_collect_arch_delta_reads_back_without_manual_snapshots(tmp_path):
    _collect_one(tmp_path)
    assert (tmp_path / "w" / SNAP).is_file()  # written by collect, not by the test
    arch = ArchGh()
    assert _arch(tmp_path, arch) == 0
    assert (tmp_path / "w" / "runs" / "001" / "arch-delta.json").is_file()
    assert not any("commits" in " ".join(c) or "pulls" in " ".join(c) for c in arch.calls)  # no merged PR, no PR call


def test_snapshot_file_and_directory_are_private_and_read_back_as_valid(tmp_path):
    _collect_one(tmp_path)
    path = tmp_path / "w" / SNAP
    assert _mode(path) == 0o600
    assert _mode(tmp_path / "w" / "snapshots") == 0o700
    assert load_valid_snapshot(path, TICKET) == snapshot_for(TICKET)


def test_offline_replay_writes_the_snapshot_again(tmp_path):
    _collect_one(tmp_path)
    os.remove(tmp_path / "w" / SNAP)
    argv = ["collect", "--repos", str(tmp_path / "repos.json"), "--from", FROM, "--to", TO,
            "--work", str(tmp_path / "w"), "--min-interval", "0", "--offline", "--no-missing-check"]
    offline = FakeGh()
    assert main(argv, runner=offline) == 0
    assert offline.calls == [] and offline.byte_calls == []
    assert load_valid_snapshot(tmp_path / "w" / SNAP, TICKET) == snapshot_for(TICKET)


def test_cache_hit_rerun_writes_the_snapshot_without_download(tmp_path):
    gh = _collect_one(tmp_path)
    os.remove(tmp_path / "w" / SNAP)
    rerun = FakeGh(listing={R1: [[artifact_row(300, task_name(R1, 1))]]})  # zips empty: a download would fail
    assert collect(tmp_path, rerun, extra=["--no-missing-check"]) == 0
    assert rerun.byte_calls == []
    assert load_valid_snapshot(tmp_path / "w" / SNAP, TICKET) == snapshot_for(TICKET)
    assert gh.byte_calls  # the first run did download


def test_rerun_overwrites_an_existing_snapshot_without_error(tmp_path):
    _collect_one(tmp_path)
    (tmp_path / "w" / SNAP).write_text("garbage", encoding="utf-8")
    rerun = FakeGh(listing={R1: [[artifact_row(300, task_name(R1, 1))]]})
    assert collect(tmp_path, rerun, extra=["--no-missing-check"]) == 0
    assert load_valid_snapshot(tmp_path / "w" / SNAP, TICKET) == snapshot_for(TICKET)
    assert _mode(tmp_path / "w" / SNAP) == 0o600


def test_snapshot_path_that_is_a_symlink_fails_the_ticket_as_write(tmp_path):
    target = tmp_path / "elsewhere.json"
    target.write_text("{}", encoding="utf-8")
    (tmp_path / "w" / "snapshots").mkdir(parents=True)
    os.symlink(target, tmp_path / "w" / SNAP)
    gh = FakeGh(listing={R1: [[artifact_row(300, task_name(R1, 1))]]}, zips={300: artifact_zip(R1, 1)})
    assert collect(tmp_path, gh, extra=["--no-missing-check"]) == 3
    table = json.loads((tmp_path / "w" / "runs" / "001" / "table.json").read_text(encoding="utf-8"))
    assert table["failed_tickets"] == [{"ticket": TICKET, "stage": "write", "code": "unsafe_path"}]
    # the refusal is a per-ticket write failure: no row, and nothing written or renamed over the link
    assert table["rows"] == []
    assert os.path.islink(tmp_path / "w" / SNAP)  # a publish (os.replace) would have replaced the link with a file
    assert target.read_text(encoding="utf-8") == "{}"  # the link target was not written through
    assert load_valid_snapshot(tmp_path / "w" / SNAP, TICKET) is None


def test_invalid_snapshot_file_is_still_absent_for_collect_arch_delta(tmp_path, capsys):
    _collect_one(tmp_path)
    bad = json.loads((tmp_path / "w" / SNAP).read_text(encoding="utf-8"))
    bad["kind"] = "taskquality-report"  # wrong kind: load_valid_snapshot must still say 'absent'
    (tmp_path / "w" / SNAP).write_text(json.dumps(bad), encoding="utf-8")
    assert _arch(tmp_path) == 2
    assert "no_snapshot" in capsys.readouterr().err


def test_wrong_ticket_snapshot_file_is_still_absent_for_collect_arch_delta(tmp_path, capsys):
    _collect_one(tmp_path)
    bad = json.loads((tmp_path / "w" / SNAP).read_text(encoding="utf-8"))
    bad["ticket"] = f"{R1}#2"
    (tmp_path / "w" / SNAP).write_text(json.dumps(bad), encoding="utf-8")
    assert _arch(tmp_path) == 2
    assert "no_snapshot" in capsys.readouterr().err
