import pytest
from datetime import datetime
from tribs_adapter.io.util import datetime_from_str, parse_in_file


@pytest.mark.parametrize(
    's,expected', [
        (datetime(2004, 6, 1), datetime(2004, 6, 1)),
        ('06/01', '06/01'),
        ('06/01/2004', datetime(2004, 6, 1)),
        ('06/01/2004/00', datetime(2004, 6, 1, 0)),
        ('06/01/2004/00/30', datetime(2004, 6, 1, 0, 30)),
    ]
)
def test_datetime_from_str(s, expected):
    assert datetime_from_str(s) == expected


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


def test_parse_in_file_leaves_out_a_card_that_is_followed_by_the_next_card(tmp_path):
    in_file = tmp_path / 'model.in'
    in_file.write_text(
        'INPUTTIME:  time slice\nARCINFOFILENAME:  base name\nPOINTFILENAME:  points file\nmesh.points\n'
    )

    assert parse_in_file(in_file) == {'POINTFILENAME': 'mesh.points'}


def test_parse_in_file_leaves_out_a_card_that_is_followed_by_a_comment_or_the_end_of_the_file(tmp_path):
    in_file = tmp_path / 'model.in'
    in_file.write_text('GRAPHFILE:  reach file\n## End\nRUNTIME:  hours\n12\nRESTARTFILE:  file')

    assert parse_in_file(in_file) == {'RUNTIME': '12'}


def test_parse_in_file_keeps_a_value_that_starts_with_a_drive_letter(tmp_path):
    in_file = tmp_path / 'model.in'
    in_file.write_text('POINTFILENAME:  points file\nC:\\models\\mesh.points\n')

    assert parse_in_file(in_file) == {'POINTFILENAME': 'C:\\models\\mesh.points'}


@pytest.mark.parametrize('next_card_line', ['TIMESTEP:', 'TIMESTEP:  minutes', 'TIMESTEP:minutes'])
def test_parse_in_file_knows_the_next_card_with_or_without_a_space_after_the_colon(next_card_line, tmp_path):
    in_file = tmp_path / 'model.in'
    in_file.write_text(f'RUNTIME:  hours\n{next_card_line}\n3.75\n')

    assert parse_in_file(in_file) == {'TIMESTEP': '3.75'}


def test_parse_in_file_keeps_a_value_that_starts_with_a_drive_letter_and_a_forward_slash(tmp_path):
    in_file = tmp_path / 'model.in'
    in_file.write_text('POINTFILENAME:  points file\nC:/models/mesh.points\n')

    assert parse_in_file(in_file) == {'POINTFILENAME': 'C:/models/mesh.points'}
