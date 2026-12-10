import os
from pathlib import Path
import pytest
import warnings
import numpy as np

from tribs_adapter.io.tribs_mesh import tRIBSMeshViz

gltf_files = [
    'salas',
    'ms2_s1z1_notree',
    'ms2_s1z1_tree',
]


@pytest.mark.parametrize('mesh_basename', gltf_files)
def test_tRIBSMeshViz_init(tmv_factory, mesh_basename):
    mesh_epsg = '32613'
    tmv = tmv_factory(mesh_basename, mesh_epsg)

    assert isinstance(tmv.mesh_basename, Path)
    assert tmv.mesh_epsg == int(mesh_epsg)

    # Verify nodes and triangle arrays
    expected_path = tmv.mesh_basename.with_suffix('.init.npz')
    # Uncomment next line to update the mesh_basename_path.npz files
    # np.savez_compressed(expected_path, nodes=tmv.nodes, triangles=tmv.triangles)
    expected = np.load(expected_path)
    np.testing.assert_array_equal(tmv.nodes, expected['nodes'])
    np.testing.assert_array_equal(tmv.triangles, expected['triangles'])


def test_parse_output_data(tmv_factory):
    """Test that the output data is parsed correctly."""
    mesh_basename = 'salas'
    mesh_epsg = '32613'
    tmv = tmv_factory(mesh_basename, mesh_epsg)

    tmv._parse_output_data()


def test_reproject_nodes(tmv_factory):
    """Test that the nodes are reprojected to the correct EPSG."""
    mesh_basename = 'salas'
    mesh_epsg = '32613'
    tmv = tmv_factory(mesh_basename, mesh_epsg)

    nodes = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]])

    # Test reproject_nodes
    reprojected_nodes, to_epsg = tmv._reproject_nodes(nodes, from_epsg=4326)
    assert to_epsg == 4978
    expected_nodes = np.array([[6378137, 0, 0], [6377165.5, 111313.836, 0], [6376201, 111297, 110568.77],
                               [6377172, 0, 110568.77]],
                              dtype=np.float32)
    np.testing.assert_array_equal(reprojected_nodes, expected_nodes)


def test_output_files(tmv_factory, tmp_path):
    """Test that the output files are used when provided."""
    mesh_basename = 'salas_outputs'
    mesh_epsg = '32613'
    tm = tmv_factory(mesh_basename, mesh_epsg, output_files=['salas.0700_00d'])
    temp_dir = str(tmp_path / 'one_variable')
    os.mkdir(temp_dir)
    gltf_file_base_name = os.path.join(temp_dir, f'{mesh_basename}')
    meta = tm.to_gltf(gltf_file_base_name, mesh_epsg, output_variables=['Z'])

    gltf_z_file = f'{gltf_file_base_name}_salas-0700_00d_Z.glb'
    assert os.path.exists(gltf_z_file)
    assert len(os.listdir(temp_dir)) == 1
    # Per-file metadata: variable, time stamp parsed from the output file name, paths and the color value range
    z_min, z_max = tm._variable_value_ranges(['Z'])['Z']
    assert z_min < z_max
    assert meta['files'] == [dict(
        variable='Z', output_file=os.path.join(tm.mesh_basename.parent, 'salas.0700_00d'), hours=700, kind='d',
        gltf=gltf_z_file, legend=None, min=z_min, max=z_max,
    )]

    temp_dir_2 = str(tmp_path / 'unknown_variable')
    os.mkdir(temp_dir_2)
    gltf2_file_base_name = os.path.join(temp_dir_2, f'{mesh_basename}')

    meta2 = tm.to_gltf(gltf2_file_base_name, output_variables=['BadVar'])
    assert len(os.listdir(temp_dir_2)) == 0
    assert meta2['files'] == []

    temp_dir_3 = str(tmp_path / 'all_variables')
    os.mkdir(temp_dir_3)
    gltf3_file_base_name = os.path.join(temp_dir_3, f'{mesh_basename}')

    meta3 = tm.to_gltf(gltf3_file_base_name, generate_legend=True)
    # One glb and one legend per variable; the ID column is not a variable
    assert len(os.listdir(temp_dir_3)) == 48
    assert not os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_ID.glb")
    assert len(meta3['files']) == 24
    assert all(f['hours'] == 700 and f['kind'] == 'd' for f in meta3['files'])
    assert all(os.path.exists(f['gltf']) and os.path.exists(f['legend']) for f in meta3['files'])
    assert [f['variable'] for f in meta3['files']][:3] == ['Z', 'S', 'CAr']
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_EvpSoil.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_Nt.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_Rain.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_Z.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_ActEvp.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_FlwVlc.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_LFlux.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_Nwt.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_RootMoist.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_CAr.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_GFlux.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_Mi.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_Qpin.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_S.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_CanStorg.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_HFlux.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_Mu.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_Qpout.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_SoilMoist.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_ET.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_Hlev.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_Nf.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_Qstrm.glb")
    assert os.path.exists(f"{gltf3_file_base_name}_salas-0700_00d_Srf.glb")


def test_given_color_ramp_file(tmv_factory, files_dir, tmp_path):
    """Test that the color ramp file is used when provided."""
    import base64
    import pygltflib

    mesh_basename = 'salas_outputs'
    mesh_epsg = '32613'
    tmv = tmv_factory(mesh_basename, mesh_epsg, output_files=['salas.0700_00d'])

    gltf_file_base_name = os.path.join(tmp_path, f'{mesh_basename}')
    gltf_file = f'{gltf_file_base_name}_salas-0700_00d_Z.gltf'

    color_ramp_file = os.path.join(
        files_dir, '..', '..', 'tribs_adapter', 'templates', 'color_ramps', 'PinkToYellow.png'
    )

    tmv.to_gltf(gltf_file_base_name, output_variables=['Z'], color_ramp_file=color_ramp_file, binary=False)

    assert os.path.exists(gltf_file)
    gltf = pygltflib.GLTF2().load(gltf_file)
    assert gltf.images[0].uri.startswith('data:image/png;base64,')
    with open(color_ramp_file, 'rb') as f:
        ramp = f.read()
    assert base64.b64decode(gltf.images[0].uri.split(',', 1)[1]) == ramp


def test_reassign_bad_z_values(tmv_factory, caplog):
    """Test that the bad Z values are reassigned correctly."""
    mesh_basename = 'salas'
    mesh_epsg = '32613'
    tmv = tmv_factory(mesh_basename, mesh_epsg)

    # Simple test case, with all good values equal to 0:
    # Create a nodes array with some bad Z values
    nodes = np.array([[0, 0, -1e10], [1, 0, 0], [1, 1, -1e10], [0, 1, 0]], dtype=np.float32)
    # Reassign bad Z values
    reassigned = tmv._reassign_bad_z_values(nodes)
    # Check that the bad Z values have been replaced with 0
    expected_nodes = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], dtype=np.float32)
    np.testing.assert_array_equal(reassigned, expected_nodes)

    # More complex test case, with points far away from each other, and differing Z values:
    # Create a nodes array with some bad Z values
    nodes = np.array([[0, 0, -1e10], [200000, 200000, -1e10], [10000, 10000, 99999], [100, 100, 100]], dtype=np.float32)
    # Reassign bad Z values
    reassigned = tmv._reassign_bad_z_values(nodes)
    # Check that the bad Z value has been replaced with 100 or 99999, depending on the closer good node
    expected_nodes = np.array([[0, 0, 100], [200000, 200000, 99999], [10000, 10000, 99999], [100, 100, 100]],
                              dtype=np.float32)
    np.testing.assert_array_equal(reassigned, expected_nodes)

    # Check for bad input (bad array shape, just X and Y values, no Z):
    bad_shape_nodes = np.array([[0, 0], [1, 1]], dtype=np.float32)
    with caplog.at_level('WARNING'):
        tmv._reassign_bad_z_values(bad_shape_nodes)
    assert 'Input array must have 3 columns' in caplog.text

    # Check for all bad Z values (every node has values near NODATA):
    all_bad_nodes = np.array([[0, 0, -1e10], [1, 1, -1e10]], dtype=np.float32)
    with caplog.at_level('WARNING'):
        tmv._reassign_bad_z_values(all_bad_nodes)
    assert 'Warning: No points with valid Z values found' in caplog.text


# ----------------------------------------------------------------------------------------------------------------------
# Voronoi cells
# ----------------------------------------------------------------------------------------------------------------------
def _load_gltf(gltf_file):
    """Load a glTF (.glb or .gltf) from tRIBSMeshViz; returns it and a function that decodes an accessor by index."""
    import pygltflib

    gltf = pygltflib.GLTF2().load(str(gltf_file))
    if str(gltf_file).endswith('.glb'):
        buffer = gltf.binary_blob()
    else:
        buffer = gltf.get_data_from_buffer_uri(gltf.buffers[0].uri)
    dtypes = {5125: np.uint32, 5126: np.float32}
    counts = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3}

    def accessor(index):
        acc = gltf.accessors[index]
        view = gltf.bufferViews[acc.bufferView]
        n = counts[acc.type]
        data = np.frombuffer(
            buffer, dtype=dtypes[acc.componentType], count=acc.count * n, offset=(view.byteOffset or 0)
        )
        return data.reshape(-1, n) if n > 1 else data

    return gltf, accessor


def _read_gltf_accessors(gltf_file):
    """Decode indices, positions, normals and texture coordinates of a glTF (.glb or .gltf) from tRIBSMeshViz."""
    _, accessor = _load_gltf(gltf_file)
    return accessor(0).reshape(-1, 3), accessor(1), accessor(2), accessor(3)


def test_read_voi_file(tmv_factory, gltf_dir):
    """The _voi file next to the mesh is picked up and parsed into one cell per active node."""
    from tribs_adapter.io.tribs_mesh import tRIBSMeshViz

    tmv = tmv_factory('salas_outputs', '32613')
    assert tmv.voi_file == gltf_dir / 'salas_outputs' / 'salas_outputs_voi'

    ids, centers, polygons = tRIBSMeshViz.read_voi_file(tmv.voi_file)
    assert len(ids) == len(centers) == len(polygons) == 1681
    np.testing.assert_array_equal(ids, np.arange(1681))
    # tRIBS node IDs are the row indices of the .nodes file, so the cell centers coincide with the nodes
    np.testing.assert_allclose(centers, tmv.nodes[ids, :2], atol=0.01)
    assert min(len(p) for p in polygons) == 3
    assert max(len(p) for p in polygons) == 12
    assert all(p.shape[1] == 2 for p in polygons)

    # The cells are the ones of the active (interior and stream) nodes only
    active = [i for i, code in enumerate(tmv.boundary_types) if code in ('0', '3')]
    np.testing.assert_array_equal(tmv.voronoi['ids'], active)
    assert len(tmv.voronoi['polygons']) == 1681


def test_read_voi_file_format(tmp_path):
    """Parse the tRIBS _voi format: 'id,x,y' header, 'x,y' vertices, END per polygon, double END at the end."""
    from tribs_adapter.io.tribs_mesh import tRIBSMeshViz

    voi_file = tmp_path / 'test_voi'
    voi_file.write_text(
        "0,10.0,10.0\n5,5\n15,5\n15,15\n5,15\nEND\n"
        "7,30.0,10.0\n25,5\n35,5\n30,15\nEND\n"
        "END\n"
    )
    ids, centers, polygons = tRIBSMeshViz.read_voi_file(voi_file)
    np.testing.assert_array_equal(ids, [0, 7])
    np.testing.assert_array_equal(centers, [[10.0, 10.0], [30.0, 10.0]])
    np.testing.assert_array_equal(polygons[0], [[5, 5], [15, 5], [15, 15], [5, 15]])
    np.testing.assert_array_equal(polygons[1], [[25, 5], [35, 5], [30, 15]])

    # A missing trailing END keeps the last polygon
    voi_file.write_text("3,1.0,1.0\n0,0\n2,0\n1,2\n")
    ids, _, polygons = tRIBSMeshViz.read_voi_file(voi_file)
    np.testing.assert_array_equal(ids, [3])
    assert polygons[0].shape == (3, 2)

    # Vertex before header is an error
    voi_file.write_text("0,0\n1,1\nEND\n")
    with pytest.raises(ValueError):
        tRIBSMeshViz.read_voi_file(voi_file)


def test_voi_file_validation(mesh_basename_factory, tmp_path):
    """A _voi file that does not belong to the mesh is rejected."""
    from tribs_adapter.io.tribs_mesh import tRIBSMeshViz

    mesh_basename = mesh_basename_factory('salas')  # No _voi file in this directory

    # No file next to the mesh: none is used
    assert tRIBSMeshViz(mesh_basename, 32613).voi_file is None

    # Explicit file that does not exist
    with pytest.raises(FileNotFoundError):
        tRIBSMeshViz(mesh_basename, 32613, voi_file=tmp_path / 'nope_voi')

    # Cell center does not coincide with the node with the same ID
    bad_center = tmp_path / 'bad_center_voi'
    bad_center.write_text("0,0.0,0.0\n1,0\n0,1\n-1,0\nEND\nEND\n")
    with pytest.raises(ValueError, match='does not match mesh'):
        tRIBSMeshViz(mesh_basename, 32613, voi_file=bad_center).voronoi

    # Node ID outside of the mesh
    bad_id = tmp_path / 'bad_id_voi'
    bad_id.write_text("999999,0.0,0.0\n1,0\n0,1\n-1,0\nEND\nEND\n")
    with pytest.raises(ValueError, match='outside of the mesh'):
        tRIBSMeshViz(mesh_basename, 32613, voi_file=bad_id).voronoi

    # Empty file
    empty = tmp_path / 'empty_voi'
    empty.write_text("END\n")
    with pytest.raises(ValueError, match='No Voronoi cells'):
        tRIBSMeshViz(mesh_basename, 32613, voi_file=empty).voronoi


def test_compute_voronoi_from_tin(tmv_factory):
    """Cells computed from the TIN reproduce the cells tRIBS wrote to the _voi file."""
    from tribs_adapter.io.tribs_mesh import tRIBSMeshViz

    tmv = tmv_factory('salas_outputs', '32613')
    ids, polygons = tmv.compute_voronoi_from_tin()
    voi_ids, _, voi_polygons = tRIBSMeshViz.read_voi_file(tmv.voi_file)

    np.testing.assert_array_equal(ids, voi_ids)
    matches = 0
    for computed, expected in zip(polygons, voi_polygons):
        if len(computed) != len(expected):
            continue  # tRIBS repairs a few cells with degenerate triangles
        start = np.argmin(np.hypot(*(computed - expected[0]).T))
        if np.allclose(np.roll(computed, -start, axis=0), expected, atol=1e-3):
            matches += 1
    assert matches >= 0.95 * len(ids)

    # Without a _voi file the computed cells are used
    tmv.voi_file = None
    assert len(tmv.voronoi['ids']) == len(ids)


def test_voronoi_gltf_values_join_by_id(tmv_factory, tmp_path):
    """Each Voronoi cell is a fan of triangles with a single color given by the value with the cell's node ID."""
    mesh_basename = 'salas_outputs'
    tmv = tmv_factory(mesh_basename, '32613', output_files=['salas.0700_00d'])
    gltf_file_base_name = os.path.join(tmp_path, mesh_basename)
    tmv.to_gltf(gltf_file_base_name, '32613', output_variables=['ID'], generate_legend=True)

    gltf_file = f'{gltf_file_base_name}_salas-0700_00d_ID.glb'
    assert os.path.exists(gltf_file)
    assert os.path.exists(f'{gltf_file_base_name}_ID_legend.png')

    triangles, positions, normals, texcoords = _read_gltf_accessors(gltf_file)
    geometry = tmv._build_voronoi_geometry()
    cell_ids = tmv.voronoi['ids']
    vertex_cell = geometry['vertex_cell']

    # One center vertex + ring per cell, one triangle per ring edge, vertices are not shared between cells
    ring_sizes = np.array([len(p) for p in tmv.voronoi['polygons']])
    assert len(positions) == (ring_sizes + 1).sum()
    assert len(triangles) == ring_sizes.sum()
    assert triangles.max() == len(positions) - 1
    assert len(normals) == len(texcoords) == len(positions)
    np.testing.assert_allclose(np.linalg.norm(normals, axis=1), 1.0, atol=1e-3)

    # All vertices of a cell share the same texture coordinate, i.e. the cell has one uniform color
    for cell_index in range(len(cell_ids)):
        cell_uv = texcoords[vertex_cell == cell_index]
        assert np.ptp(cell_uv, axis=0).max() == 0

    # The variable 'ID' is the node ID itself: normalized value == ID / max(ID), joined by ID not by row position
    first_vertex = np.r_[0, np.cumsum(ring_sizes + 1)[:-1]]
    np.testing.assert_allclose(texcoords[first_vertex, 1], cell_ids / cell_ids.max(), atol=1e-6)
    # Every active node has a value, so nothing is transparent (u == 1)
    assert not (texcoords[:, 0] == 1.0).any()


@pytest.mark.parametrize('binary', [True, False])
def test_voronoi_gltf_cell_ids(tmv_factory, tmp_path, binary):
    """Every vertex carries the node ID of its cell in the _CELL_ID attribute, for the app to name the cell."""
    tmv = tmv_factory('salas_outputs', '32613')
    geometry = tmv._build_voronoi_geometry()
    gltf, _ = tmv._build_voronoi_gltf(
        geometry['positions'].astype(np.float32),
        np.tile(np.array([0.0, 1.0, 0.0], dtype=np.float32), (len(geometry['positions']), 1)),
        color_ramp_file=tmv.DEFAULT_COLOR_RAMP_FILE,
        binary=binary,
        cell_values=list(range(len(tmv.voronoi['ids']))),
    )
    gltf_file = tmp_path / ('mesh.glb' if binary else 'mesh.gltf')
    gltf.save(str(gltf_file))

    loaded, accessor = _load_gltf(gltf_file)
    attributes = loaded.meshes[0].primitives[0].attributes
    cell_ids = accessor(attributes._CELL_ID)

    expected = tmv.voronoi['ids'][geometry['vertex_cell']]
    np.testing.assert_array_equal(cell_ids, expected)
    assert (attributes.POSITION, attributes.NORMAL, attributes.TEXCOORD_0) == (1, 2, 3)
    if binary:  # The color ramp image follows the cell IDs in the buffer
        assert loaded.images[0].bufferView == len(loaded.bufferViews) - 1


def test_gltf_refuses_cell_ids_float32_cannot_hold(tmv_factory):
    """A cell ID above 2**24 would be stored as a different number, so the mesh is not written; 2**24 itself is."""
    tmv = tmv_factory('salas_outputs', '32613')
    nodes = np.zeros((3, 3), dtype=np.float32)

    def assemble(cell_ids):
        return tmv._assemble_gltf(
            nodes,
            np.array([[0, 1, 2]], dtype=np.uint32),
            nodes.copy(),
            np.zeros((3, 2), dtype=np.float32),
            color_ramp_file=tmv.DEFAULT_COLOR_RAMP_FILE,
            cell_ids=np.array(cell_ids),
        )

    with pytest.raises(ValueError, match='cannot be stored exactly as float32: 16777217'):
        assemble([1, 2**24 - 1, 2**24 + 1])
    gltf = assemble([1, 2**24 - 1, 2**24])
    assert gltf.accessors[gltf.meshes[0].primitives[0].attributes._CELL_ID].max == [2**24]


def test_voronoi_gltf_missing_values_are_transparent(tmv_factory, tmp_path):
    """Cells whose node ID has no row in the output file get the transparent texture coordinate."""
    output_file = os.path.join(tmp_path, 'partial.0000_00d')
    with open(output_file, 'w') as f:
        f.write("ID,Foo\n1,10\n0,20\n999999,30\n")  # Rows out of node order, plus an ID outside of the mesh

    mesh_basename = 'salas_outputs'
    tmv = tmv_factory(mesh_basename, '32613')
    tmv.output_files = [output_file]
    gltf_file_base_name = os.path.join(tmp_path, mesh_basename)
    tmv.to_gltf(gltf_file_base_name, '32613', output_variables=['Foo'])

    _, _, _, texcoords = _read_gltf_accessors(f'{gltf_file_base_name}_partial-0000_00d_Foo.glb')
    geometry = tmv._build_voronoi_geometry()
    cell_uv = texcoords[np.r_[0, np.cumsum(np.bincount(geometry['vertex_cell']))[:-1]]]
    np.testing.assert_allclose(cell_uv[0], [0.0, 1.0])  # Node 0 -> 20 (max)
    np.testing.assert_allclose(cell_uv[1], [0.0, 0.0])  # Node 1 -> 10 (min)
    assert (cell_uv[2:] == 1.0).all()  # No value -> transparent (u, v) == (1, 1)


def test_interpolate_array(tmv_factory):
    tmv = tmv_factory('salas', '32613')
    assert tmv._interpolate_array([1.0, 3.0, None, 2.0]) == [0.0, 1.0, None, 0.5]
    # Constant values map to the bottom of the ramp and keep the missing values
    assert tmv._interpolate_array([5.0, 5.0, None]) == [0.0, 0.0, None]
    # An explicit range (e.g. of the variable over all time steps) is used instead of the range of the values, and
    # values outside of it are clipped
    assert tmv._interpolate_array([1.0, 3.0, None, 2.0], value_range=(0.0, 4.0)) == [0.25, 0.75, None, 0.5]
    assert tmv._interpolate_array([-1.0, 9.0], value_range=(0.0, 4.0)) == [0.0, 1.0]
    assert tmv._interpolate_array([5.0, None], value_range=(5.0, 5.0)) == [0.0, None]


def test_interpolate_array_without_values(tmv_factory):
    tmv = tmv_factory('salas', '32613')
    with warnings.catch_warnings():
        warnings.simplefilter('error')  # no "All-NaN slice encountered" from nanmin/nanmax
        # A variable missing from every cell: every cell is "no value", with or without a range
        assert tmv._interpolate_array([None, None]) == [None, None]
        assert tmv._interpolate_array([None, None], value_range=(0.0, 4.0)) == [None, None]
        assert tmv._interpolate_array([]) == []
    # A range missing either bound is the same as no range: the values set it
    assert tmv._interpolate_array([1.0, 3.0, None], value_range=(None, None)) == [0.0, 1.0, None]
    assert tmv._interpolate_array([1.0, 3.0, None], value_range=(0.0, None)) == [0.0, 1.0, None]


def test_a_variable_that_never_changes_is_written_once(tmv_factory, tmp_path):
    """A variable whose cells keep their values in every output file gets one glTF, that of the earliest time step,
    which every one of its time steps names; variables that change (or that only one file has) get one per file."""
    output_dir = tmp_path / 'output'
    output_dir.mkdir()
    # Given out of time order: the earliest file is the one the unchanging variable is written for
    files = {
        'steady.0020_00d': "ID,Steady,Moving,Late\n0,5,3,7\n1,6,3,7\n",
        'steady.0030_00d': "ID,Moving\n0,4\n1,4\n",  # Steady is not in this one
        'steady.0000_00d': "ID,Steady,Moving\n0,5,1\n1,6,1\n",
        'steady.0010_00d': "ID,Steady,Moving\n0,5,1\n1,6,2\n",
    }
    for name, text in files.items():
        (output_dir / name).write_text(text)
    tmv = tmv_factory('salas_outputs', '32613')
    tmv.output_files = [str(output_dir / name) for name in files]

    assert tmv._unchanging_variables() == {'Steady'}
    assert tmv._unchanging_variables(['Moving', 'Missing']) == set()

    base = os.path.join(tmp_path, 'steady')
    meta = tmv.to_gltf(base, '32613', generate_legend=True)
    written = [(f['variable'], f['hours'], os.path.basename(f['gltf'])) for f in meta['files']]
    # Every variable keeps an entry per time step, in time order
    assert written == [
        ('Steady', 0, 'steady_steady-0000_00d_Steady.glb'),
        ('Moving', 0, 'steady_steady-0000_00d_Moving.glb'),
        ('Steady', 10, 'steady_steady-0000_00d_Steady.glb'),
        ('Moving', 10, 'steady_steady-0010_00d_Moving.glb'),
        ('Steady', 20, 'steady_steady-0000_00d_Steady.glb'),
        ('Moving', 20, 'steady_steady-0020_00d_Moving.glb'),
        ('Late', 20, 'steady_steady-0020_00d_Late.glb'),
        ('Moving', 30, 'steady_steady-0030_00d_Moving.glb'),
    ]
    assert sorted(f for f in os.listdir(tmp_path) if f.endswith('.glb')) == sorted({name for _, _, name in written})
    steady = [f for f in meta['files'] if f['variable'] == 'Steady']
    assert {(f['min'], f['max'], f['legend']) for f in steady} == {(5.0, 6.0, f'{base}_Steady_legend.png')}


def test_add_derived_variable_sums_columns_times_factors(tmv_factory, tmp_path):
    """A derived variable is added to the files that have all of its columns and is rendered like any other."""
    output_dir = tmp_path / 'output'
    output_dir.mkdir()
    (output_dir / 'sum.0000_00d').write_text("ID,Ice,Liquid\n0,1,0.5\n1,2,0\n")
    (output_dir / 'sum.0010_00d').write_text("ID,Ice\n0,3\n1,4\n")  # no Liquid column
    (output_dir / 'sum.0020_00d').write_text("ID,Ice,Liquid,Water\n0,1,1,99\n1,1,1,98\n")  # has a Water column
    tmv = tmv_factory('salas_outputs', '32613')
    first, second, third = tmv.output_files = [str(output_dir / f'sum.00{h}0_00d') for h in (0, 1, 2)]

    assert tmv.add_derived_variable('Water', [('Ice', 10.0), ('Liquid', -10.0)]) is True
    np.testing.assert_allclose(tmv.data[first]['Water'], [5.0, 20.0])
    assert 'Water' not in tmv.data[second]
    np.testing.assert_allclose(tmv.data[third]['Water'], [99.0, 98.0])  # the file's own column is kept
    assert tmv.add_derived_variable('Nothing', [('Ice', 1.0), ('Missing', 1.0)]) is False
    assert tmv.add_derived_variable('Empty', []) is False

    meta = tmv.to_gltf(os.path.join(tmp_path, 'sum'), '32613', output_variables=['Water'])
    assert [(f['variable'], f['hours'], f['min'], f['max']) for f in meta['files']] == [
        ('Water', 0, 5.0, 99.0), ('Water', 20, 5.0, 99.0)
    ]


def test_output_variable_colors_scaled_over_all_time_steps(tmv_factory, tmp_path):
    """A variable's colors and legend span its range over every output file, not the range of each file."""
    output_dir = str(tmp_path / 'output')
    os.mkdir(output_dir)
    with open(os.path.join(output_dir, 'scaled.0000_00d'), 'w') as f:
        f.write("ID,Foo\n0,10\n1,20\n")  # file range 10..20
    with open(os.path.join(output_dir, 'scaled.0010_00d'), 'w') as f:
        f.write("ID,Foo\n0,20\n1,40\n")  # file range 20..40 -> variable range 10..40

    mesh_basename = 'salas_outputs'
    tmv = tmv_factory(mesh_basename, '32613')
    tmv.output_files = [os.path.join(output_dir, 'scaled.0000_00d'), os.path.join(output_dir, 'scaled.0010_00d')]
    assert tmv._variable_value_ranges(['Foo']) == {'Foo': (10.0, 40.0)}
    assert tmv._variable_value_ranges() == {'Foo': (10.0, 40.0)}  # ID is not a variable
    assert tmv._variable_value_ranges(['Missing']) == {}

    base = os.path.join(tmp_path, mesh_basename)
    meta = tmv.to_gltf(base, '32613', output_variables=['Foo'], generate_legend=True)

    # One legend for the whole series, shared by every time step, and the shared range on every entry
    assert [f['legend'] for f in meta['files']] == [f'{base}_Foo_legend.png'] * 2
    assert [(f['min'], f['max']) for f in meta['files']] == [(10.0, 40.0)] * 2
    assert os.path.exists(f'{base}_Foo_legend.png')
    assert not os.path.exists(f'{base}_scaled-0000_00d_Foo_legend.png')

    # Normalized value == (value - 10) / (40 - 10) in both files, by cell (node)
    geometry = tmv._build_voronoi_geometry()
    first_vertex = np.r_[0, np.cumsum(np.bincount(geometry['vertex_cell']))[:-1]]
    for entry, expected in zip(meta['files'], [[0.0, 1 / 3], [1 / 3, 1.0]]):
        _, _, _, texcoords = _read_gltf_accessors(entry['gltf'])
        cell_uv = texcoords[first_vertex]
        np.testing.assert_allclose(cell_uv[:2], [[0.0, expected[0]], [0.0, expected[1]]], atol=1e-6)
        assert (cell_uv[2:] == 1.0).all()  # Cells without a value stay transparent


def test_variable_labels_title_and_scale_the_legends(tmv_factory, mocker, tmp_path):
    """``variable_labels`` titles each variable's legend and draws its ticks in display units (file values x factor);
    the glTF files and the reported min/max stay in file units."""
    output_dir = str(tmp_path / 'output')
    os.mkdir(output_dir)
    with open(os.path.join(output_dir, 'scaled.0000_00d'), 'w') as f:
        f.write("ID,Foo\n0,10\n1,20\n")
    with open(os.path.join(output_dir, 'scaled.0010_00d'), 'w') as f:
        f.write("ID,Foo\n0,20\n1,40\n")  # variable range 10..40 in file units
    mesh_basename = 'salas_outputs'
    tmv = tmv_factory(mesh_basename, '32613')
    tmv.output_files = [os.path.join(output_dir, 'scaled.0000_00d'), os.path.join(output_dir, 'scaled.0010_00d')]
    generate_legend = mocker.patch.object(tmv, '_generate_legend')

    base = os.path.join(tmp_path, mesh_basename)
    meta = tmv.to_gltf(
        base, '32613', output_variables=['Foo'], generate_legend=True,
        variable_labels={'Foo': dict(title='Foo moisture (% saturation)', factor=100)},
    )
    generate_legend.assert_called_once()
    (low, high, legend_path, ramp), kwargs = generate_legend.call_args
    assert (low, high) == (1000.0, 4000.0)
    assert legend_path == f'{base}_Foo_legend.png'
    assert kwargs == dict(title='Foo moisture (% saturation)')
    assert [(f['min'], f['max']) for f in meta['files']] == [(10.0, 40.0)] * 2  # file units

    # A negative factor keeps the legend range ordered; variables without a spec are untouched
    generate_legend.reset_mock()
    tmv.to_gltf(base, '32613', output_variables=['Foo'], generate_legend=True, variable_labels={'Foo': dict(factor=-1)})
    assert generate_legend.call_args[0][:2] == (-40.0, -10.0)
    assert generate_legend.call_args[1] == dict(title=None)


def test_negative_factor_colors_cells_by_display_value(tmv_factory, tmp_path):
    """With a negative factor the legend runs from the smallest to the largest display value, so the cells are colored
    in reverse: the smallest file value (largest display value) gets the top of the ramp."""
    output_file = os.path.join(tmp_path, 'scaled.0000_00d')
    with open(output_file, 'w') as f:
        f.write("ID,Foo\n0,10\n1,40\n2,20\n")
    mesh_basename = 'salas_outputs'
    tmv = tmv_factory(mesh_basename, '32613')
    tmv.output_files = [output_file]
    first_vertex = np.r_[0, np.cumsum(np.bincount(tmv._build_voronoi_geometry()['vertex_cell']))[:-1]]

    def cell_uv(variable_labels):
        base = os.path.join(tmp_path, mesh_basename)
        meta = tmv.to_gltf(base, '32613', output_variables=['Foo'], variable_labels=variable_labels)
        return _read_gltf_accessors(meta['files'][0]['gltf'])[3][first_vertex]

    positive = cell_uv({'Foo': dict(factor=10)})
    np.testing.assert_allclose(positive[:3], [[0.0, 0.0], [0.0, 1.0], [0.0, 1 / 3]], atol=1e-6)

    negative = cell_uv({'Foo': dict(factor=-10)})  # display values -100, -400, -200
    np.testing.assert_allclose(negative[:3], [[0.0, 1.0], [0.0, 0.0], [0.0, 2 / 3]], atol=1e-6)
    assert (negative[3:] == 1.0).all()  # Cells without a value stay transparent

    # A constant variable stays at the bottom of the ramp, where its legend puts it
    with open(output_file, 'w') as f:
        f.write("ID,Foo\n0,5\n1,5\n2,5\n")
    tmv = tmv_factory(mesh_basename, '32613')
    tmv.output_files = [output_file]
    np.testing.assert_allclose(cell_uv({'Foo': dict(factor=-10)})[:3], [[0.0, 0.0]] * 3, atol=1e-6)


def test_generate_legend_for_values(tmv_factory, files_dir, tmp_path, caplog):
    tmv = tmv_factory('salas', '32613')
    color_ramp_file = os.path.join(files_dir, '..', '..', 'tribs_adapter', 'templates', 'color_ramps', 'RedToBlue.png')
    legend_path = tmp_path / 'legend.png'

    with caplog.at_level('WARNING'):
        assert tmv._generate_legend_for_values([None, None], legend_path, color_ramp_file) is False
    assert 'No values to generate a legend' in caplog.text
    assert not legend_path.exists()

    assert tmv._generate_legend_for_values([None, 1.0, 2.0], legend_path, color_ramp_file) is True
    assert legend_path.exists()


def test_voronoi_vertices_lie_on_tin_surface(tmv_factory):
    """Cell vertices are on the TIN surface and neighboring cells share identical vertex elevations (no gaps/spikes)."""
    import matplotlib.tri as mtri

    tmv = tmv_factory('salas_outputs', '32613')
    geometry = tmv._build_voronoi_geometry()
    positions = geometry['positions']
    ring_sizes = np.array([len(p) for p in tmv.voronoi['polygons']])
    centers = np.r_[0, np.cumsum(ring_sizes + 1)[:-1]]
    is_center = np.zeros(len(positions), dtype=bool)
    is_center[centers] = True

    # Cell centers are the nodes themselves
    cell_ids = tmv.voronoi['ids']
    np.testing.assert_allclose(positions[centers, :2], tmv.node_xy[cell_ids], atol=1e-9)  # full precision x-y
    np.testing.assert_allclose(positions[centers, 2], tmv.nodes[cell_ids, 2].astype(np.float64), atol=1e-4)

    # Ring vertices interpolate the TIN surface (independent check with matplotlib's linear TIN interpolator)
    ring = positions[~is_center]
    nodes = np.column_stack((tmv.node_xy, tmv.nodes[:, 2].astype(np.float64)))
    interpolator = mtri.LinearTriInterpolator(mtri.Triangulation(nodes[:, 0], nodes[:, 1], tmv.triangles), nodes[:, 2])
    expected = interpolator(ring[:, 0], ring[:, 1])
    assert not expected.mask.any()  # all vertices inside the TIN for this mesh
    np.testing.assert_allclose(ring[:, 2], expected.filled(np.nan), atol=1e-3)

    # A vertex shared by neighboring cells has exactly one elevation
    _, inverse = np.unique(np.round(ring[:, :2], 3), axis=0, return_inverse=True)
    inverse = inverse.ravel()
    z_min = np.full(inverse.max() + 1, np.inf)
    z_max = np.full(inverse.max() + 1, -np.inf)
    np.minimum.at(z_min, inverse, ring[:, 2])
    np.maximum.at(z_max, inverse, ring[:, 2])
    assert (z_max - z_min).max() < 1e-6


def _signed_areas(corners):
    """Signed areas of (T, 3, 2) triangles: positive when counter-clockwise."""
    return 0.5 * (
        (corners[:, 1, 0] - corners[:, 0, 0]) * (corners[:, 2, 1] - corners[:, 0, 1])
        - (corners[:, 2, 0] - corners[:, 0, 0]) * (corners[:, 1, 1] - corners[:, 0, 1])
    )


@pytest.mark.parametrize(
    'mesh_basename,cells_without_fan',
    [
        ('gltf/salas_outputs/salas_outputs', False),
        ('gltf/ms2_s1z1_notree/ms2_s1z1_notree', False),  # Nodes within float32 rounding of the edge of their cell
        ('models/examplebasin/Output/Fall1996/voronoi/examplebasin', True),  # Nodes on the edge of their cell
    ],
)
def test_voronoi_triangles_cover_their_cell_exactly(files_dir, mesh_basename, cells_without_fan):
    """The triangles of a cell tile its polygon: none is reversed (which would put it outside of the cell or over
    another triangle) and together they have the area of the cell."""
    tmv = tRIBSMeshViz(os.path.join(files_dir, mesh_basename), mesh_epsg=32613)
    geometry = tmv._build_voronoi_geometry()
    triangles = geometry['triangles']
    areas = _signed_areas(geometry['positions'][:, :2][triangles])
    assert areas.min() > -1e-9  # Counter-clockwise like the cell rings: no reversed triangle

    triangle_cell = geometry['vertex_cell'][triangles[:, 0]]
    polygons = tmv.voronoi['polygons']
    cell_areas = np.array([
        _signed_areas(np.stack((ring, np.roll(ring, -1, axis=0), np.zeros_like(ring)), axis=1)).sum()
        for ring in polygons
    ])
    triangle_areas = np.bincount(triangle_cell, weights=areas, minlength=len(polygons))
    np.testing.assert_allclose(triangle_areas, cell_areas, atol=1e-6)

    # Cells the node cannot fan (it does not see every edge from the inside) are triangulated without their node
    ring_sizes = np.array([len(ring) for ring in polygons])
    centers = np.r_[0, np.cumsum(ring_sizes + 1)[:-1]]
    without_fan = (~np.isin(centers, triangles)).sum()
    assert (without_fan > 0) == cells_without_fan
    assert without_fan < 0.01 * len(polygons)


def test_fan_is_reversed():
    square = np.array([[0.0, 0.0], [2.0, 0.0], [2.0, 2.0], [0.0, 2.0]])
    assert not tRIBSMeshViz._fan_is_reversed(np.array([1.0, 1.0]), square)
    assert not tRIBSMeshViz._fan_is_reversed(np.array([1.0, 1.0]), square[::-1])  # Clockwise ring
    assert not tRIBSMeshViz._fan_is_reversed(np.array([1.0, 0.0]), square)  # On an edge: a zero-area triangle is fine
    assert tRIBSMeshViz._fan_is_reversed(np.array([1.0, -0.1]), square)  # Just outside
    assert tRIBSMeshViz._fan_is_reversed(np.array([1.0, -0.1]), square[::-1])


@pytest.mark.parametrize('clockwise', [False, True])
def test_triangulate_ring(clockwise):
    """A concave polygon is triangulated with its own vertices only, wound like the ring."""
    ring = np.array([[0.0, 0.0], [4.0, 0.0], [4.0, 1.0], [1.0, 1.0], [1.0, 4.0], [0.0, 4.0]])  # L shape, area 7
    if clockwise:
        ring = ring[::-1]
    triangles = tRIBSMeshViz._triangulate_ring(ring)
    assert triangles.shape == (4, 3)
    areas = _signed_areas(ring[triangles])
    assert (areas < 0).all() if clockwise else (areas > 0).all()
    assert abs(areas.sum()) == pytest.approx(7.0)


@pytest.mark.parametrize(
    'ring', [
        [[0, 0], [1, 0], [2, 0]],  # Collinear
        [[0, 0], [2, 0], [1, 0]],  # Zero-area spike
        [[0, 0], [2, 2], [2, 0], [0, 2]],  # Self-intersecting
    ]
)
def test_triangulate_ring_not_possible(ring):
    assert tRIBSMeshViz._triangulate_ring(np.array(ring, dtype=np.float64)) is None


def test_voronoi_geometry_keeps_the_fan_of_a_cell_that_cannot_be_triangulated(tmv_factory, caplog):
    """A cell with a self-intersecting polygon does not stop the geometry from being built: it keeps its fan."""
    tmv = tmv_factory('salas_outputs', '32613')
    ring = tmv.voronoi['polygons'][0]
    center = ring.mean(axis=0)
    tmv.voronoi['polygons'][0] = center + np.array([[0.0, 0.0], [2.0, 2.0], [2.0, 0.0], [0.0, 2.0]]) + 50.0

    with caplog.at_level('WARNING'):
        geometry = tmv._build_voronoi_geometry()
    assert '1 of 1681 Voronoi cells could not be triangulated exactly' in caplog.text
    np.testing.assert_array_equal(geometry['triangles'][:4], [[0, 1, 2], [0, 2, 3], [0, 3, 4], [0, 4, 1]])


def test_tin_surface_elevations_outside_tin(tmv_factory):
    """Points outside of the TIN are projected onto the nearest triangle instead of being extrapolated."""
    tmv = tmv_factory('salas', '32613')
    nodes = tmv.nodes.astype(np.float64)
    node = int(np.argmax(nodes[:, 0]))  # Easternmost node: anything further east is outside of the TIN
    far_east = np.array([[nodes[node, 0] + 500.0, nodes[node, 1]]])
    (z,) = tmv._tin_surface_elevations(far_east, np.array([node]))
    assert nodes[:, 2].min() <= z <= nodes[:, 2].max()
    # Identical points always get identical elevations
    z2 = tmv._tin_surface_elevations(np.vstack([far_east, far_east]), np.array([node, node]))
    assert z2[0] == z2[1] == z


def test_glb_output(tmv_factory, files_dir, tmp_path):
    """Binary glTF is the default: one .glb per variable with the color ramp stored in the binary buffer."""
    import pygltflib

    mesh_basename = 'salas_outputs'
    tmv = tmv_factory(mesh_basename, '32613', output_files=['salas.0700_00d'])
    base = os.path.join(tmp_path, mesh_basename)
    tmv.to_gltf(base, '32613', output_variables=['S'], generate_legend=True)
    tmv.to_gltf(base, '32613', output_variables=['S'], binary=False)
    glb_file = f'{base}_salas-0700_00d_S.glb'
    gltf_file = f'{base}_salas-0700_00d_S.gltf'
    assert os.path.exists(glb_file) and os.path.exists(gltf_file)
    assert os.path.exists(f'{base}_S_legend.png')

    with open(glb_file, 'rb') as f:
        assert f.read(4) == b'glTF'
    glb = pygltflib.GLTF2().load(glb_file)
    assert glb.buffers[0].uri is None
    assert glb.images[0].uri is None and glb.images[0].mimeType == 'image/png'
    image_view = glb.bufferViews[glb.images[0].bufferView]
    assert image_view.byteOffset % 4 == 0
    with open(os.path.join(files_dir, '..', '..', 'tribs_adapter', 'templates', 'color_ramps', 'TopoAtlasShader.png'),
              'rb') as f:
        ramp = f.read()
    assert glb.binary_blob()[image_view.byteOffset:image_view.byteOffset + image_view.byteLength] == ramp
    assert glb.buffers[0].byteLength == len(glb.binary_blob())
    # The .glb is smaller than the base64 .gltf, and carries the same geometry and values
    assert os.path.getsize(glb_file) < 0.8 * os.path.getsize(gltf_file)
    for a, b in zip(_read_gltf_accessors(glb_file), _read_gltf_accessors(gltf_file)):
        np.testing.assert_array_equal(a, b)


def test_bare_mesh_renders_voronoi_cells_by_elevation(tmv_factory, tmp_path):
    """A TIN dataset without simulation output is rendered as Voronoi cells colored by node elevation."""
    mesh_basename = 'salas_outputs'
    tmv = tmv_factory(mesh_basename, '32613')
    base = os.path.join(tmp_path, mesh_basename)
    meta = tmv.to_gltf(base, '32613', generate_legend=True)
    glb_file = f'{base}.glb'
    assert os.path.exists(glb_file) and os.path.exists(f'{base}_legend.png')
    assert len(meta['files']) == 1 and 'gltfs' not in meta

    triangles, positions, _, texcoords = _read_gltf_accessors(glb_file)
    geometry = tmv._build_voronoi_geometry()
    assert len(positions) == len(geometry['positions'])
    assert len(triangles) == len(geometry['triangles'])

    # One uniform color per cell, ordered by the cell node's elevation
    cell_ids = tmv.voronoi['ids']
    ring_sizes = np.array([len(p) for p in tmv.voronoi['polygons']])
    first_vertex = np.r_[0, np.cumsum(ring_sizes + 1)[:-1]]
    z = tmv.nodes[cell_ids, 2].astype(np.float64)
    expected = (z - z.min()) / (z.max() - z.min())
    np.testing.assert_allclose(texcoords[first_vertex, 1], expected, atol=1e-6)
    assert not (texcoords[:, 0] == 1.0).any()
    # The elevation range the colors are scaled to is reported with the file
    assert meta['files'][0]['variable'] == tmv.ELEVATION_VARIABLE
    assert (meta['files'][0]['min'], meta['files'][0]['max']) == (z.min(), z.max())


def _write_mesh(directory, name, nodes, triangles):
    """Write minimal tRIBS .nodes/.z/.tri files. nodes: (x, y, z, boundary code); triangles: vertex index triples."""
    base = os.path.join(directory, name)
    with open(f'{base}.nodes', 'w') as f:
        f.write(f' 0.000000\n{len(nodes)}\n')
        for x, y, _, code in nodes:
            f.write(f'{x} {y} 0 {code}\n')
    with open(f'{base}.z', 'w') as f:
        f.write(f' 0.000000\n{len(nodes)}\n')
        for _, _, z, _ in nodes:
            f.write(f'{z}\n')
    with open(f'{base}.tri', 'w') as f:
        f.write(f' 0.000000\n{len(triangles)}\n')
        for a, b, c in triangles:
            f.write(f'{a} {b} {c} -1 -1 -1 0 0 0\n')
    return base


def test_voronoi_cells_clipped_to_mesh(tmp_path):
    """A flat boundary triangle has a circumcenter far outside the mesh; the cell is clipped to the mesh footprint."""
    from tribs_adapter.io.tribs_mesh import tRIBSMeshViz

    # Interior node A with a fan of four triangles; ABC is very flat so its circumcenter is ~5 km south of the mesh
    nodes = [
        (0.0, 0.0, 10.0, 0),      # A (interior)
        (-100.0, -1.0, 5.0, 1),   # B
        (100.0, -1.0, 5.0, 1),    # C
        (0.0, 50.0, 20.0, 1),     # D
        (-60.0, 40.0, 15.0, 1),   # E
    ]
    triangles = [(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 1)]
    base = _write_mesh(tmp_path, 'fan', nodes, triangles)

    # Without clipping the cell reaches far outside the mesh
    unclipped = tRIBSMeshViz(base, 32613, clip_cells_to_mesh=False)
    assert unclipped.voronoi['polygons'][0][:, 1].min() < -1000

    # Clipping is on by default
    tmv = tRIBSMeshViz(base, 32613)
    assert tmv.clip_cells_to_mesh is True

    # Clipped cell stays within the mesh footprint (y >= -1 along the flat bottom edge)
    ids, polygons = tmv.voronoi['ids'], tmv.voronoi['polygons']
    np.testing.assert_array_equal(ids, [0])
    cell = polygons[0]
    assert cell[:, 1].min() >= -1.0 - 1e-6
    assert tmv.mesh_domain.buffer(1e-6).contains(__import__('shapely').Polygon(cell))
    assert len(cell) >= 3

    # Geometry and glTF still build, with all vertices inside the mesh bounds
    geometry = tmv._build_voronoi_geometry()
    assert geometry['positions'][:, 1].min() >= -1.0 - 1e-6
    out = tmv.to_gltf(os.path.join(tmp_path, 'fan'), 32613)
    assert len(out['files']) == 1


def test_clipping_leaves_interior_cells_untouched(tmv_factory):
    """Cells that are already inside the mesh (all of salas) are returned as read from the _voi file."""
    from tribs_adapter.io.tribs_mesh import tRIBSMeshViz

    tmv = tmv_factory('salas_outputs', '32613')
    ids, _, polygons = tRIBSMeshViz.read_voi_file(tmv.voi_file)
    clipped_ids, clipped = tmv.voronoi['ids'], tmv.voronoi['polygons']
    np.testing.assert_array_equal(clipped_ids, ids)
    assert all(len(a) == len(b) and np.allclose(a, b) for a, b in zip(clipped, polygons))


@pytest.mark.parametrize('name, expected', [
    ('salas.0000_00d', dict(base='salas', hours=0, minutes=0, total_hours=0, kind='d')),
    ('/some/dir/salas.0010_00d', dict(base='salas', hours=10, minutes=0, total_hours=10, kind='d')),
    ('examplebasin.0700_00i', dict(base='examplebasin', hours=700, minutes=0, total_hours=700, kind='i')),
    ('x.0012_30d', dict(base='x', hours=12, minutes=30, total_hours=12.5, kind='d')),
    ('my.basin.12345_00d', dict(base='my.basin', hours=12345, minutes=0, total_hours=12345, kind='d')),
    ('salas_voi', None),
    ('salas.glb', None),
    ('salas_salas-0010_00d_Mu.glb', None),
    ('salas.0010_00d_legend.png', None),
    ('salas.nodes', None),
])
def test_parse_output_file_name(name, expected):
    from tribs_adapter.io.tribs_mesh import parse_output_file_name
    result = parse_output_file_name(name)
    assert result == expected
    if expected is not None:
        assert isinstance(result['total_hours'], int if expected['minutes'] == 0 else float)


def test_bare_mesh_files_meta(tmv_factory, tmp_path):
    """The bare mesh (no output files) reports a single static Elevation entry."""
    tmv = tmv_factory('salas', '32613')
    gltf_file_base_name = os.path.join(tmp_path, 'salas')
    meta = tmv.to_gltf(gltf_file_base_name, generate_legend=True)
    z = tmv.nodes[tmv.voronoi['ids'], 2].astype(float)
    assert meta['files'] == [dict(
        variable='Elevation', output_file=None, hours=None, kind=None,
        gltf=f'{gltf_file_base_name}.glb', legend=f'{gltf_file_base_name}_legend.png', min=z.min(), max=z.max(),
    )]
    assert os.path.exists(meta['files'][0]['gltf'])
    assert os.path.exists(meta['files'][0]['legend'])


def test_voronoi_geometry_without_cells_is_an_explicit_error(tmv_factory):
    tmv = tmv_factory('salas_outputs', '32613')
    tmv._voronoi = {'ids': np.array([], dtype=np.int64), 'polygons': []}  # e.g. no active node has a cell
    with pytest.raises(ValueError, match='has no Voronoi cells'):
        tmv._build_voronoi_geometry()


def test_cell_values_are_joined_once_per_file_and_variable(tmv_factory, tmp_path, caplog):
    """The range pass and the glTF pass share one join, so the warning about unknown node IDs is logged once."""
    output_file = str(tmp_path / 'cached.0000_00d')
    with open(output_file, 'w') as f:
        f.write("ID,Foo\n0,10\n1,20\n999999,30\n")  # one row outside of the mesh
    tmv = tmv_factory('salas_outputs', '32613')
    tmv.output_files = [output_file]

    with caplog.at_level('WARNING', logger='tribs_adapter.io.tribs_mesh'):
        first = tmv._cell_values(output_file, 'Foo')
        second = tmv._cell_values(output_file, 'Foo')
        assert tmv._cell_values(output_file, 'Missing') is None
        assert tmv._cell_values(output_file, 'Missing') is None
        tmv.to_gltf(str(tmp_path / 'out'), '32613', output_variables=['Foo'])

    assert second is first
    assert sum('outside of the mesh' in r.message for r in caplog.records) == 1
    assert sum('Missing not found' in r.message for r in caplog.records) == 1
