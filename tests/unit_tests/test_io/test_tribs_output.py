import filecmp
import logging
import shutil

import pytest

from tribs_adapter.io.tribs_mesh import tRIBSMeshViz
from tribs_adapter.io.tribs_output import merge_parallel_output, write_output_mesh

# The projection of the salas mesh
SALAS_EPSG = 32613


@pytest.fixture
def runs(files_dir):
    # A 4 hour salas run from a mesh in .points order: serial (tRIBS) and tRIBSpar -np 2 (see README.md there)
    return files_dir / 'tribs_output'


def _run_copy(runs, run, tmp_path):
    shutil.copytree(runs / run, tmp_path / run)
    return tmp_path / run


# --- merge_parallel_output -------------------------------------------------------------------------------------------

def test_merge_parallel_output_writes_the_files_of_a_serial_run(runs, tmp_path):
    run = _run_copy(runs, 'parallel', tmp_path)

    written = merge_parallel_output(run / 'voronoi' / 'out', run / 'hyd' / 'out')

    assert sorted(p.name for p in written) == ['out.0004_00i', 'out.cntrl', 'out5.pixel', 'out_voi']
    serial = runs / 'serial' / 'voronoi'
    # the serial run's file, byte for byte: the rows are merged as text, so no number is rewritten
    assert filecmp.cmp(run / 'voronoi' / 'out.0004_00i', serial / 'out.0004_00i', shallow=False)
    assert filecmp.cmp(run / 'voronoi' / 'out5.pixel', serial / 'out5.pixel', shallow=False)
    cells = tRIBSMeshViz.read_voi_file(run / 'voronoi' / 'out_voi')[0]
    assert sorted(cells) == sorted(tRIBSMeshViz.read_voi_file(serial / 'out_voi')[0])
    # the mesh is written once, as .0, and is put in order by write_output_mesh; _area is not read by the app
    assert not (run / 'voronoi' / 'out.nodes').exists() and not (run / 'voronoi' / 'out_area').exists()


def _partition_rows(run, partition):
    return (run / 'voronoi' / f'out.0004_00i.{partition}').read_text().splitlines()


def test_merge_parallel_output_writes_a_row_of_two_partitions_once(runs, tmp_path, caplog):
    run = _run_copy(runs, 'parallel', tmp_path)
    with (run / 'voronoi' / 'out.0004_00i.1').open('a') as second:
        second.write(_partition_rows(run, 0)[1] + '\n')  # a node of the first partition, as it wrote it

    with caplog.at_level(logging.WARNING):
        merge_parallel_output(run / 'voronoi' / 'out')

    assert filecmp.cmp(run / 'voronoi' / 'out.0004_00i', runs / 'serial' / 'voronoi' / 'out.0004_00i', shallow=False)
    assert '1 row(s) of out.0004_00i.0 and the other partition files are written by more than one' in caplog.text


def test_merge_parallel_output_refuses_rows_that_differ_for_one_node(runs, tmp_path):
    run = _run_copy(runs, 'parallel', tmp_path)
    node_id, values = _partition_rows(run, 0)[1].split(',', 1)
    with (run / 'voronoi' / 'out.0004_00i.1').open('a') as second:
        second.write(f'{node_id},9{values}\n')

    with pytest.raises(ValueError, match=rf'rows that differ for 1 node\(s\) \(ID {node_id}\)'):
        merge_parallel_output(run / 'voronoi' / 'out')


def test_merge_parallel_output_refuses_partitions_with_different_columns(runs, tmp_path):
    run = _run_copy(runs, 'parallel', tmp_path)
    second = run / 'voronoi' / 'out.0004_00i.1'
    second.write_text(second.read_text().replace('ID,BndCd', 'ID,Other', 1))

    with pytest.raises(ValueError, match='out.0004_00i.1 does not have the columns of out.0004_00i.0'):
        merge_parallel_output(run / 'voronoi' / 'out')


def test_merge_parallel_output_leaves_a_serial_run_as_it_is(runs, tmp_path):
    run = _run_copy(runs, 'serial', tmp_path)
    before = sorted(p.name for p in (run / 'voronoi').iterdir())

    assert merge_parallel_output(run / 'voronoi' / 'out', run / 'hyd' / 'out') == []
    assert sorted(p.name for p in (run / 'voronoi').iterdir()) == before


def test_merge_parallel_output_replaces_a_serial_named_file_left_by_another_run(runs, tmp_path, caplog):
    """The partition files win over a serial-named file in the same folder, and say so."""
    run = _run_copy(runs, 'parallel', tmp_path)
    serial = runs / 'serial' / 'voronoi'
    (run / 'voronoi' / 'out.0004_00i').write_text((serial / 'out.0004_00i').read_text().replace('1946', '1947', 1))
    (run / 'voronoi' / 'out_voi').write_text('left by another run\n')

    with caplog.at_level(logging.WARNING):
        written = merge_parallel_output(run / 'voronoi' / 'out')

    assert {'out.0004_00i', 'out_voi'} <= {p.name for p in written}
    assert filecmp.cmp(run / 'voronoi' / 'out.0004_00i', serial / 'out.0004_00i', shallow=False)
    assert 'left by another run' not in (run / 'voronoi' / 'out_voi').read_text()
    assert 'out.0004_00i replaced by its 2 partition file(s)' in caplog.text
    assert 'out_voi replaced by its 2 partition file(s)' in caplog.text


def test_merge_parallel_output_of_a_merged_folder_changes_nothing_and_warns_of_nothing(runs, tmp_path, caplog):
    run = _run_copy(runs, 'parallel', tmp_path)
    merge_parallel_output(run / 'voronoi' / 'out', run / 'hyd' / 'out')
    first = {p.name: p.read_bytes() for p in (run / 'voronoi').iterdir()}

    with caplog.at_level(logging.WARNING):
        merge_parallel_output(run / 'voronoi' / 'out', run / 'hyd' / 'out')

    assert {p.name: p.read_bytes() for p in (run / 'voronoi').iterdir()} == first
    assert 'replaced' not in caplog.text


def test_merge_parallel_output_keeps_the_last_cell_of_a_voi_file_without_its_closing_end(runs, tmp_path):
    """A partition file cut short after a cell's END (no second END) keeps that END: its cell stays a cell."""
    run = _run_copy(runs, 'parallel', tmp_path)
    first = run / 'voronoi' / 'out_voi.0'
    first.write_text(first.read_text().rstrip('\n').rsplit('\n', 1)[0] + '\n')  # without the closing END

    merge_parallel_output(run / 'voronoi' / 'out')

    cells = tRIBSMeshViz.read_voi_file(run / 'voronoi' / 'out_voi')[0]
    assert sorted(cells) == sorted(tRIBSMeshViz.read_voi_file(runs / 'serial' / 'voronoi' / 'out_voi')[0])


def test_merge_parallel_output_keeps_the_cells_after_a_partition_without_cells(runs, tmp_path):
    """A partition file that holds only the closing END must not end the merged file before the others' cells."""
    run = _run_copy(runs, 'parallel', tmp_path)
    voronoi = run / 'voronoi'
    (voronoi / 'out_voi.1').rename(voronoi / 'out_voi.2')
    (voronoi / 'out_voi.0').rename(voronoi / 'out_voi.1')
    (voronoi / 'out_voi.0').write_text('END\n')

    merge_parallel_output(voronoi / 'out')

    cells = tRIBSMeshViz.read_voi_file(voronoi / 'out_voi')[0]
    assert sorted(cells) == sorted(tRIBSMeshViz.read_voi_file(runs / 'serial' / 'voronoi' / 'out_voi')[0])


def test_merge_parallel_output_warns_about_a_node_file_of_two_partitions(runs, tmp_path, caplog):
    run = _run_copy(runs, 'parallel', tmp_path)
    shutil.copyfile(run / 'voronoi' / 'out5.pixel.0', run / 'voronoi' / 'out5.pixel.1')

    with caplog.at_level(logging.WARNING):
        merge_parallel_output(run / 'voronoi' / 'out', run / 'hyd' / 'out')

    assert 'out5.pixel was written by 2 partitions; keeping out5.pixel.0' in caplog.text
    assert 'out.cntrl' not in caplog.text  # every partition writes one


# --- write_output_mesh -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize('run', ['serial', 'parallel'])
def test_write_output_mesh_writes_the_rows_in_id_order(runs, run, tmp_path):
    """tRIBSpar writes its mesh with the rows in an order of its own; put in ID order it is the serial run's mesh."""
    source = _run_copy(runs, run, tmp_path / 'run')
    merge_parallel_output(source / 'voronoi' / 'out')
    (tmp_path / 'mesh').mkdir()

    base = write_output_mesh(source / 'voronoi' / 'out', tmp_path / 'mesh')

    assert base == tmp_path / 'mesh' / 'out'
    for suffix in ('.nodes', '.edges', '.tri', '.z'):
        expected = runs / 'serial' / 'voronoi' / f'out{suffix}'
        assert filecmp.cmp(f'{base}{suffix}', expected, shallow=False), suffix
    # The _voi goes with it; a merged one lists the cells by partition, so only its cells are compared
    assert _cells(f'{base}_voi') == _cells(runs / 'serial' / 'voronoi' / 'out_voi')


def _cells(voi_file):
    ids, centers, polygons = tRIBSMeshViz.read_voi_file(voi_file)
    return {int(i): (tuple(c), polygon.tolist()) for i, c, polygon in zip(ids, centers, polygons)}


def test_output_on_the_written_mesh_is_on_the_cells_of_its_nodes(runs, tmp_path):
    """Each cell gets its own node's values: the Z tRIBS writes for a node is the elevation of its mesh node."""
    source = _run_copy(runs, 'parallel', tmp_path / 'run')
    merge_parallel_output(source / 'voronoi' / 'out')
    (tmp_path / 'mesh').mkdir()
    base = write_output_mesh(source / 'voronoi' / 'out', tmp_path / 'mesh')
    output_file = source / 'voronoi' / 'out.0004_00i'

    mesh = tRIBSMeshViz(base, mesh_epsg=SALAS_EPSG, output_files=[output_file], voi_file=f'{base}_voi')

    assert len(mesh.voronoi['ids']) == 1681
    assert mesh._cell_values(output_file, 'Z') == pytest.approx(mesh._cell_elevations(), abs=0.5)


def test_write_output_mesh_without_a_mesh_returns_none(tmp_path):
    assert write_output_mesh(tmp_path / 'out', tmp_path) is None


def test_write_output_mesh_refuses_a_mesh_with_a_missing_file(runs, tmp_path):
    source = _run_copy(runs, 'serial', tmp_path / 'run')
    (source / 'voronoi' / 'out.tri').unlink()

    with pytest.raises(ValueError, match='has no .tri file'):
        write_output_mesh(source / 'voronoi' / 'out', tmp_path)


def test_write_output_mesh_copies_a_serial_mesh_as_it_is(runs, tmp_path):
    """A serial run's mesh is in ID order whatever its rows hold: it is not checked against its triangles."""
    source = _run_copy(runs, 'serial', tmp_path / 'run')
    nodes = source / 'voronoi' / 'out.nodes'
    lines = nodes.read_text().splitlines()
    x, y, _edge, boundary = lines[2].split()
    lines[2] = f'{x} {y} 99999999 {boundary}'
    nodes.write_text('\n'.join(lines) + '\n')

    base = write_output_mesh(source / 'voronoi' / 'out', tmp_path)

    assert filecmp.cmp(f'{base}.nodes', nodes, shallow=False)


def test_write_output_mesh_takes_the_tribspar_mesh_over_a_serial_mesh_left_by_another_run(runs, tmp_path, caplog):
    """All four files are the tRIBSpar run's, never some of each run."""
    source = _run_copy(runs, 'parallel', tmp_path / 'run')
    for suffix in ('.nodes', '.z'):  # another run's, and not this mesh: one node less
        lines = (runs / 'serial' / 'voronoi' / f'out{suffix}').read_text().splitlines()
        lines[1] = str(int(lines[1]) - 1)
        (source / 'voronoi' / f'out{suffix}').write_text('\n'.join(lines[:-1]) + '\n')
    (tmp_path / 'mesh').mkdir()

    with caplog.at_level(logging.WARNING):
        base = write_output_mesh(source / 'voronoi' / 'out', tmp_path / 'mesh')

    for suffix in ('.nodes', '.edges', '.tri', '.z'):
        assert filecmp.cmp(f'{base}{suffix}', runs / 'serial' / 'voronoi' / f'out{suffix}', shallow=False), suffix
    assert 'out.nodes, out.z not used' in caplog.text


def test_write_output_mesh_refuses_a_tribspar_mesh_with_a_short_triangle_row(runs, tmp_path):
    source = _run_copy(runs, 'parallel', tmp_path / 'run')
    triangles = source / 'voronoi' / 'out.tri.0'
    lines = triangles.read_text().splitlines()
    lines[2] = ' '.join(lines[2].split()[:4])
    triangles.write_text('\n'.join(lines) + '\n')

    with pytest.raises(ValueError, match='does not agree with its triangles'):
        write_output_mesh(source / 'voronoi' / 'out', tmp_path)


def test_write_output_mesh_refuses_tribspar_nodes_its_triangles_do_not_have(runs, tmp_path):
    source = _run_copy(runs, 'parallel', tmp_path / 'run')
    nodes = source / 'voronoi' / 'out.nodes.0'
    lines = nodes.read_text().splitlines()
    x, y, _edge, boundary = lines[2].split()
    lines[2] = f'{x} {y} 99999999 {boundary}'  # an edge no triangle has
    nodes.write_text('\n'.join(lines) + '\n')

    with pytest.raises(ValueError, match='does not agree with its triangles'):
        write_output_mesh(source / 'voronoi' / 'out', tmp_path)
