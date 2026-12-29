import pytest
from shapely.geometry import box

from tribs_adapter.workflows.prepare_met_forcings.station_crs import project_watershed, station_epsg, utm_epsg

# About the Cedar Flats watershed, in longitude and latitude
CEDAR_FLATS = box(-111.66, 34.62, -111.63, 34.65)


@pytest.mark.parametrize(
    'lon, lat, expected', [
        pytest.param(-111.65, 34.64, 32612, id='Arizona, zone 12 north'),
        pytest.param(-106.69, 34.36, 32613, id='New Mexico, zone 13 north'),
        pytest.param(-70.6, -33.4, 32719, id='Chile, zone 19 south'),
        pytest.param(180.0, 10.0, 32660, id='antimeridian stays in zone 60'),
    ]
)
def test_utm_epsg(lon, lat, expected):
    assert utm_epsg(lon, lat) == expected


@pytest.mark.parametrize('entered', [0, None, '0', ''])
def test_station_epsg_defaults_to_utm_zone_of_watershed(entered):
    assert station_epsg(CEDAR_FLATS, entered) == 32612


@pytest.mark.parametrize('entered', [26912, '26912'])
def test_station_epsg_keeps_entered_projected_crs(entered):
    assert station_epsg(CEDAR_FLATS, entered) == 26912  # NAD83 / UTM zone 12N


@pytest.mark.parametrize(
    'entered, message', [
        pytest.param(4326, 'not a projected coordinate system', id='geographic'),
        pytest.param(999999, 'not a known coordinate system', id='unknown'),
        pytest.param('utm', 'is not a number', id='text'),
    ]
)
def test_station_epsg_rejects_unusable_crs(entered, message):
    with pytest.raises(ValueError, match=message):
        station_epsg(CEDAR_FLATS, entered)


def test_project_watershed():
    projected = project_watershed(CEDAR_FLATS, 32612)

    # The CF01 rain gauge is at 440836.25 E, 3832756.15 N in UTM zone 12N
    assert projected.centroid.x == pytest.approx(440900, abs=1500)
    assert projected.centroid.y == pytest.approx(3832700, abs=1500)
