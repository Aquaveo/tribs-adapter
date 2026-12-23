"""Scenarios and realizations of tRIBS 6 models, and how they live beside the ones stored for tRIBS 5.x."""
import shutil
import warnings
from types import SimpleNamespace

import pytest

from tribs_adapter.common.dataset_types import DatasetTypes
from tribs_adapter.io import input_file as tribs_6
from tribs_adapter.io.input_file import InputFileError, LegacyInputFileError
from tribs_adapter.io.legacy import input_file as tribs_5
from tribs_adapter.resources import Dataset, Realization, Scenario


@pytest.fixture
def salas_6_model(files_dir, tmp_path):
    """A copy of the tRIBS 6 salas model, with a snow parameter file added."""
    model_root = tmp_path / 'salas_v6'
    shutil.copytree(files_dir / 'models' / 'salas_v6', model_root)
    (model_root / 'Input' / 'snow.spf').write_text('MIN_SNOW_TEMP -50.0\n')
    in_file = model_root / 'salas.in'
    in_file.write_text(_with_card_value(in_file.read_text(), 'SNOWFILENAME', 'Input/snow.spf'))
    return model_root


def _with_card_value(in_text, card, value):
    """The input file text with the value line of the card replaced."""
    lines = in_text.splitlines()
    card_line = next(i for i, line in enumerate(lines) if line.startswith(f'{card}:'))
    lines[card_line + 1] = value
    return '\n'.join(lines) + '\n'


def _new_scenario(db_session, project, input_file=None):
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', category=UserWarning)
        return Scenario.new(
            session=db_session,
            name='Test Scenario',
            description='Test Scenario Description',
            created_by='_staff',
            project=project,
            srid=26913 if input_file else None,
            input_file=input_file,
        )


def test_a_new_scenario_is_a_tribs_6_scenario(db_session, project_with_fdb):
    scenario = _new_scenario(db_session, project_with_fdb)

    assert scenario.tribs_version == 6
    assert type(scenario.input_file) is tribs_6.tRIBSInput


def test_a_tribs_6_model_uploads_with_its_files_as_datasets(db_session, project_with_fdb, salas_6_model):
    scenario = _new_scenario(db_session, project_with_fdb, salas_6_model / 'salas.in')

    assert scenario.tribs_version == 6
    datasets = {dataset.name: dataset for dataset in scenario.linked_datasets}
    assert sorted(datasets) == [
        'Groundwater Grid', 'Hydromet Station Data', 'Land Use Grid', 'Land Use Reclassification Table',
        'Node Output List', 'Point File', 'Radar Rainfall Grids', 'Snow Parameter File', 'Soil Grid',
        'Soil Reclassification Table',
    ]
    snow = datasets['Snow Parameter File']
    assert snow.dataset_type == DatasetTypes.TRIBS_SNOW_PARAMS
    assert scenario.input_file.get_value('SNOWFILENAME').resource_id == snow.id
    assert scenario.input_file.get_value('SNOWFILENAME').file_collection_paths == ['snow.spf']


def test_a_station_file_brings_the_data_files_it_names(db_session, project_with_fdb, salas_6_model):
    scenario = _new_scenario(db_session, project_with_fdb, salas_6_model / 'salas.in')

    stations = scenario.input_file.get_value('HYDROMETSTATIONS')
    assert sorted(stations.file_collection_paths) == ['weather.mdf', 'weather.sdf']


def test_a_tribs_5_input_file_is_refused_with_the_cards_that_give_it_away(db_session, project_with_fdb, files_dir):
    with pytest.raises(LegacyInputFileError) as refused:
        _new_scenario(db_session, project_with_fdb, files_dir / 'models' / 'salas' / 'salas.in')

    cards = ['OPTINTERCEPT 2', 'CONVERTDATA', 'STOCHASTICMODE', 'FORECASTMODE', 'OUTHYDROFILENAME']
    assert refused.value.cards == cards
    assert '"salas.in" is a tRIBS 5 input file' in str(refused.value)
    assert ', '.join(cards) in str(refused.value)


def test_a_file_that_cannot_be_read_fails_the_upload_and_names_the_card(db_session, project_with_fdb, salas_6_model):
    (salas_6_model / 'Weather' / 'weather.sdf').write_bytes(b'\xff\xfe\x00not text')

    datasets_before = db_session.query(Dataset).count()

    with pytest.raises(InputFileError, match='"Weather/weather.sdf", the file given for HYDROMETSTATIONS'):
        _new_scenario(db_session, project_with_fdb, salas_6_model / 'salas.in')

    assert db_session.query(Dataset).count() == datasets_before


def test_a_tribs_5_station_file_in_a_tribs_6_model_fails_the_upload(db_session, project_with_fdb, salas_6_model):
    (salas_6_model / 'Weather' / 'weather.sdf').write_text('1 1\n1 Weather/weather.mdf 34.36 -106.69 344471 1569 9\n')

    datasets_before = db_session.query(Dataset).count()

    with pytest.raises(InputFileError, match='line 2 of "weather.sdf" .* A tRIBS 5 .sdf file must be converted'):
        _new_scenario(db_session, project_with_fdb, salas_6_model / 'salas.in')

    assert db_session.query(Dataset).count() == datasets_before


def test_a_scenario_stored_before_the_upgrade_is_tribs_5_and_keeps_its_hydrograph_output_card(
    scenario_with_input, files_dir
):
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    attributes = scenario.attributes
    del attributes['tribs_version']  # scenarios stored before the upgrade carry no version
    scenario.attributes = attributes
    assert 'tribs_version' not in scenario.attributes

    assert scenario.tribs_version == 5
    assert type(scenario.input_file) is tribs_5.tRIBSInput
    assert scenario.input_file.get_value('OUTHYDROFILENAME').path == 'Output/hyd/salas'
    assert scenario.input_file.get_value('POINTFILENAME').resource_id is not None


def test_the_model_given_decides_the_version(minimal_scenario):
    minimal_scenario.input_file = tribs_5.tRIBSInput()
    assert minimal_scenario.tribs_version == 5

    minimal_scenario.input_file = tribs_6.tRIBSInput()

    assert minimal_scenario.tribs_version == 6
    assert type(minimal_scenario.input_file) is tribs_6.tRIBSInput


def test_a_scenario_without_an_input_file_has_none(minimal_scenario):
    assert minimal_scenario.input_file is None
    assert minimal_scenario.tribs_version == 5


def test_input_file_refuses_what_is_not_an_input_file_model(minimal_scenario):
    with pytest.raises(ValueError, match='must be an instance of tRIBSInput'):
        minimal_scenario.input_file = {'file_name': 'salas.in'}


@pytest.mark.parametrize('card', ['SNOWFILENAME', 'RSPARAMFILE', 'DYNVARFILE'])
def test_linking_a_dataset_to_a_card_tribs_6_added_sets_the_card_and_its_path(
    card, db_session, project_with_fdb, dataset_with_files
):
    scenario = _new_scenario(db_session, project_with_fdb)
    first_file = [f for f in dataset_with_files.file_collection_client.files if '__meta__' not in f][0]

    scenario.link_dataset(dataset_with_files, card)

    linked = scenario.input_file.get_value(card)
    assert linked.resource_id == dataset_with_files.id
    assert linked.path == f'Input/{first_file.split("/")[-1]}'
    assert scenario.tribs_version == 6


@pytest.mark.parametrize('card,files,path', [
    ('DEMFILE', ['dem.asc'], 'Input/dem.asc'), ('CHANNELWIDTHFILE', ['width.txt'], 'Input/width.txt'),
    ('RESDATA', ['res.eds'], 'Input/res.eds'), ('GRAPHFILE', ['mesh.reach'], 'Input/mesh.reach'),
    ('RESTARTDIR', ['restart.0'], 'Restart'), ('RESTARTFILE', ['restart.0'], 'Restart/restart.0'),
    ('RAINFILE', ['rain0531200418.txt'], 'Rain/rain'),
    ('RAINFILE', ['p0531200418.txt.aux.xml', 'p0531200418.txt'], 'Rain/p'),
    ('HYDROMETGRID', ['TA0101202000.asc', 'weather.gdf'], 'Weather/weather.gdf'),
])
def test_the_path_of_a_linked_dataset(card, files, path, minimal_scenario):
    dataset = SimpleNamespace(file_collection_client=SimpleNamespace(files=files))

    assert minimal_scenario.validate_link_dataset_path(dataset, card) == path


def test_linking_a_dataset_to_a_card_tribs_6_does_not_have_links_nothing(
    db_session, project_with_fdb, dataset_with_files
):
    scenario = _new_scenario(db_session, project_with_fdb)

    with pytest.raises(KeyError, match='ARCINFOFILENAME'):
        scenario.link_dataset(dataset_with_files, 'ARCINFOFILENAME')

    assert scenario.linked_datasets == []


def test_updating_the_input_file_of_a_stored_tribs_5_scenario_keeps_it_tribs_5(scenario_with_input, files_dir,
                                                                               monkeypatch):
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    monkeypatch.undo()  # as in production: Scenario's own input file model is the tRIBS 6 one

    scenario.update_input_file({'run_parameters': {'time_variables': {'RUNTIME': 48}}})

    assert scenario.tribs_version == 5
    assert scenario.input_file.run_parameters.time_variables.RUNTIME == 48
    assert scenario.input_file.get_value('POINTFILENAME').resource_id is not None


def _new_realization(db_session, scenario, model_root):
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', category=UserWarning)
        return Realization.new(
            session=db_session, name='Run', description='A run', created_by='_staff', scenario=scenario,
            model_root=model_root,
        )


def test_a_realization_of_a_tribs_6_scenario_is_tribs_6(db_session, project_with_fdb, salas_6_model):
    scenario = _new_scenario(db_session, project_with_fdb, salas_6_model / 'salas.in')

    realization = _new_realization(db_session, scenario, salas_6_model)

    assert realization.tribs_version == 6
    assert type(realization.input_file) is tribs_6.tRIBSInput
    assert realization.input_file.get_value('SNOWFILENAME').resource_id == scenario.input_file.get_value(
        'SNOWFILENAME'
    ).resource_id


def test_the_version_is_serialized_with_the_scenario_and_the_realization(db_session, project_with_fdb, salas_6_model):
    scenario = _new_scenario(db_session, project_with_fdb, salas_6_model / 'salas.in')
    realization = _new_realization(db_session, scenario, salas_6_model)

    serialized = [scenario.serialize(), realization.serialize()]

    assert [resource['tribs_version'] for resource in serialized] == [6, 6]
    assert all('tribs_version' not in resource['attributes'] for resource in serialized)


def test_the_version_of_a_stored_tribs_5_scenario_is_serialized(scenario_with_input, files_dir):
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')

    assert scenario.serialize()['tribs_version'] == 5


def test_a_realization_of_a_stored_tribs_5_scenario_is_tribs_5(db_session, scenario_with_input, files_dir):
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')

    realization = _new_realization(db_session, scenario, files_dir / 'models' / 'salas')

    assert realization.tribs_version == 5
    assert realization.input_file.get_value('OUTHYDROFILENAME').file_database_paths
