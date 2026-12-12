import importlib.util
import shutil
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / 'scripts' / 'check_benchmark.py'
SALAS_V6 = Path(__file__).parents[1] / 'files' / 'models' / 'salas_v6'

spec = importlib.util.spec_from_file_location('check_benchmark', SCRIPT)
check_benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_benchmark)


def _serial_model(tmp_path):
    """A copy of the tRIBS 6 salas model set to run on one process, with no reference output yet."""
    model_dir = tmp_path / 'model'
    shutil.copytree(SALAS_V6, model_dir)
    in_file = model_dir / 'salas.in'
    lines = in_file.read_text().splitlines()
    lines[next(i for i, line in enumerate(lines) if line.startswith('PARALLELMODE:')) + 1] = '0'
    in_file.write_text('\n'.join(lines) + '\n')
    return model_dir


def test_read_cards_takes_the_line_after_the_card_and_leaves_an_empty_card_blank(tmp_path):
    in_file = tmp_path / 'model.in'
    in_file.write_text(
        '## comment\nRUNTIME:   Simulation length\n12\n\nGRAPHFILE:  Reach file\n\nPARALLELMODE:  Mode\n1\n'
    )

    cards = check_benchmark.read_cards(in_file)

    assert cards == {'RUNTIME': '12', 'GRAPHFILE': '', 'PARALLELMODE': '1'}


def test_process_count_is_one_for_a_serial_model(tmp_path):
    assert check_benchmark.process_count({'PARALLELMODE': '0'}, tmp_path) == 1


def test_process_count_of_a_parallel_model_comes_from_the_partition_file_name(tmp_path):
    (tmp_path / 'salas_SF_2nodes.reach').write_text('')
    (tmp_path / 'salas_reach').write_text('')

    assert check_benchmark.process_count({'PARALLELMODE': '1'}, tmp_path) == 2


def test_process_count_of_a_parallel_model_without_a_partition_file_is_an_error(tmp_path):
    with pytest.raises(check_benchmark.BenchmarkError, match='pass --np'):
        check_benchmark.process_count({'PARALLELMODE': '1'}, tmp_path)


def test_stage_copies_the_inputs_and_leaves_the_reference_output_out(tmp_path):
    model_dir, work_dir = tmp_path / 'model', tmp_path / 'work'
    (model_dir / 'Input').mkdir(parents=True)
    (model_dir / 'Output' / 'voronoi').mkdir(parents=True)
    (model_dir / 'model.in').write_text('in')
    (model_dir / 'Input' / 'mesh.points').write_text('points')
    (model_dir / 'Output' / 'voronoi' / 'model_Outlet.qout').write_text('reference')
    work_dir.mkdir()

    check_benchmark.stage(model_dir, work_dir, model_dir / 'Output' / 'voronoi')

    staged = sorted(str(f.relative_to(work_dir)) for f in work_dir.rglob('*'))
    assert staged == ['Input', 'Input/mesh.points', 'Output', 'Output/voronoi', 'model.in']


def test_compare_reports_only_the_compared_files_that_differ_or_are_missing(tmp_path):
    reference, result = tmp_path / 'reference', tmp_path / 'result'
    reference.mkdir()
    result.mkdir()
    for name, text in (('a_Outlet.qout', 'T,Q\n1,2\n2,3\n'), ('a0012_00.mrf', 'T\n1\n'), ('a1.pixel', 'x\n'),
                       ('a.0006_00d', 'not compared\n')):
        (reference / name).write_text(text)
    (result / 'a_Outlet.qout').write_text('T,Q\n1,2\n2,4\n')
    (result / 'a0012_00.mrf').write_text('T\n1\n')

    names, differences = check_benchmark.compare(reference, result)

    assert names == ['a0012_00.mrf', 'a1.pixel', 'a_Outlet.qout']
    assert differences == {
        'a1.pixel': 'missing from the run',
        'a_Outlet.qout': '1 of 3 lines differ, the first at line 3',
    }


def test_compare_without_reference_output_is_an_error(tmp_path):
    with pytest.raises(check_benchmark.BenchmarkError, match='no reference output'):
        check_benchmark.compare(tmp_path, tmp_path)


def test_a_model_matches_the_reference_made_by_an_earlier_run_of_it(tmp_path, capsys):
    model_dir = _serial_model(tmp_path)
    first_run = tmp_path / 'first'
    first_run.mkdir()
    check_benchmark.stage(model_dir, first_run, model_dir / 'Output' / 'voronoi')
    check_benchmark.run_model(first_run, 'salas.in', 1)
    shutil.copytree(first_run / 'Output', model_dir / 'Output')

    status = check_benchmark.main([str(model_dir)])

    output = capsys.readouterr().out
    assert status == 0, output
    assert 'ok      salas_Outlet.qout' in output
    assert 'files identical to the reference' in output


def test_a_changed_reference_fails_the_check_and_names_the_file(tmp_path, capsys):
    model_dir = _serial_model(tmp_path)
    first_run = tmp_path / 'first'
    first_run.mkdir()
    check_benchmark.stage(model_dir, first_run, model_dir / 'Output' / 'voronoi')
    check_benchmark.run_model(first_run, 'salas.in', 1)
    shutil.copytree(first_run / 'Output', model_dir / 'Output')
    outlet = model_dir / 'Output' / 'voronoi' / 'salas_Outlet.qout'
    lines = outlet.read_text().splitlines()
    lines[-1] = lines[-1].replace(lines[-1].split(',')[1], '999.0000')
    outlet.write_text('\n'.join(lines) + '\n')

    status = check_benchmark.main([str(model_dir)])

    assert status == 1
    assert 'DIFFERS salas_Outlet.qout' in capsys.readouterr().out
