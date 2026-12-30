"""Scope contracts for the arch delta collector and weekly table."""
import copy

import pytest

from mcqweekly.arch_scope import classify
from mcqreport.table import build_table, render_md, _arch_index
from qmetrics.code_quality import combine
from test_code_quality import CONSTANTS, _pr
from test_arch_delta_targets import setup_case


def file(path, status='modified', **extra):
    return {'filename': path, 'status': status, **extra}


def ticket(*scopes):
    return combine([{**_pr(legacy=0, arch=0), 'scope': scope} for scope in scopes], CONSTANTS)


def test_c1_zero_and_rebase():
    result = combine([{**_pr(legacy=0, arch=0), 'status': 'rebase_unchecked', 'scope': 'in'}], CONSTANTS)
    assert result['code_quality']['delta'] == 0
    assert result['flags'] == ['rebase_unchecked']


def test_c2_out_preserves_score():
    assert classify([file('docs/a.md'), file('tests/test_a.py')], [{'src': 'src'}], True) == 'out'
    result = ticket('out')
    assert result['flags'] == ['out_of_scope']
    assert result['code_quality'] == ticket('in')['code_quality']


@pytest.mark.parametrize('entry', [file('lib/a.py'), file('src/a.py', 'removed'),
    file('src/a.py', 'renamed', previous_filename='docs/a.py'),
    file('docs/a.py', 'renamed', previous_filename='src/a.py')])
def test_c3_paths(entry):
    assert classify([entry], [{'src': 'src'}, {'src': 'lib'}], True) == 'in'


@pytest.mark.parametrize('scopes,expected', [(('in','out'), None), (('in','unknown'), None),
                                               (('out','unknown'), 'scope_unknown')])
def test_c3_priority(scopes, expected):
    flags = ticket(*scopes).get('flags', [])
    assert flags == ([] if expected is None else [expected])


@pytest.mark.parametrize('files,points,complete', [(None,[{'src':'src'}],True),
    ([file('docs/a')] * 300,[{'src':'src'}],True),
    ([file('docs/a', 'renamed')],[{'src':'src'}],True),
    ([file('docs/a')],[{}],True), ([file('docs/a')],[{'src':'src'}],False)])
def test_c4_unknown(files, points, complete):
    assert classify(files, points, complete) == 'unknown'
    assert ticket('unknown')['flags'] == ['scope_unknown']


def test_c4_null_no_flag():
    result = combine([_pr(legacy=None, arch=None, legacy_reason='no_artifact', arch_reason='no_artifact')], CONSTANTS)
    assert result['code_quality'] is None and 'flags' not in result


def test_c5_table_note():
    window = {'from': '2026-01-01T00:00:00Z', 'to': '2026-01-08T00:00:00Z'}
    reports = [{'ticket': t, 'metrics': {'prs_merged': n}} for t,n in
               [('z/repo#1', 1), ('a/repo#1', 1), ('a/repo#2', 1), ('b/repo#1', None)]]
    arch = {'kind':'mcq-task-arch-delta', 'schema_version':1, 'window':window, 'formula':{},
            'qmetrics':{}, 'summary':{}, 'tickets':[]}
    table = build_table(reports, window, arch_delta=arch)
    before = copy.deepcopy(table)
    md = render_md(table)
    assert '沒有程式碼分數的 repo：a/repo、z/repo' in md
    assert table == before
    assert '沒有程式碼分數的 repo' not in render_md(build_table(reports, window))
    table['rows'][0]['code_quality'] = {'delta':0, 'arch_status':'ok'}
    assert '沒有程式碼分數的 repo：z/repo' in render_md(table)


def test_c6_multitarget_src_failure(tmp_path, monkeypatch):
    def change(points):
        points[100].update(arch=None, counts=None, ratios=None, parse_failures=[{'file':'src/bad.py', 'scope':'src'}])
    code, result, _ = setup_case(tmp_path, monkeypatch, change=change)
    assert code == 0 and result['prs'][0]['status'] == 'src_failures'


def test_collector_in_and_out(tmp_path, monkeypatch):
    from mcqweekly.collect_arch_delta import _Engine
    from test_collect_arch_delta import BASE, MERGE, REPO, _commit, _formula, _out, _run, _targets_case
    from test_arch_delta_targets import point, DATE
    for i, (path, expected) in enumerate([('src/a.py', None), ('docs/a.md', 'out_of_scope')]):
        folder = tmp_path / str(i)
        folder.mkdir()
        merge = _commit(MERGE, [BASE])
        merge['files'] = [file(path)]
        work, fake = _targets_case(folder, [('src', BASE, 2, 80., DATE), ('src', MERGE, 2, 80., DATE)],
                                   commits=[merge])
        monkeypatch.setattr(_Engine, '_point', lambda self, repo, item, sha: {**point(), 'src':'src'})
        assert _run(work, fake, _formula(folder)) == 0
        result = _out(work)['tickets'][0]
        assert result['code_quality']['delta'] == 0
        assert result.get('flags', []) == ([] if expected is None else [expected])


def test_c6_shape_and_transient(tmp_path, monkeypatch):
    from mcqweekly._artifacts import ArtifactFail
    for name, change, status in [
        ('shape', lambda p: p[100].update(arch=None), 'no_artifact'),
        ('fetch', lambda p: p.update({100: ArtifactFail('api', 'gh_failed')}), 'fetch_failed'),
    ]:
        folder = tmp_path / name
        folder.mkdir()
        code, result, _ = setup_case(folder, monkeypatch, change=change)
        assert code == 3 and result['prs'][0]['status'] == status


def test_c6_index_accepts_flags():
    from test_table_arch_examples import _arch
    arch = _arch()
    item = next(item for item in arch['tickets'] if item['code_quality'] is not None)
    item['flags'] = ['out_of_scope', 'scope_unknown']
    assert _arch_index(arch)[item['ticket']]['flags'] == item['flags']
