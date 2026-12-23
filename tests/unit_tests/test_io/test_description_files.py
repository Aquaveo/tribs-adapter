import pytest

from tribs_adapter.io.description_files import (
    GridVariable, InputFileError, Station, find_data_files, grid_files, has_timestamp, missing_data_files,
    read_grid_variables, read_station_data, read_stations, repoint_data_files
)

SDF_HEADER = 'ID,DataFile,Northing,Easting,Elevation\n'
GDF_HEADER = 'Variable,BasePath,FileExtension\n'


def _write(path, text='data'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.mark.parametrize('content', [
    SDF_HEADER + '1,Weather/a.mdf,3803086.73,344471.39,1569\n',
    '1 10\n1 Weather/a.mdf 34.35922 3803086.73 106.69112 344471.39 -6 720 13 1569\n',
    '1 7\n1 Weather/a.mdf 3803086.73 344471.39 720 5 1569\n',
], ids=['tribs-6', 'tribs-5-weather', 'tribs-5-rain'])
def test_read_stations_takes_the_projected_coordinates_of_every_format(content, tmp_path):
    path = _write(tmp_path / 'stations.sdf', content)

    assert read_stations(path) == [Station('1', 'Weather/a.mdf', 3803086.73, 344471.39)]


@pytest.mark.parametrize('content,message', [
    (SDF_HEADER + '1,a.mdf\n', 'no Northing and Easting'),
    ('not a station file\n', 'is not a station file'),
    ('2 7\n1 a.mdf 1 2 3 4 5\n', 'does not have 2 stations of 7 values'),
])
def test_read_stations_refuses_a_file_without_its_stations(content, message, tmp_path):
    path = _write(tmp_path / 'stations.sdf', content)

    with pytest.raises(InputFileError, match=message):
        read_stations(path)


@pytest.mark.parametrize('content', [
    GDF_HEADER + 'VH,Input/VH,asc\nTF,NO_DATA,NO_DATA\n',
    '2\n34.3 -106.6 -7\nVH Input/VH asc\nTF NO_DATA NO_DATA\n',
], ids=['tribs-6', 'tribs-5'])
def test_read_grid_variables_leaves_out_a_variable_without_grids(content, tmp_path):
    path = _write(tmp_path / 'landcover.gdf', content)

    assert read_grid_variables(path) == [GridVariable('VH', 'Input/VH', 'asc')]


def test_read_station_data_names_tribs_6_columns_as_tribs_5_does(tmp_path):
    weather = _write(tmp_path / 'weather.mdf', 'Year,Month,Day,Hour,PA_mb,US_m/s\n2020,1,2,3,858.5,3.1\n')
    rain = _write(tmp_path / 'rain.mdf', 'Year,Month,Day,Hour,Rain_mm/hr\n2020,1,2,3,0.5\n')
    old = _write(tmp_path / 'old.mdf', 'Y\tM\tD\tH\tPA\tUS\n2020\t1\t2\t3\t858.5\t3.1\n')

    assert list(read_station_data(weather)) == ['Y', 'M', 'D', 'H', 'PA', 'US']
    assert list(read_station_data(rain)) == ['Y', 'M', 'D', 'H', 'R']
    assert read_station_data(weather).to_dict() == read_station_data(old).to_dict()


def test_find_data_files_drops_leading_folders_until_there_are_files(tmp_path):
    grid = _write(tmp_path / 'landcover' / 'VH0101202000.asc')
    later = _write(tmp_path / 'landcover' / 'VH0201202000.asc')
    station = _write(tmp_path / 'station.mdf')

    assert find_data_files(tmp_path, 'Input/landcover/VH', 'asc') == [grid, later]
    assert find_data_files(tmp_path, '../landcover/VH', '.asc') == [grid, later]
    assert find_data_files(tmp_path, 'Weather/station.mdf') == [station]
    assert find_data_files(tmp_path, 'Weather/other.mdf') == []


def test_grid_files_are_those_tribs_opens_for_the_base_name(tmp_path):
    names = ['f.asc', 'f0101202000.asc', 'f010120200030.asc', 'field.asc', 'f_2020.asc', 'f.asc.aux.xml', 'f.txt']
    for name in names:
        _write(tmp_path / name)

    def found(**kwargs):
        return [f.name for f in grid_files(tmp_path, 'f', 'asc', **kwargs)]

    assert found() == ['f.asc', 'f0101202000.asc', 'f010120200030.asc']
    assert found(with_time=True) == ['f0101202000.asc', 'f010120200030.asc']
    assert found(with_time=False) == ['f.asc']


def test_a_variable_does_not_take_the_grids_of_another_that_starts_with_its_name(tmp_path):
    _write(tmp_path / 'VH0101202000.asc')

    assert find_data_files(tmp_path, 'V', 'asc') == []


def test_a_base_path_can_be_a_folder_of_grids_named_by_their_time(tmp_path):
    grid = _write(tmp_path / 'landcover' / 'VH' / '0101202000.asc')
    path = _write(tmp_path / 'landcover' / 'landcover.gdf', GDF_HEADER + 'VH,Input/VH/,.asc\n')
    assert find_data_files(tmp_path / 'landcover', 'Input/VH/', 'asc') == [grid]

    repoint_data_files(path, tmp_path)

    assert path.read_text() == GDF_HEADER + 'VH,landcover/VH/,asc\n'
    assert missing_data_files(path, tmp_path) == []


def test_repoint_data_files_leads_to_the_files_from_the_model_folder(tmp_path):
    _write(tmp_path / 'Input' / 'VH.asc')
    _write(tmp_path / 'Input' / 'LA.asc')
    path = _write(tmp_path / 'Input' / 'landcover.gdf',
                  GDF_HEADER + 'VH,VH,asc\nLA,Input/LA,asc\nTF,NO_DATA,NO_DATA\nOT,gone/OT,asc\n')

    repoint_data_files(path, tmp_path)

    assert path.read_text() == GDF_HEADER + 'VH,Input/VH,asc\nLA,Input/LA,asc\nTF,NO_DATA,NO_DATA\nOT,gone/OT,asc\n'
    assert missing_data_files(path, tmp_path) == ['gone/OT']


def test_repoint_data_files_keeps_the_other_columns_of_a_station(tmp_path):
    _write(tmp_path / 'Weather' / 'a.mdf')
    path = _write(tmp_path / 'Weather' / 'stations.sdf', SDF_HEADER + '1,Met/a.mdf,3803086.73,344471.39,1569\n')

    repoint_data_files(path, tmp_path)

    assert path.read_text() == SDF_HEADER + '1,Weather/a.mdf,3803086.73,344471.39,1569\n'
    assert missing_data_files(path, tmp_path) == []


@pytest.mark.parametrize('name,expected', [('VH0101202000.asc', True), ('VH.asc', False), ('Ks_0-5cm.asc', False)])
def test_has_timestamp(name, expected):
    assert has_timestamp(name) is expected
