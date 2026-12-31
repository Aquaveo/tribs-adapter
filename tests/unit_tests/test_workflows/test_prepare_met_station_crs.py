import pytest
from shapely.geometry import box

from tribs_adapter.workflows.prepare_met_forcings.station_crs import project_watershed, station_epsg

# About the Cedar Flats watershed, in longitude and latitude
CEDAR_FLATS = box(-111.66, 34.62, -111.63, 34.65)


@pytest.mark.parametrize('entered', [26912, '26912'])
def test_station_epsg_is_the_projected_crs_chosen(entered):
    assert station_epsg(entered) == 26912  # NAD83 / UTM zone 12N


@pytest.mark.parametrize(
    'entered, message', [
        pytest.param('', 'Choose the station coordinate system', id='nothing chosen'),
        pytest.param(None, 'Choose the station coordinate system', id='missing'),
        pytest.param(0, 'Choose the station coordinate system', id='zero'),
        pytest.param(4326, 'not a projected coordinate system', id='geographic'),
        pytest.param(999999, 'not a known coordinate system', id='unknown'),
        pytest.param('utm', 'is not a number', id='text'),
    ]
)
def test_station_epsg_rejects_unusable_crs(entered, message):
    with pytest.raises(ValueError, match=message):
        station_epsg(entered)


def test_project_watershed():
    projected = project_watershed(CEDAR_FLATS, 32612)

    # The CF01 rain gauge is at 440836.25 E, 3832756.15 N in UTM zone 12N
    assert projected.centroid.x == pytest.approx(440900, abs=1500)
    assert projected.centroid.y == pytest.approx(3832700, abs=1500)
