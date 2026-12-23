"""Run assembly: a model folder tRIBS 6 can run, from a scenario."""
import shutil
import warnings
from datetime import datetime

import pytest

from tribs_adapter.io.file_paths import FileDatabasePath
from tribs_adapter.io.input_file import InputFileError, tRIBSInput
from tribs_adapter.io.legacy import tRIBSInput as tRIBS5Input
from tribs_adapter.resources import Dataset, Scenario
from tribs_adapter.workflows.run_simulation.assembly import assemble_model, mesh_center

LOCATION_CARDS = ('UTCOFFSET', 'CENTROIDLAT', 'CENTROIDLONG')


@pytest.fixture
def salas(files_dir, tmp_path):
    """A copy of the tRIBS 6 salas model that a test can change before it is uploaded."""
    return shutil.copytree(files_dir / 'models' / 'salas_v6', tmp_path / 'salas_v6')


@pytest.fixture
def upload(db_session, project_with_fdb):
    """Upload a model folder as the scenario "Salas run"."""
    def _upload(model_root):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', category=UserWarning)
            return Scenario.new(
                session=db_session, name='Salas run', description='', created_by='_staff', project=project_with_fdb,
                srid=26913, input_file=model_root / 'salas.in',
            )

    return _upload


@pytest.fixture
def run_dir(tmp_path):
    path = tmp_path / 'run'
    path.mkdir()
    return path


def _set_cards(scenario, **cards):
    input_file = scenario.input_file
    for card, value in cards.items():
        input_file.set_value(card, value)
    scenario.input_file = input_file


def test_assemble_writes_the_model_as_uploaded(db_session, salas, upload, run_dir):
    scenario = upload(salas)

    assemble_model(db_session, scenario, run_dir)

    model_files = {str(p.relative_to(salas)) for p in salas.rglob('*') if p.is_file()} - {'README.md', 'salas.in'}
    assembled = {str(p.relative_to(run_dir)) for p in run_dir.rglob('*') if p.is_file()}
    assert assembled == model_files | {'tRIBS.in'}
    assert (run_dir / 'Weather' / 'weather.sdf').read_text() == (salas / 'Weather' / 'weather.sdf').read_text()
    assert (run_dir / 'Output' / 'voronoi').is_dir()
    assert not (run_dir / 'Output' / 'hyd').exists()


def test_assemble_sets_the_cards_of_a_parallel_run(db_session, salas, upload, run_dir):
    scenario = upload(salas)
    _set_cards(scenario, GRAPHFILE='Output/Mesh/old.reach', GRAPHOPTION=2)

    assemble_model(db_session, scenario, run_dir)

    written = tRIBSInput.from_input_file(run_dir / 'tRIBS.in')
    assert written.modes.parallel.PARALLELMODE == 1
    assert written.modes.parallel.GRAPHOPTION == 2  # the scenario's own
    assert written.modes.parallel.GRAPHFILE.path == ''  # tRIBS partitions the mesh for its processes
    assert written.get_value('OUTFILENAME').path == 'Output/voronoi/Salas_run'
    # Realization.init finds the output with the scenario's card
    assert scenario.input_file.get_value('OUTFILENAME').path == 'Output/voronoi/Salas_run'
    assert scenario.input_file.get_value('GRAPHFILE').path == 'Output/Mesh/old.reach'


def test_assemble_keeps_the_location_of_the_model(db_session, salas, upload, run_dir):
    scenario = upload(salas)

    assemble_model(db_session, scenario, run_dir)

    assert [scenario.input_file.get_value(card) for card in LOCATION_CARDS] == [-6, 34.35922, -106.69112]


def test_assemble_fills_the_location_from_the_mesh(db_session, salas, upload, run_dir):
    scenario = upload(salas)
    _set_cards(scenario, **{card: None for card in LOCATION_CARDS})

    assemble_model(db_session, scenario, run_dir)

    utc_offset, latitude, longitude = (scenario.input_file.get_value(card) for card in LOCATION_CARDS)
    assert utc_offset == -6  # New Mexico in June, STARTDATE
    assert (latitude, longitude) == pytest.approx((34.31, -106.58), abs=0.01)


def test_assemble_fills_only_the_location_cards_that_are_not_set(db_session, salas, upload, run_dir):
    scenario = upload(salas)
    _set_cards(scenario, CENTROIDLAT=None)

    assemble_model(db_session, scenario, run_dir)

    utc_offset, latitude, longitude = (scenario.input_file.get_value(card) for card in LOCATION_CARDS)
    assert (utc_offset, longitude) == (-6, -106.69112)
    assert latitude == pytest.approx(34.31, abs=0.01)


def test_assemble_shortens_a_runtime_past_the_weather_data(db_session, salas, upload, run_dir):
    scenario = upload(salas)
    _set_cards(scenario, STARTDATE=datetime(2004, 6, 30), RUNTIME=100)

    assemble_model(db_session, scenario, run_dir)

    assert scenario.input_file.get_value('RUNTIME') == 23
    assert tRIBSInput.from_input_file(run_dir / 'tRIBS.in').get_value('RUNTIME') == 23


def test_assemble_refuses_a_tribs_5_scenario(db_session, project_with_fdb, run_dir):
    scenario = Scenario.new(db_session, 'Old', '', '_staff', project=project_with_fdb)
    scenario.input_file = tRIBS5Input()

    with pytest.raises(ValueError, match='"Old" was made for tRIBS 5 and cannot be run with tRIBS 6'):
        assemble_model(db_session, scenario, run_dir)

    assert list(run_dir.iterdir()) == []


@pytest.mark.parametrize('option,value,card', [
    ('RAINSOURCE', 2, 'GAUGESTATIONS'), ('RAINSOURCE', 1, 'RAINFILE'), ('RAINSOURCE', 1, 'RAINEXTENSION'),
    ('METDATAOPTION', 1, 'HYDROMETSTATIONS'), ('METDATAOPTION', 2, 'HYDROMETGRID'), ('OPTBEDROCK', 1, 'BEDROCKFILE'),
    ('OPTMESHINPUT', 1, 'INPUTDATAFILE'), ('OPTMESHINPUT', 2, 'POINTFILENAME'), ('OPTLANDUSE', 1, 'LUGRID'),
    ('OPTLANDUSE', 2, 'LUGRID'), ('OPTSOILTYPE', 1, 'SCGRID'), ('OPTRADSHELT', 1, 'DEMFILE'),
    ('OPTRADSHELT', 3, 'DEMFILE'), ('OPTRESERVOIR', 1, 'RESPOLYGONID'), ('OPTRESERVOIR', 1, 'RESDATA'),
])
def test_assemble_names_a_card_an_option_needs(option, value, card, db_session, salas, upload, run_dir):
    scenario = upload(salas)
    _set_cards(scenario, **{option: value, card: '' if card == 'RAINEXTENSION' else FileDatabasePath()})

    with pytest.raises(ValueError, match=rf'no value for: .*{card} \(needed for {option} = {value}\)'):
        assemble_model(db_session, scenario, run_dir)


@pytest.mark.parametrize('card', ['SOILTABLENAME', 'SOILMAPNAME', 'LANDTABLENAME', 'LANDMAPNAME', 'GWATERFILE'])
def test_assemble_names_a_card_every_run_needs(card, db_session, salas, upload, run_dir):
    scenario = upload(salas)
    _set_cards(scenario, **{card: FileDatabasePath()})

    with pytest.raises(ValueError, match=rf'no value for: {card} \(needed for every run\)'):
        assemble_model(db_session, scenario, run_dir)


def test_assemble_needs_the_interval_of_restart_files_it_writes(db_session, salas, upload, run_dir):
    scenario = upload(salas)
    _set_cards(scenario, RESTARTMODE=1, RESTARTINTRVL=None)

    with pytest.raises(ValueError, match='RESTARTINTRVL'):
        assemble_model(db_session, scenario, run_dir)


@pytest.mark.parametrize('option', ['METDATAOPTION', 'GFLUXOPTION'])
def test_assemble_refuses_options_evapotranspiration_does_not_run_with(option, db_session, salas, upload, run_dir):
    scenario = upload(salas)
    _set_cards(scenario, **{option: 0})

    with pytest.raises(ValueError, match=f'{option} cannot be 0 with OPTEVAPOTRANS = 1'):
        assemble_model(db_session, scenario, run_dir)


@pytest.mark.parametrize('card,path', [('GWATERFILE', 'Input/gone.iwt'), ('RAINFILE', 'Rain/gone')])
def test_assemble_refuses_a_file_that_is_not_in_the_scenario(card, path, db_session, salas, upload, run_dir):
    scenario = upload(salas)
    _set_cards(scenario, **{card: path})

    with pytest.raises(InputFileError, match=f'The {card} file "{path}" is not in the files of the scenario'):
        assemble_model(db_session, scenario, run_dir)


def test_assemble_does_not_read_the_weather_of_a_run_without_evapotranspiration(db_session, salas, upload, run_dir):
    scenario = upload(salas)
    _replace_stored_file(db_session, scenario, 'HYDROMETSTATIONS', '.mdf', 'Y M D H PA\n1990 6 1 0 1\n1990 6 2 0 1\n')
    _set_cards(scenario, OPTEVAPOTRANS=0, RUNTIME=5000)

    assemble_model(db_session, scenario, run_dir)

    assert scenario.input_file.get_value('RUNTIME') == 5000


@pytest.mark.parametrize('content,message', [
    ('0\n', 'Could not read the nodes of "salas.points", the POINTFILENAME file'),
    ('1\nnot a node\n', 'Could not read the nodes of "salas.points", the POINTFILENAME file'),
])
def test_assemble_says_which_mesh_file_it_cannot_read(content, message, db_session, salas, upload, run_dir):
    scenario = upload(salas)
    _replace_stored_file(db_session, scenario, 'POINTFILENAME', '.points', content)
    _set_cards(scenario, UTCOFFSET=None)

    with pytest.raises(InputFileError, match=message):
        assemble_model(db_session, scenario, run_dir)


def test_mesh_center_of_a_tin(db_session, salas, upload):
    folder = salas / 'Mesh'
    folder.mkdir()
    (folder / 'tin.nodes').write_text('0\n2\n354000 3796000 1 0\n355000 3797000 2 0\n')
    in_file = salas / 'salas.in'
    lines = in_file.read_text().splitlines()
    for card, value in (('INPUTDATAFILE', 'Mesh/tin'), ('OPTMESHINPUT', '1')):
        lines[next(i for i, line in enumerate(lines) if line.startswith(f'{card}:')) + 1] = value
    in_file.write_text('\n'.join(lines) + '\n')

    assert mesh_center(db_session, upload(salas)) == pytest.approx((-106.58, 34.30), abs=0.01)


def _replace_stored_file(db_session, scenario, card, suffix, content):
    """Change a file of the dataset of a card, as a dataset of another format would have it."""
    dataset = db_session.query(Dataset).get(scenario.input_file.get_value(card).resource_id)
    client = dataset.file_collection_client
    name = next(f for f in client.files if f.endswith(suffix))
    with open(f'{client.path}/{name}', 'w') as f:
        f.write(content)


@pytest.mark.parametrize('suffix,content,message', [
    ('.sdf', '1 10\n1 Weather/weather.mdf 34.3 3803086.73 106.6 344471.39 -6 720 13 1569\n', 'tRIBS 5 .sdf file'),
    ('.sdf', 'ID,DataFile,Northing,Easting,Elevation\n1,Weather/gone.mdf,1,2,3\n', 'missing: Weather/gone.mdf'),
    ('.mdf', 'Y M D H PA\n2004 6 1 0 1013\n2004 6 30 0 1013\n', 'in the tRIBS 5 format .*: Weather/weather.mdf'),
])
def test_assemble_refuses_station_files_tribs_6_cannot_read(suffix, content, message, db_session, salas, upload,
                                                            run_dir):
    scenario = upload(salas)
    _replace_stored_file(db_session, scenario, 'HYDROMETSTATIONS', suffix, content)

    with pytest.raises(InputFileError, match=message):
        assemble_model(db_session, scenario, run_dir)


def test_a_failed_assembly_leaves_the_scenario_as_it_was(db_session, salas, upload, run_dir):
    scenario = upload(salas)
    _set_cards(scenario, RUNTIME=10000, UTCOFFSET=None)
    db_session.commit()
    _replace_stored_file(db_session, scenario, 'HYDROMETSTATIONS', '.sdf',
                         'ID,DataFile,Northing,Easting,Elevation\n1,Weather/gone.mdf,1,2,3\n')

    with pytest.raises(InputFileError):
        assemble_model(db_session, scenario, run_dir)

    assert scenario.input_file.get_value('RUNTIME') == 10000
    assert scenario.input_file.get_value('UTCOFFSET') is None
    assert scenario.input_file.get_value('OUTFILENAME').path == 'Output/voronoi/salas'


def _add_land_use_grids(model_root, option, names):
    """Give the model land use grids of variable VH, described by a file in the same folder."""
    grids = model_root / 'Input' / 'landcover'
    grids.mkdir()
    (grids / 'landcover.gdf').write_text('Variable,BasePath,FileExtension\nVH,Input/landcover/VH,asc\n')
    for name in names:
        (grids / name).write_text('grid')
    in_file = model_root / 'salas.in'
    lines = in_file.read_text().splitlines()
    for card, value in (('LUGRID', 'Input/landcover/landcover.gdf'), ('OPTLANDUSE', str(option))):
        lines[next(i for i, line in enumerate(lines) if line.startswith(f'{card}:')) + 1] = value
    in_file.write_text('\n'.join(lines) + '\n')


@pytest.mark.parametrize('option,names,expected', [
    (1, ['VH.asc'], ['VH0601200400.asc']),
    (1, ['VH0601200400.asc', 'VH0615200400.asc'], ['VH0601200400.asc', 'VH0615200400.asc']),
    (2, ['VH.asc'], ['VH.asc']),
], ids=['dynamic-without-time', 'dynamic-over-time', 'static'])
def test_assemble_names_land_use_grids_as_tribs_reads_them(option, names, expected, db_session, salas, upload, run_dir):
    _add_land_use_grids(salas, option, names)
    scenario = upload(salas)

    assemble_model(db_session, scenario, run_dir)

    grids = run_dir / 'Input' / 'landcover'
    assert sorted(p.name for p in grids.glob('*.asc')) == expected
    assert 'VH,Input/landcover/VH,asc' in (grids / 'landcover.gdf').read_text()


def test_assemble_refuses_static_land_use_grids_with_a_time_in_their_name(db_session, salas, upload, run_dir):
    _add_land_use_grids(salas, 2, ['VH0601200400.asc'])
    scenario = upload(salas)

    with pytest.raises(InputFileError, match=r'missing \(without a time in their name\): Input/landcover/VH'):
        assemble_model(db_session, scenario, run_dir)


def test_assemble_refuses_a_land_use_variable_without_grids(db_session, salas, upload, run_dir):
    _add_land_use_grids(salas, 1, ['VH.asc'])
    with (salas / 'Input' / 'landcover' / 'landcover.gdf').open('a') as f:
        f.write('TF,NO_DATA,NO_DATA\n')
    scenario = upload(salas)

    with pytest.raises(InputFileError, match='LUGRID file "landcover.gdf" has no grids for TF'):
        assemble_model(db_session, scenario, run_dir)
