import geopandas as gpd
import pytest

from tribs_adapter.workflows.prepare_parallelization.job_executables.run_metis import voronoi_to_shapefile

# Two Voronoi cells in UTM coordinates, in reaches 0 and 1. Header: CellID and four values, then the reach.
VORONOI = """\
0 0 0 0 0 0
440000.0,3832000.0
440100.0,3832000.0
440100.0,3832100.0
440000.0,3832100.0
END
1 0 0 0 0 1
440100.0,3832000.0
440200.0,3832000.0
440200.0,3832100.0
440100.0,3832100.0
END
"""
REACH = "0 0\n1 1\n"  # processor, reach


@pytest.mark.parametrize('epsg', [32612, 26913])
def test_voronoi_to_shapefile_is_in_the_crs_given(tmp_path, epsg):
    """The partition shapefile is labelled with the CRS of the TIN, whatever UTM zone that is."""
    voronoi_path = tmp_path / 'voronoi_geo.meshb'
    voronoi_path.write_text(VORONOI)
    reach_path = tmp_path / 'tin_flow_2nodes.reach'
    reach_path.write_text(REACH)
    shp_path = tmp_path / 'partitions.shp'

    voronoi_to_shapefile(str(voronoi_path), str(reach_path), str(shp_path), epsg=epsg)

    partitions = gpd.read_file(shp_path)
    assert partitions.crs.to_epsg() == epsg
    assert len(partitions) == 2
    assert partitions.total_bounds.tolist() == [440000.0, 3832000.0, 440200.0, 3832100.0]


def test_voronoi_to_shapefile_needs_a_crs(tmp_path):
    with pytest.raises(TypeError, match='epsg'):
        voronoi_to_shapefile('voronoi_geo.meshb', 'tin.reach', str(tmp_path / 'partitions.shp'))
