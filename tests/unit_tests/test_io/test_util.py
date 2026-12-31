import pytest
from datetime import datetime, timedelta, timezone
from tribs_adapter.io.util import (
    datetime_from_str, parse_in_file, relink_station_data_files, relink_station_files
)


@pytest.mark.parametrize(
    's,expected', [
        (datetime(2004, 6, 1), datetime(2004, 6, 1)),
        ('06/01', '06/01'),
        ('06/01/2004', datetime(2004, 6, 1)),
        ('06/01/2004/00', datetime(2004, 6, 1, 0)),
        ('06/01/2004/00/30', datetime(2004, 6, 1, 0, 30)),
        # ISO 8601, as the app's forms and stored scenarios give it; a time zone is dropped
        ('2004-06-01T00:30:00', datetime(2004, 6, 1, 0, 30)),
        ('2004-06-01T07:00:00.000Z', datetime(2004, 6, 1, 7, 0)),
        ('2004-06-01T07:00:00+00:00', datetime(2004, 6, 1, 7, 0)),
        ('2004-06-01', datetime(2004, 6, 1)),
        (datetime(2004, 6, 1, 7, tzinfo=timezone.utc), datetime(2004, 6, 1, 7)),
        # the time is kept as it is written, not converted to UTC
        ('2004-06-01T00:30:00-07:00', datetime(2004, 6, 1, 0, 30)),
        (datetime(2004, 6, 1, 0, 30, tzinfo=timezone(timedelta(hours=-7))), datetime(2004, 6, 1, 0, 30)),
        ('not a date', 'not a date'),
        (None, None),
    ]
)
def test_datetime_from_str(s, expected):
    result = datetime_from_str(s)

    assert result == expected
    assert getattr(result, 'tzinfo', None) is None


def test_parse_in_file(input_files_dir):
    in_file_path = input_files_dir / 'salas.in'

    ret = parse_in_file(in_file_path)

    assert ret == {
        'STARTDATE': '06/01/2004/00',
        'RUNTIME': '700',
        'TIMESTEP': '3.75',
        'GWSTEP': '7.5',
        'METSTEP': '60.0',
        'ETISTEP': '60.0',
        'RAININTRVL': '1',
        'OPINTRVL': '1',
        'SPOPINTRVL': '10',
        'INTSTORMMAX': '8760',
        'RAINSEARCH': '2400',
        'BASEFLOW': '0.01',
        'VELOCITYCOEF': '0.5',
        'VELOCITYRATIO': '5',
        'KINEMVELCOEF': '0.1',
        'FLOWEXP': '0.0000001',
        'CHANNELROUGHNESS': '0.15',
        'CHANNELWIDTH': '10',
        'CHANNELWIDTHCOEFF': '1.0',
        'CHANNELWIDTHEXPNT': '0.3',
        'TLINKE': '2.5',
        'OPTMESHINPUT': '2',
        'RAINSOURCE': '2',
        'OPTEVAPOTRANS': '1',
        'OPTINTERCEPT': '2',
        'GFLUXOPTION': '2',
        'METDATAOPTION': '1',
        'CONVERTDATA': '0',
        'OPTBEDROCK': '0',
        'WIDTHINTERPOLATION': '0',
        'OPTGWFILE': '0',
        'OPTRUNON': '0',
        'INPUTDATAFILE': 'Output/voronoi/salas',
        'POINTFILENAME': 'Input/salas.points',
        'SOILTABLENAME': 'Input/salas.sdt',
        'SOILMAPNAME': 'Input/salas.soi',
        'LANDTABLENAME': 'Input/salas.ldt',
        'LANDMAPNAME': 'Input/salas.lan',
        'GWATERFILE': 'Input/salas.iwt',
        'RAINFILE': 'Rain/p',
        'RAINEXTENSION': 'txt',
        'DEPTHTOBEDROCK': '5',
        'BEDROCKFILE': 'Input/salas.brd',
        'HYDROMETSTATIONS': 'Weather/weatherC1601_2004.sdf',
        'HYDROMETGRID': 'Weather/',
        'HYDROMETCONVERT': 'Weather/',
        'HYDROMETBASENAME': 'Weather/weatherField',
        'GAUGESTATIONS': 'Rain/rainGauge.sdf',
        'OUTFILENAME': 'Output/voronoi/salas',
        'OUTHYDROFILENAME': 'Output/hyd/salas',
        'OUTHYDROEXTENSION': 'mrf',
        'RIBSHYDOUTPUT': '0',
        'NODEOUTPUTLIST': 'Input/Nodes/pNodes.dat',
        'HYDRONODELIST': 'Input/Nodes/hNodes.dat',
        'OUTLETNODELIST': 'Input/Nodes/oNodes.dat',
        'FORECASTMODE': '0',
        'RAINDISTRIBUTION': '0',
        'STOCHASTICMODE': '0',
        'PMEAN': '0.0',
        'STDUR': '0.0',
        'ISTDUR': '0.0',
        'SEED': '11',
        'PERIOD': '0',
        'MAXPMEAN': '0',
        'MAXSTDURMN': '0',
        'MAXISTDURMN': '0',
        'WEATHERTABLENAME': 'Input/pramsWG.T'
    }


CONDOR_MDF = '/var/lib/condor/execute/dir_1/srp_nldas_x/data/model/met/precip/precip_example_1.mdf'


@pytest.mark.parametrize(
    'data_path, expected_path, expected_changed', [
        pytest.param(CONDOR_MDF, 'Rain/precip_example_1.mdf', 1, id='absolute path'),
        pytest.param('precip_example_1.mdf', 'Rain/precip_example_1.mdf', 1, id='bare name'),
        pytest.param('C:\\temp\\precip_example_1.mdf', 'Rain/precip_example_1.mdf', 1, id='windows path'),
        pytest.param('Rain/precip_example_1.mdf', 'Rain/precip_example_1.mdf', 0, id='already in the folder'),
    ]
)
def test_relink_station_data_files(tmp_path, data_path, expected_path, expected_changed):
    sdf = tmp_path / 'precip_example.sdf'
    sdf.write_text(f'1 7\n1 {data_path} 3832756.15 440836.25 169 5 1434.79\n')

    changed = relink_station_data_files(sdf, 'Rain')

    assert changed == expected_changed
    assert sdf.read_text() == f'1 7\n1 {expected_path} 3832756.15 440836.25 169 5 1434.79\n'


def test_relink_station_data_files_with_model_root_changes_only_broken_rows(tmp_path):
    """With the model root given, a row whose path leads to a file is kept, and so is one that cannot be fixed."""
    weather = tmp_path / 'Weather'
    (weather / 'Nested').mkdir(parents=True)
    (weather / 'Nested' / 'nested.mdf').touch()
    (weather / 'moved.mdf').touch()
    sdf = weather / 'weather.sdf'
    rest = '34.3 3803086.73 106.6 344471.39 -6 720 13 1569'
    sdf.write_text(
        f'3 10\n'
        f'1 Weather/Nested/nested.mdf {rest}\n'
        f'2 /somewhere/else/moved.mdf {rest}\n'
        f'3 /somewhere/else/missing.mdf {rest}\n'
    )

    changed = relink_station_data_files(sdf, 'Weather', model_root=tmp_path)

    assert changed == 1
    assert sdf.read_text() == (
        f'3 10\n'
        f'1 Weather/Nested/nested.mdf {rest}\n'
        f'2 Weather/moved.mdf {rest}\n'
        f'3 /somewhere/else/missing.mdf {rest}\n'
    )


def test_relink_station_data_files_with_model_root_does_not_trust_an_absolute_path(tmp_path):
    """An absolute path that exists on this machine is still a path the exported model cannot use."""
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    (elsewhere / 'rain.mdf').touch()
    model_root = tmp_path / 'model'
    (model_root / 'Rain').mkdir(parents=True)
    (model_root / 'Rain' / 'rain.mdf').touch()
    sdf = model_root / 'Rain' / 'rain.sdf'
    sdf.write_text(f'1 7\n1 {elsewhere / "rain.mdf"} 3832756.15 440836.25 169 5 1434.79\n')

    changed = relink_station_data_files(sdf, 'Rain', model_root=model_root)

    assert changed == 1
    assert sdf.read_text() == '1 7\n1 Rain/rain.mdf 3832756.15 440836.25 169 5 1434.79\n'


def test_relink_station_files_repairs_the_station_files_in_each_model_folder(tmp_path):
    for folder, sdf_name, mdf_name in [('Rain', 'precip.sdf', 'precip_1.mdf'), ('Weather', 'met.sdf', 'met_1.mdf')]:
        (tmp_path / folder).mkdir()
        (tmp_path / folder / mdf_name).write_text('data')
        (tmp_path / folder / sdf_name).write_text(f'1 12\n1 /var/lib/condor/execute/dir_1/{mdf_name} 1.0 2.0\n')
    # A station file in the model folder itself, and one whose row already leads to its data file, are left alone
    (tmp_path / 'top.sdf').write_text('1 12\n1 /var/lib/condor/execute/dir_1/precip_1.mdf 1.0 2.0\n')
    (tmp_path / 'Rain' / 'good.sdf').write_text('1 12\n1 Rain/precip_1.mdf 1.0 2.0\n')

    changed = relink_station_files(tmp_path)

    assert changed == 2
    assert (tmp_path / 'Rain' / 'precip.sdf').read_text() == '1 12\n1 Rain/precip_1.mdf 1.0 2.0\n'
    assert (tmp_path / 'Weather' / 'met.sdf').read_text() == '1 12\n1 Weather/met_1.mdf 1.0 2.0\n'
    assert '/var/lib/condor' in (tmp_path / 'top.sdf').read_text()
    assert (tmp_path / 'Rain' / 'good.sdf').read_text() == '1 12\n1 Rain/precip_1.mdf 1.0 2.0\n'
