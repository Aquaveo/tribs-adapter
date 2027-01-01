import json
import datetime
import shutil
from pathlib import Path
from unittest import mock
from uuid import UUID, uuid4

import pytest
import pydantic
from pytest_unordered import unordered
from sqlalchemy.orm import object_session

from tribs_adapter.app_users import TribsOrganization
from tribs_adapter.resources import Scenario, Dataset, Project, Realization
from tribs_adapter.services.tribs_spatial_manager import TribsSpatialManager
from tribs_adapter.io.input_file import FileDatabasePath, FileDatabasePathCollection
from .scenario_data import (
    expected_datasets_salas, expected_file_fields_salas, expected_datasets_examplebasin,
    expected_file_fields_examplebasin, expected_datasets_salas_issues, expected_file_fields_salas_issues
)
from .serialization_data import serialized_project, replace_random_vals, replace_random_vals_str


def test_scenario_project_property(db_session, minimal_project, minimal_scenario):
    minimal_scenario.project = minimal_project
    db_session.add(minimal_scenario)
    db_session.commit()

    scenario = db_session.query(Scenario).one()
    project = scenario.project
    assert scenario.project == project

    # test new project replaces old project
    new_project = Project(name='New Project')
    scenario.project = new_project
    assert scenario.project == new_project
    assert scenario.project != project

    db_session.delete(scenario)
    db_session.delete(project)


def test_scenario_project_property_invalid(minimal_scenario):
    with pytest.raises(ValueError):
        minimal_scenario.project = 'not-a-project'


def test_realizations_methods(db_session, minimal_project, minimal_scenario, minimal_realization):
    minimal_scenario.project = minimal_project

    # scenario.add_realization
    minimal_scenario.add_realization(minimal_realization)
    db_session.add(minimal_scenario)
    db_session.commit()

    scenario = db_session.query(Scenario).one()
    realization = db_session.query(Realization).one()

    # scenario.realizations
    assert len(scenario.realizations) == 1
    assert scenario.realizations[0] == realization

    # scenario.get_realization
    assert scenario.get_realization(realization.id) == realization

    # scenario.remove_realization
    scenario.remove_realization(realization)
    db_session.commit()
    assert len(scenario.realizations) == 0

    db_session.delete(scenario)
    db_session.delete(realization)
    db_session.delete(minimal_project)


def test_scenario_realizations_methods_validation(minimal_scenario):
    with pytest.raises(ValueError):
        minimal_scenario.add_realization('not-a-realization')

    with pytest.raises(ValueError):
        minimal_scenario.remove_realization('not-a-realization')


# Test cases
salas_in = ('salas/salas.in', expected_file_fields_salas, expected_datasets_salas, 5)
examplebasin_in = ('examplebasin/examplebasin.in', expected_file_fields_examplebasin, expected_datasets_examplebasin, 1)
salas_issues = ('salas_issues/salas_issues.in', expected_file_fields_salas_issues, expected_datasets_salas_issues, 8)


def scenario_asserts_and_cleanup(
    scenario_id, input_file, expected_file_fields, expected_datasets, expected_warnings, db_session, project_with_fdb,
    recwarn
):
    assert scenario_id is not None
    assert len(recwarn) == expected_warnings

    scenario = db_session.query(Scenario).get(scenario_id)

    assert scenario.project is project_with_fdb
    assert len(scenario.get_linked(of_type=Dataset)) == len(expected_datasets)

    assert scenario.input_file is not None
    assert scenario.input_file.file_name in input_file

    for card, f in scenario.input_file.files():
        expected = expected_file_fields[card]
        try:
            if isinstance(f, FileDatabasePath):
                assert isinstance(f.resource_id, UUID) is expected['has_resource_id']  # True => has UUID
                assert isinstance(f.file_collection_id, UUID) is expected['has_file_collection_id']  # True => has UUID
                assert f.file_collection_paths == unordered(expected['file_collection_paths'])
            elif isinstance(f, FileDatabasePathCollection):
                assert f.file_database_paths == unordered(expected['file_database_paths'])
            assert f.path == expected['path']
        except (AssertionError, KeyError):
            print(f'Failed on card {card}')
            raise

    for dataset, expected_dataset in zip(
        sorted(scenario.get_linked(of_type=Dataset), key=lambda d: d.name),
        sorted(expected_datasets, key=lambda e: e['name'])
    ):
        assert dataset.name == expected_dataset['name']
        assert dataset.description == expected_dataset['description']
        assert dataset.dataset_type == expected_dataset['type']
        # Spatial datasets get the scenario's srid; grid data (land use, soil) included, whose layers need it
        assert dataset.srid == (26913 if dataset.dataset_type in Dataset.SpatialDatasetTypes else None)
        if dataset.dataset_type == Dataset.DatasetTypes.TRIBS_GRID_DATA:
            assert dataset.srid == 26913
        assert scenario in dataset.get_linked(of_type=Scenario)
        db_session.delete(dataset)

    db_session.delete(scenario)
    db_session.commit()


@pytest.mark.parametrize(
    'input_file,expected_file_fields,expected_datasets,expected_warnings', [salas_in, examplebasin_in, salas_issues]
)
def test_scenario_new(
    input_file,
    expected_file_fields,
    expected_datasets,
    expected_warnings,
    db_session,
    project_with_fdb,
    files_dir,
    recwarn,
):
    input_file_path = files_dir / 'models' / input_file

    ret = Scenario.new(
        session=db_session,
        name='Test Scenario',
        description='Test Scenario Description',
        created_by='_staff',
        project=project_with_fdb,
        srid=26913,
        input_file=input_file_path,
    )

    scenario_asserts_and_cleanup(
        ret.id, input_file, expected_file_fields, expected_datasets, expected_warnings, db_session, project_with_fdb,
        recwarn
    )


def test_scenario_new_input_file_dne(db_session, project_with_fdb, files_dir):
    input_file_path = files_dir / 'models' / 'dne' / 'does_not_exist.dne'

    with pytest.raises(FileNotFoundError):
        Scenario.new(
            session=db_session,
            name='Test Scenario',
            description='Test Scenario Description',
            created_by='_staff',
            project=project_with_fdb,
            srid=26913,
            input_file=input_file_path,
        )


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_new_input_file_str_path(db_session, project_with_fdb, files_dir):
    input_file_path = str(files_dir / 'models' / 'salas' / 'salas.in')

    scenario = Scenario.new(
        session=db_session,
        name='Test Scenario',
        description='Test Scenario Description',
        created_by='_staff',
        project=project_with_fdb,
        srid=26913,
        input_file=input_file_path,
    )

    assert scenario.id is not None

    for dataset in scenario.get_linked(of_type=Dataset):
        db_session.delete(dataset)

    db_session.delete(scenario)
    db_session.commit()


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_new_srid_required(db_session, project_with_fdb, files_dir):
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'

    with pytest.raises(ValueError):
        Scenario.new(
            session=db_session,
            name='Test Scenario',
            description='Test Scenario Description',
            created_by='_staff',
            project=project_with_fdb,
            srid=None,  # SRID is required when input file provided
            input_file=input_file_path,
        )


def test_scenario_new_rollback(db_session, project_with_fdb, files_dir):
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'
    with mock.patch.object(Scenario, 'init', side_effect=RuntimeError('Test Rollback')) as mock_init:
        with pytest.raises(RuntimeError) as exc:
            Scenario.new(
                session=db_session,
                name='Test Scenario',
                description='Test Scenario Rollback',
                created_by='_staff',
                project=project_with_fdb,
                srid=26913,
                input_file=input_file_path,
            )

    assert exc.value.args[0] == 'Test Rollback'
    mock_init.assert_called_once()
    secnario = db_session.query(Scenario) \
        .filter(Scenario.description == 'Test Scenario Rollback') \
        .one_or_none()
    assert secnario is None


@pytest.mark.parametrize(
    'input_file,expected_file_fields,expected_datasets,expected_warnings', [salas_in, examplebasin_in, salas_issues]
)
def test_scenario_init(
    input_file,
    expected_file_fields,
    expected_datasets,
    expected_warnings,
    db_session,
    project_with_fdb,
    files_dir,
    recwarn,
):
    input_file_path = files_dir / 'models' / input_file
    scenario = Scenario()
    scenario.name = 'Test Scenario'
    scenario.description = 'Test Scenario Init'
    scenario.created_by = '_staff'
    db_session.add(scenario)
    db_session.commit()
    mock_sm = mock.MagicMock(spec=TribsSpatialManager)

    scenario.init(
        project=project_with_fdb,
        srid=26913,
        input_file=input_file_path,
        spatial_manager=mock_sm,
    )

    scenario_asserts_and_cleanup(
        scenario.id, input_file, expected_file_fields, expected_datasets, expected_warnings, db_session,
        project_with_fdb, recwarn
    )
    mock_sm.create_layer_for_dataset.assert_called()


def test_scenario_init_no_input_file(db_session, project_with_fdb, recwarn):
    scenario = Scenario()
    scenario.name = 'Test Scenario'
    scenario.description = 'Test Scenario Init'
    scenario.created_by = '_staff'
    db_session.add(scenario)
    db_session.commit()

    scenario.init(project=project_with_fdb, )

    assert scenario.input_file is not None


def make_organization(db_session, name):
    organization = TribsOrganization(name=name, license=TribsOrganization.LICENSES.STANDARD)
    db_session.add(organization)
    db_session.commit()
    return organization


def test_scenario_new_takes_project_organizations(db_session, project_with_fdb):
    organization = make_organization(db_session, 'Project Organization')
    project_with_fdb.organizations.append(organization)
    db_session.commit()

    scenario = Scenario.new(
        session=db_session,
        name='Blank Scenario',
        description='',
        created_by='_staff',
        project=project_with_fdb,
    )

    assert scenario.organizations == [organization]


def test_scenario_init_keeps_own_organizations(db_session, project_with_fdb):
    project_with_fdb.organizations.append(make_organization(db_session, 'Project Organization'))
    own_organization = make_organization(db_session, 'Scenario Organization')
    scenario = Scenario(name='Test Scenario', description='', created_by='_staff')
    scenario.organizations.append(own_organization)
    db_session.add(scenario)
    db_session.commit()

    scenario.init(project=project_with_fdb)

    assert scenario.organizations == [own_organization]


def test_scenario_init_invalid_input_file(db_session, project_with_fdb, files_dir):
    input_file_path = files_dir / 'models' / 'dne' / 'does_not_exist.dne'
    scenario = Scenario()
    scenario.name = 'Test Scenario'
    scenario.description = 'Test Scenario Init'
    scenario.created_by = '_staff'
    db_session.add(scenario)
    db_session.commit()

    with pytest.raises(FileNotFoundError):
        scenario.init(
            project=project_with_fdb,
            srid=26913,
            input_file=input_file_path,
        )

    db_session.delete(scenario)
    db_session.commit()


def test_scenario_init_already_initialized(db_session, project_with_fdb, files_dir, recwarn):
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'
    scenario = Scenario()
    scenario.name = 'Test Scenario'
    scenario.description = 'Test Scenario Init'
    scenario.created_by = '_staff'
    db_session.add(scenario)
    db_session.commit()

    scenario.init(
        project=project_with_fdb,
        srid=26913,
        input_file=input_file_path,
    )

    with pytest.raises(RuntimeError):
        scenario.init(
            project=project_with_fdb,
            srid=26913,
            input_file=input_file_path,
        )  # second init should fail

    db_session.delete(scenario)
    db_session.commit()


def test_scenario_init_dataset_exception(db_session, project_with_fdb, files_dir, recwarn):
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'
    scenario = Scenario()
    scenario.name = 'Test Scenario'
    scenario.description = 'Test Scenario Init'
    scenario.created_by = '_staff'
    db_session.add(scenario)
    db_session.commit()

    def dataset_new(name, *args, **kwargs):
        if 'Groundwater Grid' in name:
            raise RuntimeError('Test Dataset Exception')
        return mock.MagicMock(
            spec=Dataset,
            id=uuid4(),
            file_collection=mock.MagicMock(id=uuid4()),
            file_collection_client=mock.MagicMock(files=[]),
        )

    with mock.patch.object(Dataset, 'new', side_effect=dataset_new) as mock_new_dataset, \
         mock.patch('tribs_adapter.resources.scenario.log') as mock_log:
        scenario.init(
            project=project_with_fdb,
            srid=26913,
            input_file=input_file_path,
        )

    mock_log.exception.assert_called_once()
    mock_log.exception.assert_called_with(
        'Failed to initialize Dataset "Groundwater Grid" for card "GWATERFILE". Skipping...'
    )
    mock_new_dataset.assert_called()
    assert len(mock_new_dataset.call_args_list) == 12
    scenario_input_files = scenario.input_file.files(mode=scenario.input_file.FilesMode.INPUT_ONLY)
    initialized_dataset_fields = [f for _, f in scenario_input_files if f.resource_id is not None]
    # 12 datasets in salas.in, but Groundwater Grid fails to initialize
    assert len(initialized_dataset_fields) == 11
    assert not any([d.name == 'Groundwater Grid' for d in scenario.get_linked(of_type=Dataset)])

    # Clean up
    for dataset in scenario.get_linked(of_type=Dataset):
        db_session.delete(dataset)
    db_session.delete(scenario)
    db_session.commit()


def test_scenario_init_generate_visualizations_exception(db_session, project_with_fdb, files_dir, recwarn):
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'
    scenario = Scenario()
    scenario.name = 'Test Scenario'
    scenario.description = 'Test Scenario Init'
    scenario.created_by = '_staff'
    db_session.add(scenario)
    db_session.commit()
    mock_sm = mock.MagicMock(spec=TribsSpatialManager)
    mock_sm.create_layer_for_dataset.side_effect = RuntimeError('Test Scenario Visualization Exception')

    # No exception raised (init finishes)
    with mock.patch('tribs_adapter.resources.scenario.log') as mock_log:
        scenario.init(
            project=project_with_fdb,
            srid=32613,
            input_file=input_file_path,
            spatial_manager=mock_sm,
        )

        # should log the exception with any call to generate_visualizations had exceptions (all of them)
        assert mock_log.exception.call_count == 12

        # dataset objects are still created and linked to the scenario
        for dataset in scenario.linked_datasets:
            mock_log.exception.assert_any_call(
                f'Failed to generate visualization for Dataset named "{dataset.name}" ({dataset.id}.'
            )

    db_session.delete(scenario)
    db_session.commit()


# yapf: disable
@pytest.mark.filterwarnings('ignore::UserWarning')
@pytest.mark.parametrize(
    'input_file,with_datasets,expected_files',
    [
        ('salas/salas.in', True, [
            'Input/Nodes/hNodes.dat', 'Input/Nodes/oNodes.dat', 'Input/Nodes/pNodes.dat',
            'Input/salas.iwt', 'Input/salas.lan', 'Input/salas.ldt', 'Input/salas.points',
            'Input/salas.sdt', 'Input/salas.soi',
            'Output/voronoi/salas.edges', 'Output/voronoi/salas.tri', 'Output/voronoi/salas.nodes',
            'Output/voronoi/salas_area', 'Output/voronoi/salas_reach', 'Output/voronoi/salas_voi',
            'Output/voronoi/salas_width', 'Output/voronoi/salas.z',
            'Rain/p0531200418.txt', 'Rain/p0630200417.txt',
            'Weather/weatherC1601_2004.sdf', 'Weather/weatherC1601_2004.mdf',
            'salas.in',
        ]),
        ('examplebasin/examplebasin.in', True, [
            'examplebasin.in',
            'Input/examplebasin.lan', 'Input/examplebasin.sdt', 'Input/examplebasin.soi',
            'Input/examplebasin.ldt', 'Input/examplebasingw.iwt', 'Input/Nodes/oNodes.dat',
            'Input/Nodes/hNodes.dat', 'Input/Nodes/pNodes.dat', 'Input/PointFiles/examplebasin.points',
            'Output/Fall1996/voronoi/examplebasin_area', 'Output/Fall1996/voronoi/examplebasin.edges',
            'Output/Fall1996/voronoi/examplebasin.nodes', 'Output/Fall1996/voronoi/examplebasin.z',
            'Output/Fall1996/voronoi/examplebasin_reach', 'Output/Fall1996/voronoi/examplebasin.tri',
            'Output/Fall1996/voronoi/examplebasin_voi', 'Output/Fall1996/voronoi/examplebasin_width',
            'Weather/Fall1996/bfFall1996_dmp.sdf', 'Weather/Fall1996/bfFall1996_dmp.mdf',
            'Rain/Fall1996/p0920199603.txt', 'Rain/Fall1996/p0920199609.txt', 'Rain/Fall1996/p0920199607.txt',
            'Rain/Fall1996/p0920199612.txt', 'Rain/Fall1996/p0920199601.txt', 'Rain/Fall1996/p0920199611.txt',
            'Rain/Fall1996/p0920199610.txt', 'Rain/Fall1996/p0920199608.txt', 'Rain/Fall1996/p0920199600.txt',
            'Rain/Fall1996/p0920199602.txt', 'Rain/Fall1996/p0920199605.txt', 'Rain/Fall1996/p0920199604.txt',
            'Rain/Fall1996/p0920199606.txt',
        ]),
        ('salas/salas.in', False, [
            'salas.in',
        ]),
        ('examplebasin/examplebasin.in', False, [
            'examplebasin.in',
        ]),
        ('salas_issues/salas_issues.in', True, [
            'Input/salas.iwt', 'Input/salas.points', 'Input/salas.sdt',
            'Input/salas.soi', 'Input/salas.ldt', 'Input/Nodes/oNodes.dat',
            'Input/Nodes/hNodes.dat', 'Input/Nodes/pNodes.dat',
            'Output/voronoi/salas.z', 'Output/voronoi/salas_voi', 'Output/voronoi/salas_width',
            'Output/voronoi/salas.tri', 'Output/voronoi/salas_area', 'Output/voronoi/salas.nodes',
            'Output/voronoi/salas_reach', 'Output/voronoi/salas.edges',
            'Weather/weatherC1601_2004.sdf', 'Weather/weatherC1601_2004.mdf',
            'Weather/Nested/weatherCNested1801_2004.mdf',
            'Forecast/forecast.fake', 'Forecast/Nested/nested_forecast.fake',
            'LandCover/salas.ltf', 'LandCover/salas.lvh', 'LandCover/salas.gdf', 'LandCover/salas.lal',
            'salas_issues.in',
        ]),
    ]
)
# yapf: enable
def test_scenario_export(
    input_file, with_datasets, expected_files, db_session, scenario_with_input, files_dir, tmp_path
):
    input_file_path = files_dir / 'models' / input_file

    scenario = scenario_with_input(input_file_path)

    # Validate import
    assert scenario.id is not None
    assert len(scenario.get_linked(of_type=Dataset)) > 0

    out_dir = tmp_path / 'out'
    out_dir.mkdir(parents=True, exist_ok=True)

    scenario.export(out_dir, with_datasets=with_datasets)
    exported_files = [str(p.relative_to(out_dir)) for p in out_dir.glob('**/*') if p.is_file()]

    assert exported_files == unordered(expected_files)

    for dataset in scenario.get_linked(of_type=Dataset):
        db_session.delete(dataset)

    db_session.delete(scenario)
    db_session.commit()


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_export_lugrid(db_session, scenario_with_input, files_dir, tmp_path):
    """LUGRID grids are renamed with STARTDATE and sidecars dropped in the export, not in the stored collection."""
    # Copy the model so the shared fixture is not modified
    model_root = tmp_path / 'model'
    shutil.copytree(files_dir / 'models' / 'salas_issues', model_root)

    # Add a land use grid referenced by the LUGRID .gdf file
    land_cover_dir = model_root / 'LandCover'
    (land_cover_dir / 'LA.asc').write_text('ncols 1\nnrows 1\nxllcorner 0\nyllcorner 0\ncellsize 1\n1\n')
    with (land_cover_dir / 'salas.gdf').open('a') as f:
        f.write('LA LandCover/LA asc\n')

    scenario = scenario_with_input(model_root / 'salas_issues.in')

    # Simulate the GDAL sidecar that visualization generation leaves in the stored collection
    lugrid_dataset = db_session.query(Dataset).get(scenario.input_file.get_value('LUGRID').resource_id)
    stored_dir = Path(lugrid_dataset.file_collection_client.path)
    assert (stored_dir / 'LA.asc').is_file()
    (stored_dir / 'LA.asc.aux.xml').write_text('<PAMDataset/>')

    out_dir = tmp_path / 'out'
    scenario.export(out_dir)

    # STARTDATE in salas_issues.in is 06/01/2004/00
    exported = sorted(p.name for p in (out_dir / 'LandCover').iterdir())
    assert 'LA0601200400.asc' in exported
    assert 'LA.asc' not in exported
    assert not any(name.endswith('.aux.xml') for name in exported)

    # The .gdf in the export has the folder prepended to the grid entry, other entries untouched
    gdf_lines = (out_dir / 'LandCover' / 'salas.gdf').read_text().splitlines()
    assert 'AL LandCover/salas lal' in gdf_lines
    asc_lines = [line for line in gdf_lines if line.endswith('asc')]
    assert len(asc_lines) == 1
    assert asc_lines[0].startswith('LA LandCover/')

    # The stored collection is untouched
    stored = sorted(p.name for p in stored_dir.iterdir())
    assert 'LA.asc' in stored
    assert 'LA.asc.aux.xml' in stored
    assert 'LA0601200400.asc' not in stored

    for dataset in scenario.get_linked(of_type=Dataset):
        db_session.delete(dataset)
    db_session.delete(scenario)
    db_session.commit()


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_export_lugrid_without_startdate(db_session, scenario_with_input, files_dir, tmp_path):
    """With STARTDATE blank, the LUGRID grids keep their names (there is no date to add) and the export succeeds."""
    model_root = tmp_path / 'model'
    shutil.copytree(files_dir / 'models' / 'salas_issues', model_root)
    land_cover_dir = model_root / 'LandCover'
    (land_cover_dir / 'LA.asc').write_text('ncols 1\nnrows 1\nxllcorner 0\nyllcorner 0\ncellsize 1\n1\n')
    with (land_cover_dir / 'salas.gdf').open('a') as f:
        f.write('LA LandCover/LA asc\n')
    input_file = model_root / 'salas_issues.in'
    input_file.write_text(input_file.read_text().replace('\n06/01/2004/00\n', '\n\n', 1))

    scenario = scenario_with_input(input_file)
    assert scenario.input_file.run_parameters.time_variables.STARTDATE is None

    out_dir = tmp_path / 'out'
    scenario.export(out_dir)

    exported = sorted(p.name for p in (out_dir / 'LandCover').iterdir())
    assert 'LA.asc' in exported
    lines = (out_dir / 'salas_issues.in').read_text().splitlines()
    card_index = next(i for i, line in enumerate(lines) if line.startswith('STARTDATE:'))
    assert lines[card_index + 1] == ''

    for dataset in scenario.get_linked(of_type=Dataset):
        db_session.delete(dataset)
    db_session.delete(scenario)
    db_session.commit()


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_export_creates_missing_directory(scenario_with_input, files_dir, tmp_path):
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'

    scenario = scenario_with_input(input_file_path)

    out_dir = tmp_path / 'out' / 'dne'
    assert not out_dir.exists()

    scenario.export(out_dir, with_datasets=False)

    assert out_dir.is_dir()
    assert (out_dir / 'salas.in').is_file()


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_export_directory_is_file(scenario_with_input, files_dir, tmp_path):
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'

    scenario = scenario_with_input(input_file_path)

    not_a_dir = tmp_path / 'out.txt'
    not_a_dir.write_text('not a directory')

    with pytest.raises(FileExistsError):
        scenario.export(not_a_dir)


def test_scenario_serialize(complete_project):
    scenario = complete_project.scenarios[0]
    ret = scenario.serialize()
    assert isinstance(ret, dict)
    replace_random_vals(ret)
    try:
        assert ret == serialized_project['scenarios'][0]
    except AssertionError:
        pytest.xfail(reason="Data order issues on different machines.")


def test_scenario_serialize_json(complete_project):
    scenario = complete_project.scenarios[0]
    ret = scenario.serialize(format='json')
    assert isinstance(ret, str)
    ret = replace_random_vals_str(ret)
    retd = json.loads(ret)
    assert isinstance(retd, dict)
    try:
        assert retd == serialized_project['scenarios'][0]  # unstable: order issues on diff machines
    except AssertionError:
        pytest.xfail(reason="Data order issues on different machines.")


def test_scenario_link_dataset(scenario_with_input_file, dataset_with_files, recwarn):
    scenario = scenario_with_input_file
    dataset = dataset_with_files
    session = object_session(scenario)

    scenario.link_dataset(dataset, 'INPUTDATAFILE')
    session.commit()

    assert dataset in scenario.linked_datasets
    assert scenario.input_file.get_value('INPUTDATAFILE').resource_id == dataset.id
    assert scenario.srid == 32613  # an existing SRID is kept


def test_scenario_link_tin_sets_missing_srid(db_session, project_with_fdb, dataset_with_files, recwarn):
    scenario = Scenario.new(
        session=db_session,
        name='Blank Scenario',
        description='',
        created_by='_staff',
        project=project_with_fdb,
    )
    assert scenario.srid is None

    scenario.link_dataset(dataset_with_files, 'INPUTDATAFILE')
    db_session.commit()
    db_session.refresh(scenario)

    assert scenario.srid == 26913


def test_scenario_link_non_tin_leaves_srid_unset(db_session, project_with_fdb, files_dir, recwarn):
    scenario = Scenario.new(
        session=db_session,
        name='Blank Scenario',
        description='',
        created_by='_staff',
        project=project_with_fdb,
    )
    points = Dataset.new(
        session=db_session,
        name='Points',
        description='',
        created_by='_staff',
        project=project_with_fdb,
        dataset_type=Dataset.DatasetTypes.TRIBS_POINTS,
        srid=26913,
        items=(files_dir / 'datasets' / 'mesh').glob('salas.*'),
    )

    scenario.link_dataset(points, 'POINTFILENAME')
    db_session.commit()

    assert scenario.srid is None


@pytest.mark.parametrize(
    "card,file_names,expected_path", [
        # A TIN dataset lists .nodes (and sometimes .reach) before .points
        ('POINTFILENAME', ['cf1.nodes', 'cf1.points', 'cf1_flow.reach'], 'Input/cf1.points'),
        ('POINTFILENAME', ['a_flow.reach', 'b.points'], 'Input/b.points'),
        # A raster dataset holds GDAL sidecars beside the grid
        ('LANDMAPNAME', ['LU.asc.aux.xml', 'LU.asc', 'LU.prj'], 'Input/LU.asc'),
        ('LANDMAPNAME', ['LU.asc', 'landuse.lan'], 'Input/landuse.lan'),
        ('SOILTABLENAME', ['NOTES.TXT', 'SOILS.SDT'], 'Input/SOILS.SDT'),  # extension in upper case
        ('SOILMAPNAME', ['soil.prj', 'soil.soi'], 'Input/soil.soi'),
        ('SOILTABLENAME', ['notes.txt', 'soils.sdt'], 'Input/soils.sdt'),
        ('LANDTABLENAME', ['notes.txt', 'landuse.ldt'], 'Input/landuse.ldt'),
        # No file with an expected extension: the first file that is not a sidecar
        ('BEDROCKFILE', ['depth.asc', 'depth.asc.aux.xml', 'a_depth.prj'], 'Input/depth.asc'),
        # A groundwater grid is a tRIBS .iwt file or an uploaded .asc raster
        ('GWATERFILE', ['gw.asc.aux.xml', 'gw.asc', 'gw.prj'], 'Input/gw.asc'),
        ('GWATERFILE', ['gw.asc', 'salas.iwt'], 'Input/salas.iwt'),
    ]
)
def test_scenario_validate_link_dataset_path_picks_file_by_extension(
    db_session, project_with_fdb, scenario_with_input_file, tmp_path, card, file_names, expected_path, recwarn
):
    for file_name in file_names:
        (tmp_path / file_name).write_text('1\n')
    dataset = Dataset.new(
        session=db_session,
        name='Linked',
        description='',
        created_by='_staff',
        project=scenario_with_input_file.project,
        dataset_type=Dataset.DatasetTypes.TRIBS_POINTS,
        srid=26913,
        items=[tmp_path / file_name for file_name in file_names],
    )

    path = scenario_with_input_file.validate_link_dataset_path(dataset, card)

    assert path == expected_path


def _station_dataset(db_session, project, files):
    return Dataset.new(
        session=db_session,
        name='NLDAS weather',
        description='',
        created_by='_staff',
        project=project,
        dataset_type=Dataset.DatasetTypes.TRIBS_SDF_HYDROMET_STATION,
        srid=26913,
        items=files,
    )


def _delete_scenario(db_session, scenario):
    for dataset in scenario.get_linked(of_type=Dataset):
        db_session.delete(dataset)
    db_session.delete(scenario)
    db_session.commit()


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_export_points_station_file_at_its_data_files(db_session, scenario_with_input, files_dir, tmp_path):
    """A station file naming its .mdf by a path from where it was made is fixed in the export, not in the dataset."""
    weather_dir = files_dir / 'datasets' / 'Weather'
    sdf = tmp_path / 'met_example.sdf'
    row = '34.35922 3803086.73 106.69112 344471.39 -6 720 13 1569'
    sdf.write_text(f'1 10\n1 /var/lib/condor/execute/dir_1/met/weatherC1601_2004.mdf {row}\n')
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    stations = _station_dataset(db_session, scenario.project, [sdf, weather_dir / 'weatherC1601_2004.mdf'])
    scenario.link_dataset(stations, 'HYDROMETSTATIONS')
    db_session.commit()

    out_dir = tmp_path / 'out'
    scenario.export(out_dir)

    assert (out_dir / 'Weather' / 'weatherC1601_2004.mdf').is_file()
    assert (out_dir / 'Weather' / 'met_example.sdf').read_text() == f'1 10\n1 Weather/weatherC1601_2004.mdf {row}\n'
    stored = Path(stations.file_collection_client.path) / 'met_example.sdf'
    assert '/var/lib/condor/execute' in stored.read_text()

    _delete_scenario(db_session, scenario)


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_link_station_dataset_clears_stale_basename(db_session, scenario_with_input, files_dir):
    """Station data with its own .mdf files replaces the old data: the BASENAME card naming the old .mdf goes."""
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    assert scenario.input_file.get_value('HYDROMETBASENAME').path == 'Weather/weatherField'
    weather_dir = files_dir / 'datasets' / 'Weather'
    stations = _station_dataset(
        db_session, scenario.project, [weather_dir / 'weatherC1601_2004.sdf', weather_dir / 'weatherC1601_2004.mdf']
    )

    scenario.link_dataset(stations, 'HYDROMETSTATIONS')
    db_session.commit()

    assert scenario.input_file.get_value('HYDROMETSTATIONS').path == 'Weather/weatherC1601_2004.sdf'
    basename = scenario.input_file.files_and_pathnames.meteorological_data.HYDROMETBASENAME
    assert (basename.path, basename.resource_id) == ('', None)
    # The rain gauge cards are not touched
    assert scenario.input_file.get_value('GAUGESTATIONS').path == 'Rain/rainGauge.sdf'

    _delete_scenario(db_session, scenario)


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_link_station_dataset_keeps_basename_when_converting(db_session, scenario_with_input, files_dir):
    """With CONVERTDATA on, tRIBS writes its .mdf files under the BASENAME card: it is kept."""
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    scenario.input_file = scenario.input_file.set_value('CONVERTDATA', 1)
    weather_dir = files_dir / 'datasets' / 'Weather'
    stations = _station_dataset(
        db_session, scenario.project, [weather_dir / 'weatherC1601_2004.sdf', weather_dir / 'weatherC1601_2004.mdf']
    )

    scenario.link_dataset(stations, 'HYDROMETSTATIONS')
    db_session.commit()

    assert scenario.input_file.get_value('HYDROMETBASENAME').path == 'Weather/weatherField'

    _delete_scenario(db_session, scenario)


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_link_station_dataset_without_mdf_keeps_basename(db_session, scenario_with_input, files_dir):
    """A station file on its own does not bring the data, so the BASENAME card may still be needed."""
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    stations = _station_dataset(
        db_session, scenario.project, [files_dir / 'datasets' / 'Weather' / 'weatherC1601_2004.sdf']
    )

    scenario.link_dataset(stations, 'HYDROMETSTATIONS')
    db_session.commit()

    assert scenario.input_file.get_value('HYDROMETBASENAME').path == 'Weather/weatherField'

    _delete_scenario(db_session, scenario)


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_update_input_file_station_dataset_clears_stale_basename(db_session, scenario_with_input, files_dir):
    """The same through update_input_file, which is how the app links a dataset from Model Control."""
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    weather_dir = files_dir / 'datasets' / 'Weather'
    stations = _station_dataset(
        db_session, scenario.project, [weather_dir / 'weatherC1601_2004.sdf', weather_dir / 'weatherC1601_2004.mdf']
    )

    scenario.update_input_file({'HYDROMETSTATIONS': {'resource_id': str(stations.id), 'path': ''}})
    db_session.commit()

    assert scenario.input_file.get_value('HYDROMETSTATIONS').resource_id == stations.id
    basename = scenario.input_file.files_and_pathnames.meteorological_data.HYDROMETBASENAME
    assert (basename.path, basename.resource_id) == ('', None)

    _delete_scenario(db_session, scenario)


def _mdf_dataset(db_session, project, files_dir, name='old weather data'):
    return Dataset.new(
        session=db_session,
        name=name,
        description='',
        created_by='_staff',
        project=project,
        dataset_type=Dataset.DatasetTypes.TRIBS_MDF_HYDROMET_STATION,
        items=[files_dir / 'datasets' / 'Weather' / 'weatherC1601_2004.mdf'],
    )


def _scenario_with_basename_dataset(db_session, scenario_with_input, files_dir):
    """A scenario whose HYDROMETBASENAME card points at a linked .mdf dataset, and new station data to link."""
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    old_data = _mdf_dataset(db_session, scenario.project, files_dir)
    scenario.link_dataset(old_data, 'HYDROMETBASENAME')
    db_session.commit()
    assert old_data in scenario.linked_datasets
    weather_dir = files_dir / 'datasets' / 'Weather'
    stations = _station_dataset(
        db_session, scenario.project, [weather_dir / 'weatherC1601_2004.sdf', weather_dir / 'weatherC1601_2004.mdf']
    )
    return scenario, old_data, stations


def _basename(scenario):
    return scenario.input_file.files_and_pathnames.meteorological_data.HYDROMETBASENAME


def _delete_all(db_session, scenario, *datasets):
    for dataset in {*scenario.get_linked(of_type=Dataset), *datasets}:
        db_session.delete(dataset)
    db_session.delete(scenario)
    db_session.commit()


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_link_station_dataset_unlinks_the_basename_dataset(db_session, scenario_with_input, files_dir):
    scenario, old_data, stations = _scenario_with_basename_dataset(db_session, scenario_with_input, files_dir)

    scenario.link_dataset(stations, 'HYDROMETSTATIONS')
    db_session.commit()

    assert _basename(scenario).resource_id is None
    linked = scenario.linked_datasets
    assert stations in linked
    assert old_data not in linked

    _delete_all(db_session, scenario, old_data)


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_update_input_file_station_dataset_unlinks_the_basename_dataset(
    db_session, scenario_with_input, files_dir
):
    scenario, old_data, stations = _scenario_with_basename_dataset(db_session, scenario_with_input, files_dir)

    scenario.update_input_file({'HYDROMETSTATIONS': {'resource_id': str(stations.id), 'path': ''}})

    assert _basename(scenario).resource_id is None
    linked = scenario.linked_datasets
    assert stations in linked
    assert old_data not in linked

    _delete_all(db_session, scenario, old_data)


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_update_input_file_keeps_a_basename_set_in_the_same_update(
    db_session, scenario_with_input, files_dir
):
    """An update that sets the BASENAME card itself wins, whichever card is handled first."""
    scenario, old_data, stations = _scenario_with_basename_dataset(db_session, scenario_with_input, files_dir)
    new_data = _mdf_dataset(db_session, scenario.project, files_dir, name='new weather data')

    scenario.update_input_file({
        'HYDROMETSTATIONS': {'resource_id': str(stations.id), 'path': ''},
        'HYDROMETBASENAME': {'resource_id': str(new_data.id), 'path': ''},
    })

    assert _basename(scenario).resource_id == new_data.id
    linked = scenario.linked_datasets
    assert stations in linked
    assert new_data in linked
    assert old_data not in linked

    _delete_all(db_session, scenario, old_data)


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_update_input_file_keeps_basename_when_update_turns_convertdata_on(
    db_session, scenario_with_input, files_dir
):
    """The CONVERTDATA of the update decides, not the one the scenario had."""
    scenario, old_data, stations = _scenario_with_basename_dataset(db_session, scenario_with_input, files_dir)

    scenario.update_input_file({
        'HYDROMETSTATIONS': {'resource_id': str(stations.id), 'path': ''},
        'CONVERTDATA': 1,
    })

    assert scenario.input_file.run_options.CONVERTDATA == 1
    assert _basename(scenario).resource_id == old_data.id
    assert old_data in scenario.linked_datasets

    _delete_all(db_session, scenario)


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_link_station_dataset_clears_basename_convertdata_does_not_read(
    db_session, scenario_with_input, files_dir
):
    """CONVERTDATA 2 converts rain gauge data: tRIBS reads GAUGEBASENAME, not HYDROMETBASENAME."""
    scenario, old_data, stations = _scenario_with_basename_dataset(db_session, scenario_with_input, files_dir)
    scenario.input_file = scenario.input_file.set_value('CONVERTDATA', 2)

    scenario.link_dataset(stations, 'HYDROMETSTATIONS')
    db_session.commit()

    assert _basename(scenario).resource_id is None

    _delete_all(db_session, scenario, old_data)


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_station_dataset_also_on_the_basename_card_stays_linked(db_session, scenario_with_input, files_dir):
    """Clearing the BASENAME card does not unlink a dataset the STATIONS card points at."""
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    weather_dir = files_dir / 'datasets' / 'Weather'
    stations = _station_dataset(
        db_session, scenario.project, [weather_dir / 'weatherC1601_2004.sdf', weather_dir / 'weatherC1601_2004.mdf']
    )
    scenario.link_dataset(stations, 'HYDROMETBASENAME')
    db_session.commit()

    scenario.update_input_file({'HYDROMETSTATIONS': {'resource_id': str(stations.id), 'path': ''}})

    assert _basename(scenario).resource_id is None
    assert scenario.input_file.get_value('HYDROMETSTATIONS').resource_id == stations.id
    assert stations in scenario.linked_datasets

    _delete_all(db_session, scenario)


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_unlink_dataset_keeps_link_while_another_card_uses_it(db_session, scenario_with_input, files_dir):
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    data = _mdf_dataset(db_session, scenario.project, files_dir)
    scenario.link_dataset(data, 'HYDROMETBASENAME')
    scenario.link_dataset(data, 'GAUGEBASENAME')
    db_session.commit()

    scenario.unlink_dataset(data, 'GAUGEBASENAME')
    db_session.commit()
    assert data in scenario.linked_datasets

    scenario.unlink_dataset(data, 'HYDROMETBASENAME')
    db_session.commit()
    assert data not in scenario.linked_datasets

    _delete_all(db_session, scenario, data)


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_unlink_dataset_that_is_not_linked_clears_the_card(db_session, scenario_with_input, files_dir):
    """A card can name a dataset whose link is gone: editing a dataset removes its links, not the cards."""
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    data = _mdf_dataset(db_session, scenario.project, files_dir)
    scenario.link_dataset(data, 'HYDROMETBASENAME')
    db_session.commit()
    scenario.remove_link(data)
    db_session.commit()
    assert _basename(scenario).resource_id == data.id

    scenario.unlink_dataset(data, 'HYDROMETBASENAME')
    db_session.commit()

    assert _basename(scenario).resource_id is None
    assert data not in scenario.linked_datasets

    _delete_all(db_session, scenario, data)


def test_scenario_link_tin_with_other_srid_warns(scenario_with_input_file, dataset_with_files, caplog, recwarn):
    scenario = scenario_with_input_file  # SRID 32613; the TIN has 26913

    with caplog.at_level('WARNING', logger='tribs_adapter.resources.scenario'):
        scenario.link_dataset(dataset_with_files, 'INPUTDATAFILE')

    assert scenario.srid == 32613
    assert 'has SRID 32613 but its TIN' in caplog.text


def test_scenario_link_dataset_different_projects(scenario_with_project, minimal_dataset, recwarn):
    scenario = scenario_with_project
    session = object_session(scenario)
    new_project = Project(name='A different project')
    dataset = minimal_dataset
    dataset.project = new_project
    session.add(dataset)
    session.commit()

    with pytest.raises(ValueError) as exc:
        scenario.link_dataset(dataset, 'INPUTDATAFILE')
        assert exc.value.args[0] == 'Dataset and Scenario must belong to the same Project'


def test_scenario_unlink_dataset(dataset_with_scenario_and_project):
    dataset = dataset_with_scenario_and_project
    scenario = dataset.linked_scenarios[0]
    session = object_session(dataset)

    scenario.unlink_dataset(dataset, 'INPUTDATAFILE')
    session.commit()

    assert dataset not in scenario.linked_datasets
    assert scenario.input_file.get_value('INPUTDATAFILE').resource_id is None


def test_scenario_delete_children(complete_project):
    project = complete_project
    session = object_session(project)
    assert len(project.datasets) == 20  # the realization's Output Mesh included
    assert len(project.scenarios) == 1
    assert len(project.scenarios[0].realizations) == 1
    scenario = project.scenarios[0]
    dataset_ids = [d.id for d in project.datasets]
    scenario_id = scenario.id
    realization_id = scenario.realizations[0].id

    # Should delete all datasets linked to scenario, related realizations, and datasets linked to realizations
    scenario.delete_children()

    assert len(project.datasets) == 0
    assert len(project.scenarios) == 1
    assert session.query(Scenario).get(scenario_id) is not None
    assert session.query(Realization).get(realization_id) is None
    assert all(session.query(Dataset).get(did) is None for did in dataset_ids)


def test_scenario_update_input_file_structured_dict(scenario_with_input_file, dataset_with_files, recwarn):
    scenario = scenario_with_input_file
    dataset = dataset_with_files

    # structured dict
    update = {
        "file_name": "foo.in",
        "run_parameters": {
            "time_variables": {
                "STARTDATE": "2020-01-01T00:00:00.000",
                "RUNTIME": 720,
                "IDONTEXIST": "don't save me",  # Invalid key
            },
        },
        "run_options": {
            "OPTMESHINPUT": 7,
            # "OPTEVAPOTRANS": 5,  # Invalid value
            # "OPTINTERCEPT": 5,  # Invalid value
        },
        "files_and_pathnames": {
            "mesh_generation": {
                "INPUTDATAFILE": {
                    "resource_id": str(dataset.id)
                },  # Existing dataset
                "POINTFILENAME": {
                    "resource_id": None
                },  # Remove points dataset
            },
            "output_data": {
                "OUTHYDROEXTENSION": "out",
                "RIBSHYDOUTPUT": 1,
            },
            "resampling_grids": {
                "SOILTABLENAME": {
                    "resource_id": "",
                },  # Empty string alternative for removing dataset/no dataset selected
            }
        },
    }

    scenario.update_input_file(update)

    u_input_file = scenario.input_file
    assert u_input_file.file_name == "foo.in"
    assert u_input_file.get_value("STARTDATE") == datetime.datetime(2020, 1, 1, 0, 0)
    assert u_input_file.get_value("RUNTIME") == 720
    assert u_input_file.get_value("OPTMESHINPUT") == 7
    assert u_input_file.get_value("OUTHYDROEXTENSION") == "out"
    assert u_input_file.get_value("RIBSHYDOUTPUT") == 1
    assert u_input_file.get_value("POINTFILENAME").resource_id is None
    assert u_input_file.get_value("SOILTABLENAME").resource_id is None
    assert u_input_file.get_value("INPUTDATAFILE").resource_id == dataset.id


def test_scenario_update_input_file_flat_dict(scenario_with_input_file, dataset_with_files, recwarn):
    scenario = scenario_with_input_file
    dataset = dataset_with_files

    # flat dict
    update = {
        "file_name": "foo.in",
        "STARTDATE": "2020-01-01T00:00:00.000",
        "RUNTIME": 720,
        "IDONTEXIST": "don't save me",  # Invalid key
        "OPTMESHINPUT": 7,
        "INPUTDATAFILE": {
            "resource_id": str(dataset.id)
        },  # Existing dataset
        "POINTFILENAME": {
            "resource_id": None
        },  # Remove points dataset
        "SOILTABLENAME": {
            "resource_id": "",
        },  # Empty string alternative for removing dataset/no dataset selected
        "OUTHYDROEXTENSION": "out",
        "RIBSHYDOUTPUT": 1,
    }

    scenario.update_input_file(update)

    u_input_file = scenario.input_file
    assert u_input_file.file_name == "foo.in"
    assert u_input_file.get_value("STARTDATE") == datetime.datetime(2020, 1, 1, 0, 0)
    assert u_input_file.get_value("RUNTIME") == 720
    assert u_input_file.get_value("OPTMESHINPUT") == 7
    assert u_input_file.get_value("OUTHYDROEXTENSION") == "out"
    assert u_input_file.get_value("RIBSHYDOUTPUT") == 1
    assert u_input_file.get_value("POINTFILENAME").resource_id is None
    assert u_input_file.get_value("SOILTABLENAME").resource_id is None
    assert u_input_file.get_value("INPUTDATAFILE").resource_id == dataset.id


def test_scenario_update_input_file_value_errors(scenario_with_input_file, dataset_with_files, recwarn):
    scenario = scenario_with_input_file

    # flat dict
    update = {
        "file_name": "foo.in",
        "STARTDATE": "2020-01-01T00:00:00.000",
        "RUNTIME": 720,
        "OPTMESHINPUT": 10,  # Invalid value
        "OUTHYDROEXTENSION": "out",
        "RIBSHYDOUTPUT": 1,
    }

    with pytest.raises(pydantic.ValidationError) as exc:
        scenario.update_input_file(update)

    errs = exc.value.errors()
    assert len(errs) == 1
    errs[0]['url'] = ''  # Remove URL for testing
    assert errs == [{
        'ctx': {
            'expected': '1, 2, 3, 4, 5, 6, 7, 8 or 9',
        },
        'input': 10,
        'loc': ('OPTMESHINPUT', ),
        'msg': 'Input should be 1, 2, 3, 4, 5, 6, 7, 8 or 9',
        'type': 'enum',
        'url': '',
    }]


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_link_rain_station_dataset_clears_gaugebasename_only(db_session, scenario_with_input, files_dir):
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    old_data = _mdf_dataset(db_session, scenario.project, files_dir, name='old rain data')
    scenario.link_dataset(old_data, 'GAUGEBASENAME')
    db_session.commit()
    weather_dir = files_dir / 'datasets' / 'Weather'
    stations = _station_dataset(
        db_session, scenario.project, [weather_dir / 'weatherC1601_2004.sdf', weather_dir / 'weatherC1601_2004.mdf']
    )

    scenario.link_dataset(stations, 'GAUGESTATIONS')
    db_session.commit()

    gauge_basename = scenario.input_file.get_value('GAUGEBASENAME')
    assert (gauge_basename.path, gauge_basename.resource_id) == ('', None)
    assert old_data not in scenario.linked_datasets
    # The weather BASENAME card belongs to HYDROMETSTATIONS and is not touched
    assert _basename(scenario).path == 'Weather/weatherField'

    _delete_all(db_session, scenario, old_data, stations)


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_scenario_dataset_linked_to_two_cards_is_unlinked_with_the_last_card(
    db_session, scenario_with_input, files_dir
):
    """Both links and both unlinks in one transaction: the dataset is linked once, so one removal unlinks it."""
    scenario = scenario_with_input(files_dir / 'models' / 'salas' / 'salas.in')
    data = _mdf_dataset(db_session, scenario.project, files_dir)

    scenario.link_dataset(data, 'HYDROMETBASENAME')
    scenario.link_dataset(data, 'GAUGEBASENAME')
    assert scenario.children.count(data) == 1
    scenario.unlink_dataset(data, 'GAUGEBASENAME')
    assert data in scenario.children
    scenario.unlink_dataset(data, 'HYDROMETBASENAME')
    db_session.commit()

    assert data not in scenario.linked_datasets

    _delete_all(db_session, scenario, data)


def _mesh_dataset(db_session, project, folder, name, dataset_type=Dataset.DatasetTypes.TRIBS_TIN, with_points=True):
    """A dataset holding <name>.nodes and, unless told otherwise, <name>.points."""
    folder.mkdir(exist_ok=True)
    extensions = ['.nodes', '.points'] if with_points else ['.nodes']
    for extension in extensions:
        (folder / f'{name}{extension}').write_text('1\n')
    return Dataset.new(
        session=db_session,
        name=name,
        description='',
        created_by='_staff',
        project=project,
        dataset_type=dataset_type,
        srid=32613,
        items=[folder / f'{name}{extension}' for extension in extensions],
    )


@pytest.fixture
def scenario_with_tin(db_session, scenario_with_input_file, tmp_path):
    """A scenario with OPTMESHINPUT 8, a TIN named "tin" as its mesh and a blank POINTFILENAME, and that TIN."""
    scenario = scenario_with_input_file
    tin = _mesh_dataset(db_session, scenario.project, tmp_path / 'tin', 'tin')
    scenario.link_dataset(tin, 'INPUTDATAFILE')
    scenario.input_file = scenario.input_file.set_value('OPTMESHINPUT', 8)
    scenario.input_file = scenario.input_file.set_value('POINTFILENAME', FileDatabasePath())
    created = [tin]
    yield scenario, tin, created
    for dataset in created:
        db_session.delete(dataset)
    db_session.commit()


def test_scenario_link_point_file_from_tin(scenario_with_tin, recwarn):
    scenario, tin, _ = scenario_with_tin

    assert scenario.link_point_file_from_tin() is True

    point_file = scenario.input_file.get_value('POINTFILENAME')
    assert point_file.resource_id == tin.id
    assert point_file.path == 'Input/tin.points'


def test_scenario_link_point_file_from_tin_exports_the_points_file(scenario_with_tin, tmp_path, recwarn):
    scenario, _, _ = scenario_with_tin
    scenario.link_point_file_from_tin()
    object_session(scenario).commit()

    scenario.export(tmp_path / 'model', with_datasets=True)

    assert (tmp_path / 'model' / 'Input' / 'tin.points').is_file()


@pytest.mark.parametrize('option', [1, 2, 9])
def test_scenario_link_point_file_from_tin_only_for_option_8(scenario_with_tin, option, recwarn):
    scenario, _, _ = scenario_with_tin
    scenario.input_file = scenario.input_file.set_value('OPTMESHINPUT', option)

    assert scenario.link_point_file_from_tin() is False

    assert scenario.input_file.get_value('POINTFILENAME') == FileDatabasePath()


def test_scenario_link_point_file_from_tin_without_a_tin(scenario_with_tin, recwarn):
    scenario, _, _ = scenario_with_tin
    scenario.input_file = scenario.input_file.set_value('INPUTDATAFILE', FileDatabasePath())

    assert scenario.link_point_file_from_tin() is False


def test_scenario_link_point_file_from_tin_keeps_a_typed_path(scenario_with_tin, recwarn):
    scenario, _, _ = scenario_with_tin
    typed = FileDatabasePath(path='Input/mine.points')
    scenario.input_file = scenario.input_file.set_value('POINTFILENAME', typed)

    assert scenario.link_point_file_from_tin() is False

    assert scenario.input_file.get_value('POINTFILENAME') == typed


def test_scenario_link_point_file_from_tin_keeps_a_point_file_dataset(db_session, scenario_with_tin, tmp_path, recwarn):
    scenario, _, created = scenario_with_tin
    points = _mesh_dataset(
        db_session, scenario.project, tmp_path / 'points', 'mine', dataset_type=Dataset.DatasetTypes.TRIBS_POINTS
    )
    created.append(points)
    scenario.link_dataset(points, 'POINTFILENAME')

    assert scenario.link_point_file_from_tin() is False

    assert scenario.input_file.get_value('POINTFILENAME').resource_id == points.id


def test_scenario_link_point_file_from_tin_replaces_another_tin(db_session, scenario_with_tin, tmp_path, recwarn):
    scenario, tin, created = scenario_with_tin
    old_tin = _mesh_dataset(db_session, scenario.project, tmp_path / 'old', 'old')
    created.append(old_tin)
    scenario.link_dataset(old_tin, 'POINTFILENAME')

    assert scenario.link_point_file_from_tin() is True

    point_file = scenario.input_file.get_value('POINTFILENAME')
    assert point_file.resource_id == tin.id
    assert point_file.path == 'Input/tin.points'
    assert old_tin not in scenario.linked_datasets


def test_scenario_link_point_file_from_tin_already_set(scenario_with_tin, recwarn):
    scenario, _, _ = scenario_with_tin
    scenario.link_point_file_from_tin()

    assert scenario.link_point_file_from_tin() is False


def test_scenario_link_point_file_from_tin_without_a_points_file(db_session, scenario_with_tin, tmp_path, recwarn):
    scenario, _, created = scenario_with_tin
    bare_tin = _mesh_dataset(db_session, scenario.project, tmp_path / 'bare', 'bare', with_points=False)
    created.append(bare_tin)
    scenario.link_dataset(bare_tin, 'INPUTDATAFILE')

    assert scenario.link_point_file_from_tin() is False

    assert scenario.input_file.get_value('POINTFILENAME') == FileDatabasePath()
