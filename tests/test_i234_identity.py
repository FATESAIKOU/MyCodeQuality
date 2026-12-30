"""Identity contracts for the weekly table and arch collector (all fixtures synthetic)."""
import copy
import json
from pathlib import Path

import pytest

from mcqreport.table import build_table, render_md
from test_n10b_weekly_table import _pr, _report, BASE, WINDOW
from test_collect_arch_delta import (
    BASE as ARCH_BASE, MERGE, REPO, FakeGh, _commit, _formula, _out, _pr as snapshot_pr,
    _rebase_case, _run, _single_pr_work, _work, sha,
)


def report(prs):
    return _report('acme/widgets#1', prs)


def merged(identity):
    p = _pr(7, merged_at=BASE)
    p['pr'] = identity
    return p


def table(r):
    return build_table([r], WINDOW)


def test_c1_report_order_and_states():
    prs = [merged('Acme/widgets#8'), merged('acme/widgets#7'), _pr(9, state='open'), _pr(10, state='closed_unmerged')]
    assert table(report(prs))['rows'][0]['merged_prs'] == ['Acme/widgets#8', 'acme/widgets#7']


def test_c2_empty_and_unmerged():
    for prs in ([], [_pr(9, state='open'), _pr(10, state='closed_unmerged')]):
        assert table(report(prs))['rows'][0]['merged_prs'] == []


def test_c3_same_number_different_repos():
    assert table(report([merged('acme/widgets#7'), merged('acme/gadgets#7')]))['rows'][0]['merged_prs'] == ['acme/widgets#7', 'acme/gadgets#7']


@pytest.mark.parametrize('case', ['missing_prs', 'not_list', 'missing_id', 'null_id', 'empty', 'short', 'repo_only', 'leading_zero', 'space', 'duplicate', 'state_missing', 'state_null', 'state_case', 'state_number', 'count_missing', 'count_null', 'count_bool', 'count_mismatch'])
def test_c4_omission_preserves_other_values(case):
    r = report([merged('acme/widgets#7')])
    p = r['prs'][0]
    if case == 'missing_prs': del r['prs']
    elif case == 'not_list': r['prs'] = None
    elif case == 'missing_id': del p['pr']
    elif case == 'null_id': p['pr'] = None
    elif case in ('empty', 'short', 'repo_only', 'leading_zero', 'space'):
        p['pr'] = {'empty':'', 'short':'#7', 'repo_only':'widgets#7', 'leading_zero':'acme/widgets#007', 'space':'acme/my repo#7'}[case]
    elif case == 'duplicate':
        r['prs'].append(merged('ACME/WIDGETS#7')); r['metrics']['prs_merged'] = 2
    elif case.startswith('state_'):
        if case == 'state_missing': del p['state']
        else: p['state'] = {'state_null':None, 'state_case':'Merged', 'state_number':7}[case]
        r['metrics']['prs_merged'] = 0
    elif case == 'count_missing': del r['metrics']['prs_merged']
    elif case == 'count_null': r['metrics']['prs_merged'] = None
    elif case == 'count_bool': r['metrics']['prs_merged'] = True
    elif case == 'count_mismatch': r['metrics']['prs_merged'] = 2
    result = table(r)
    assert 'merged_prs' not in result['rows'][0]
    # A legacy row is computed by the same path, with only the new helper disabled.
    from unittest.mock import patch
    with patch('mcqreport.table._merged_prs', return_value=None):
        assert result == table(r)


def test_c5_old_example_output_and_md(built_examples):
    current = json.loads(built_examples['big']['files']['table.json'])
    old = json.loads((Path(__file__).parent / 'fixtures/i234/table-before.json').read_text())
    assert current['schema_version'] == 2
    assert any('merged_prs' in r for r in current['rows'])
    for row in current['rows']: row.pop('merged_prs', None)
    current.pop('tool_version'); old.pop('tool_version')
    assert current == old
    assert built_examples['big']['files']['table.md'] == (Path(__file__).parent.parent / 'docs/examples/weekly-table/table.md').read_bytes()


@pytest.fixture(scope='module')
def built_examples(tmp_path_factory):
    from weekly_table_examples import build_examples
    return build_examples(tmp_path_factory.mktemp('i234'))


@pytest.mark.parametrize('mode,expected,rc', [('ok','ok',0), ('rebase','rebase_merged',0), ('failure','fetch_failed',3)])
def test_c6_ids_for_all_statuses(tmp_path, mode, expected, rc):
    if mode == 'ok':
        work, fake = _single_pr_work(tmp_path)
    else:
        commits, pr_commits = _rebase_case(2)
        kw = {'fail_shas':[commits[1]['sha']]} if mode == 'failure' else {}
        work, fake = _work(tmp_path, prs=[snapshot_pr(11, MERGE)], points={ARCH_BASE:(2,80.0), MERGE:(1,84.0)}, commits=commits, pr_commits=pr_commits, **kw)
    assert _run(work, fake, _formula(tmp_path)) == rc
    prs = _out(work)['tickets'][0]['prs']
    assert len(prs) == 1
    assert (prs[0]['id'], prs[0]['pr'], prs[0]['status']) == (f'{REPO}#11', 11, expected)


def test_c7_cross_repo_same_number(tmp_path):
    a = snapshot_pr(7, MERGE); b = copy.deepcopy(a); b['id'] = 'acme/beta#7'
    work, fake = _work(tmp_path, prs=[a,b], points={})
    assert _run(work, fake, _formula(tmp_path)) == 3
    prs = _out(work)['tickets'][0]['prs']
    assert len(prs) == 2
    assert [(p['id'],p['pr']) for p in prs] == [('acme/alpha#7',7), ('acme/beta#7',7)]


@pytest.mark.parametrize('number,valid', [('007',False),('0',False),('1234567890',False),('123456789',True)])
def test_c12_legacy_ids(tmp_path, number, valid):
    p = snapshot_pr(7, MERGE); p['id'] = 'acme/alpha#'+number
    work, fake = _work(tmp_path, prs=[p], points={})
    assert _run(work, fake, _formula(tmp_path)) == 3
    prs = _out(work)['tickets'][0]['prs']
    assert len(prs) == 1
    assert prs[0].get('id') == (p['id'] if valid else None)
    row = table(report([merged(p['id'])]))['rows'][0]
    assert row.get('merged_prs') == ([p['id']] if valid else None)


def test_c13_duplicate_snapshot_after_report(tmp_path):
    p = snapshot_pr(11, MERGE)
    work, fake = _work(tmp_path, prs=[p,copy.deepcopy(p)], points={}, report_prs=[{'pr':p['id'],'state':'merged'}])
    assert _run(work, fake, _formula(tmp_path)) == 3
    prs = _out(work)['tickets'][0]['prs']
    assert len(prs) == 2
    assert [x['id'] for x in prs] == [p['id'], p['id']]
    assert table(report([merged(p['id'])]))['rows'][0]['merged_prs'] == [p['id']]


def test_c14_offline_missing_cache(tmp_path):
    work, fake = _single_pr_work(tmp_path)
    assert _run(work, fake, _formula(tmp_path)) == 0
    import shutil
    shutil.rmtree(work / 'arch-delta-cache')
    silent = FakeGh()
    assert _run(work, silent, _formula(tmp_path), '--offline') == 3
    assert silent.calls == []
    prs = _out(work)['tickets'][0]['prs']
    assert len(prs) == 1
    assert (prs[0]['status'], prs[0]['id']) == ('fetch_failed', 'acme/alpha#11')


def test_c8_baseline_arch_output_and_calls(tmp_path):
    baseline = json.loads((Path(__file__).parent / 'fixtures/i234/arch-before.json').read_text())
    work, fake = _single_pr_work(tmp_path)
    assert _run(work, fake, _formula(tmp_path)) == baseline['exit'] == 0
    arch = _out(work)
    assert arch['schema_version'] == 1
    prs = arch['tickets'][0]['prs']
    assert len(prs) == 1 and prs[0].pop('id') == 'acme/alpha#11'
    assert arch['tickets'][0].pop('flags') == ['scope_unknown']
    assert arch == baseline['arch']
    assert fake.calls == baseline['calls']


def test_c10_old_and_new_tables_accepted(tmp_path):
    from mcqreport.arch_weekly import load_task_table, _render_task_table_section
    from mcqreport.compare import compare_tables
    new = table(report([merged('acme/widgets#7')]))
    old = copy.deepcopy(new)
    old['rows'][0].pop('merged_prs')
    paths = [tmp_path/'old.json', tmp_path/'new.json']
    for p, data in zip(paths, (old,new)): p.write_text(json.dumps(data))
    left, right = [load_task_table(str(p)) for p in paths]
    assert compare_tables(left, left) == compare_tables(left, right)
    assert _render_task_table_section(left, WINDOW) == _render_task_table_section(right, WINDOW)


def test_c11_old_and_new_arch_accepted(tmp_path, capsys):
    from mcqreport import cli
    from test_skill_effect_cli import _work as skill_work, _argv
    from test_table_arch_examples import _reports, _arch, WINDOW as example_window
    new = _arch(); old = copy.deepcopy(new)
    for ticket in old['tickets']:
        for pr in ticket['prs']: pr.pop('id', None)
    assert any('id' in pr for t in new['tickets'] for pr in t['prs'])
    assert build_table(_reports(), example_window, arch_delta=old) == build_table(_reports(), example_window, arch_delta=new)
    work = skill_work(tmp_path)
    example = Path(__file__).parent.parent / 'docs/examples/skill-effect/arch-delta.json'
    old_skill = json.loads(example.read_text()); new_skill = copy.deepcopy(old_skill)
    for ticket in new_skill['tickets']:
        for pr in ticket['prs']: pr['id'] = ticket['ticket'].split('#')[0] + '#' + str(pr['pr'])
    outputs = []
    for arch in (old_skill,new_skill):
        path = work / 'arch.json'; path.write_text(json.dumps(arch))
        assert cli.main(_argv(work, **{'arch-delta':str(path)})) == 0, capsys.readouterr().err
        outputs.append((work/'skill-effect.json').read_bytes())
    assert outputs[0] == outputs[1]


def _collect_fixture(tmp_path, cross_repo=False):
    from test_weekly_collect import (FakeGh as CollectGh, collect, artifact_row, task_name, artifact_zip,
                                     listed_ok, issue_row, CLOSED)
    p = snapshot_pr(7, MERGE); p['body'] = 'Closes #10'
    prs = [p]
    if cross_repo:
        other = copy.deepcopy(p); other['id'] = 'acme/beta#7'; other['body'] = 'Closes acme/alpha#10'
        prs.append(other)
    snap = {'kind':'taskquality-snapshot', 'schema_version':1, 'ticket':'acme/alpha#10', 'prs':prs}
    empty = {'kind':'taskquality-snapshot', 'schema_version':1, 'ticket':'acme/alpha#20', 'prs':[]}
    gh = CollectGh(listing={REPO:listed_ok(artifact_row(1,task_name(REPO,10)), artifact_row(2,task_name(REPO,20)))},
                   zips={1:artifact_zip(REPO,10,snapshot=snap), 2:artifact_zip(REPO,20,snapshot=empty)},
                   issues={REPO:[issue_row(10,CLOSED),issue_row(20,CLOSED)]})
    assert collect(tmp_path, gh) == 0
    return tmp_path/'w', collect, CollectGh


def test_c9_same_run_cross_repo_and_empty(tmp_path):
    work, _, _ = _collect_fixture(tmp_path, cross_repo=True)
    fake = FakeGh()
    assert _run(work, fake, _formula(tmp_path)) == 3
    from mcqreport.cli import main as report_main
    run = work/'runs/001'
    arch = _out(work)
    win = json.loads((run/'run.json').read_text())['window']
    out = tmp_path/'table.json'
    assert report_main(['table', '--reports', str(run/'reports'), '--from', win['from'], '--to', win['to'],
                        '--arch-delta', str(run/'arch-delta.json'), '--out', str(out)]) == 0
    result = json.loads(out.read_text())
    rows = {r['ticket']:r for r in result['rows']}
    assert rows['acme/alpha#10']['merged_prs'] == ['acme/alpha#7','acme/beta#7']
    assert rows['acme/alpha#20']['merged_prs'] == []
    by_ticket = {t['ticket']:t for t in arch['tickets']}
    assert len(by_ticket['acme/alpha#10']['prs']) == 2
    for ticket, row in rows.items():
        prs = by_ticket[ticket]['prs']
        assert all('id' in p for p in prs)
        assert {p['id'] for p in prs} == set(row['merged_prs'])


def test_c15_offline_backfill_preserves_old_run(tmp_path):
    from test_collect_arch_delta import _commit as commit, _work as arch_work
    from mcqreport.common import read_json_file
    from mcqreport.cli import main as report_main
    work, collect, CollectGh = _collect_fixture(tmp_path)
    scratch = tmp_path/'arch'; scratch.mkdir()
    _, fake = arch_work(scratch, prs=[snapshot_pr(7, MERGE)], points={ARCH_BASE:(2,80.0), MERGE:(1,84.0)},
                        commits=[commit(MERGE,[ARCH_BASE]),commit(ARCH_BASE,[sha('older')])],
                        pr_commits={(REPO,7):[commit(sha('c1'),[ARCH_BASE])]})
    formula = _formula(tmp_path)
    assert _run(work,fake,formula) == 0
    run1 = work/'runs/001'
    window = json.loads((run1/'run.json').read_text())['window']
    def synthesize(run, output):
        return report_main(['table','--reports',str(run/'reports'),'--from',window['from'],'--to',window['to'],
                            '--arch-delta',str(run/'arch-delta.json'),'--out',str(output),'--md',str(output.with_suffix('.md'))])
    old_table = tmp_path/'old.json'
    assert synthesize(run1,old_table) == 0
    old_arch = json.loads((run1/'arch-delta.json').read_text())
    old_files = {str(p.relative_to(run1)):p.read_bytes() for p in run1.rglob('*') if p.is_file()}
    silent = CollectGh()
    assert collect(tmp_path,silent,extra=['--offline']) == 0
    assert silent.calls == [] and silent.byte_calls == []
    silent_arch = FakeGh()
    assert _run(work,silent_arch,formula,'--offline') == 0
    assert silent_arch.calls == []
    run2 = work/'runs/002'
    assert json.loads((work/'out.json').read_text())['current'] == 'runs/002'
    assert old_files == {str(p.relative_to(run1)):p.read_bytes() for p in run1.rglob('*') if p.is_file()}
    new_table = tmp_path/'new.json'
    assert synthesize(run2,new_table) == 0
    a,b = json.loads(old_table.read_text()),json.loads(new_table.read_text())
    assert any(r.get('merged_prs') and r.get('code_quality') is not None for r in b['rows'])
    for data in (a,b):
        data.pop('tool_version')
        for row in data['rows']: row.pop('merged_prs',None)
    assert a == b
    new_arch = json.loads((run2/'arch-delta.json').read_text())
    for data in (old_arch,new_arch):
        for t in data['tickets']:
            for p in t['prs']: p.pop('id',None)
    assert old_arch == new_arch
