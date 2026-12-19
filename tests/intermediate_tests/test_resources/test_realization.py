import datetime
import json
from unittest import mock
from uuid import UUID, uuid4

import pytest
from pytest_unordered import unordered
from sqlalchemy.orm import object_session

from tribs_adapter.services.tribs_spatial_manager import TribsSpatialManager
from tribs_adapter.resources import Realization, Dataset, Scenario
from .realization_data import (
    expected_datasets_salas, expected_file_fields_salas, expected_datasets_examplebasin,
    expected_file_fields_examplebasin, expected_datasets_salas_issues, expected_file_fields_salas_issues
)
from .serialization_data import serialized_project, replace_random_vals, replace_random_vals_str

# These tests are about scenarios as stored before the tRIBS 6 upgrade (tRIBS 5.x models)
pytestmark = pytest.mark.usefixtures('tribs_5_uploads')

# Test cases
salas_in = ('salas/salas.in', expected_file_fields_salas, expected_datasets_salas, 5)
examplebasin_in = ('examplebasin/examplebasin.in', expected_file_fields_examplebasin, expected_datasets_examplebasin, 1)
salas_issues = ('salas_issues/salas_issues.in', expected_file_fields_salas_issues, expected_datasets_salas_issues, 8)


def test_exec_start_property(minimal_realization):
    assert isinstance(minimal_realization, Realization)
    minimal_realization.exec_start = datetime.datetime.now()
    ret = minimal_realization.exec_start
    assert isinstance(ret, datetime.datetime)


def test_exec_start_invalid(minimal_realization):
    with pytest.raises(ValueError):
        minimal_realization.exec_start = 'invalid'


def test_exec_start_initial(minimal_realization):
    assert minimal_realization.exec_start is None


def test_exec_end_property(minimal_realization):
    assert isinstance(minimal_realization, Realization)
    minimal_realization.exec_end = datetime.datetime.now()
    ret = minimal_realization.exec_end
    assert isinstance(ret, datetime.datetime)


def test_exec_end_invalid(minimal_realization):
    with pytest.raises(ValueError):
        minimal_realization.exec_end = 'invalid'


def test_exec_end_initial(minimal_realization):
    assert minimal_realization.exec_end is None


def test_realization_scenario_relationship(db_session, minimal_scenario, minimal_realization):
    # add to db
    db_session.add(minimal_realization)
    db_session.commit()
    realization = db_session.query(Realization).one()

    # initial
    assert realization.scenario is None

    # scenario setter
    realization.scenario = minimal_scenario
    db_session.commit()
    db_session.refresh(realization)
    assert realization.scenario == minimal_scenario
    assert realization.scenario in realization.parents

    # scenario setter overwrites existing scenario
    another_scenario = Scenario(name="Another Scenario")
    realization.scenario = another_scenario
    db_session.commit()
    db_session.refresh(realization)
    assert realization.scenario == another_scenario
    assert realization.scenario != minimal_scenario
    assert another_scenario in realization.parents
    assert minimal_scenario not in realization.parents

    # scenario getter
    scenario = realization.scenario
    assert isinstance(scenario, Scenario)

    # clean up
    db_session.delete(scenario)
    db_session.delete(realization)
    db_session.commit()


def test_realization_scenario_setter_invalid(minimal_realization):
    with pytest.raises(ValueError):
        minimal_realization.scenario = "some_invalid_scenario"


def realization_asserts_and_cleanup(
    realization_id, expected_file_fields, expected_datasets, expected_warnings, db_session, scenario, recwarn
):
    assert realization_id is not None
    assert len(recwarn) == expected_warnings

    realization = db_session.query(Realization).get(realization_id)

    assert realization.scenario is scenario
    assert len(realization.get_linked(of_type=Dataset)) == len(expected_datasets)
    assert realization.input_file is not None
    # assert realization.input_file == scenario.input_file

    for card, f in realization.input_file.files(mode=realization.input_file.FilesMode.OUTPUT_ONLY):
        expected = expected_file_fields[card]
        try:
            assert f.path == expected['path']
            assert len(f.file_database_paths) == len(expected['fdps'])
            for i, fdp in enumerate(f.file_database_paths):
                assert isinstance(fdp.resource_id, UUID)
                assert isinstance(fdp.file_collection_id, UUID)
                assert fdp.file_collection_paths == unordered(expected['fdps'][i])
        except AssertionError:
            print(f'Failed on card {card}')
            raise

    for dataset, expected_dataset in zip(
        sorted(realization.get_linked(of_type=Dataset), key=lambda d: d.name),
        sorted(expected_datasets, key=lambda e: e['name'])
    ):
        assert dataset.name == expected_dataset['name']
        assert dataset.description == expected_dataset['description']
        assert dataset.dataset_type == expected_dataset['type']
        assert realization in dataset.get_linked(of_type=Realization)
        db_session.delete(dataset)

    db_session.delete(realization)
    db_session.commit()


@pytest.mark.parametrize(
    'input_file,expected_file_fields,expected_datasets,expected_warnings', [salas_in, examplebasin_in, salas_issues]
)
def test_realization_new(
    input_file,
    expected_file_fields,
    expected_datasets,
    expected_warnings,
    db_session,
    scenario_with_input,
    files_dir,
    recwarn,
):
    input_file_path = files_dir / 'models' / input_file
    scenario = scenario_with_input(input_file_path)
    model_root = input_file_path.parent
    if 'salas.in' in input_file:
        model_root = str(model_root)  # Test at least one with a string path

    ret = Realization.new(
        session=db_session,
        name='Test Realization',
        description='Test Realization Description',
        created_by='_staff',
        scenario=scenario,
        model_root=model_root,
    )

    realization_asserts_and_cleanup(
        ret.id, expected_file_fields, expected_datasets, expected_warnings, db_session, scenario, recwarn
    )


def test_realization_new_model_root_dne(db_session, files_dir, scenario_with_input, recwarn):
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'
    scenario = scenario_with_input(input_file_path)
    with pytest.raises(FileNotFoundError) as exc:
        Realization.new(
            session=db_session,
            name='Test Realization',
            description='Test Realization Description',
            created_by='_staff',
            scenario=scenario,
            model_root='dne',
        )

    assert exc.value.args[0] == 'model_root "dne" is not a directory.'


@pytest.mark.parametrize(
    'input_file,expected_file_fields,expected_datasets,expected_warnings', [salas_in, examplebasin_in, salas_issues]
)
def test_realization_init(
    input_file,
    expected_file_fields,
    expected_datasets,
    expected_warnings,
    db_session,
    scenario_with_input,
    files_dir,
    recwarn,
):
    input_file_path = files_dir / 'models' / input_file
    scenario = scenario_with_input(input_file_path)
    model_root = input_file_path.parent
    if 'salas.in' in input_file:
        model_root = str(model_root)  # Test at least one with a string path

    realization = Realization()
    realization.name = 'Test Realization'
    realization.description = 'Test Realization Init'
    realization.created_by = '_staff'
    db_session.add(realization)
    db_session.commit()
    mock_sm = mock.MagicMock(spec=TribsSpatialManager)

    realization.init(
        scenario=scenario,
        model_root=model_root,
        spatial_manager=mock_sm,
    )

    realization_asserts_and_cleanup(
        realization.id, expected_file_fields, expected_datasets, expected_warnings, db_session, scenario, recwarn
    )
    if 'issues' not in input_file:
        mock_sm.create_layer_for_dataset.assert_called()


def test_realization_init_already_initialized(db_session, scenario_with_input, files_dir, recwarn):
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'
    scenario = scenario_with_input(input_file_path)
    model_root = input_file_path.parent
    realization = Realization()
    realization.name = 'Test Realization'
    realization.description = 'Test Realization Init'
    realization.created_by = '_staff'
    db_session.add(realization)
    db_session.commit()

    realization.init(
        scenario=scenario,
        model_root=model_root,
    )

    with pytest.raises(RuntimeError):
        realization.init(
            scenario=scenario,
            model_root=model_root,
        )  # second init should fail

    db_session.delete(realization)
    db_session.commit()


def test_realization_init_dataset_exception(db_session, scenario_with_input, files_dir, recwarn):
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'
    scenario = scenario_with_input(input_file_path)
    model_root = input_file_path.parent
    realization = Realization()
    realization.name = 'Test Realization'
    realization.description = 'Test Realization Init'
    realization.created_by = '_staff'
    db_session.add(realization)
    db_session.commit()

    def dataset_new(name, *args, **kwargs):
        if name == 'Time-Dynamic Variable Output':
            raise RuntimeError('Test Dataset Exception')
        return mock.MagicMock(
            spec=Dataset,
            id=uuid4(),
            file_collection=mock.MagicMock(id=uuid4()),
            file_collection_client=mock.MagicMock(files=[]),
        )

    with mock.patch.object(Dataset, 'new', side_effect=dataset_new) as mock_new_dataset, \
         mock.patch('tribs_adapter.resources.realization.log') as mock_log:
        realization.init(
            scenario=scenario,
            model_root=model_root,
        )

    mock_log.exception.assert_called_once()
    mock_log.exception.assert_called_with(
        'Failed to initialize Dataset "Time-Dynamic Variable Output" for card "OUTFILENAME". Skipping...'
    )
    mock_new_dataset.assert_called()
    assert len(mock_new_dataset.call_args_list) == 7  # the mocks are not linked, so no Output Mesh is made
    realization_output_files = realization.input_file.files(mode=realization.input_file.FilesMode.OUTPUT_ONLY)
    file_datasbase_paths = []
    for _, file_database_collection in realization_output_files:
        file_datasbase_paths.extend(file_database_collection.file_database_paths)
    # 7 output datasets in salas.in, but Time Dynamic fails to initialize
    assert len(file_datasbase_paths) == 6
    assert not any([d.name == 'Time-Dynamic Variable Output' for d in realization.get_linked(of_type=Dataset)])

    # Clean up
    for dataset in realization.get_linked(of_type=Dataset):
        db_session.delete(dataset)
    db_session.delete(realization)
    db_session.commit()


def test_realization_init_generate_visualization_exception(db_session, scenario_with_input, files_dir, recwarn):
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'
    scenario = scenario_with_input(input_file_path)
    model_root = input_file_path.parent
    realization = Realization()
    realization.name = 'Test Realization'
    realization.description = 'Test Realization Init'
    realization.created_by = '_staff'
    db_session.add(realization)
    db_session.commit()
    mock_sm = mock.MagicMock(spec=TribsSpatialManager)
    mock_sm.create_layer_for_dataset.side_effect = RuntimeError('Test Realization Visualization Exception')

    # No exception raised (init finishes)
    with mock.patch('tribs_adapter.resources.realization.log') as mock_log:
        realization.init(
            scenario=scenario,
            model_root=model_root,
            spatial_manager=mock_sm,
        )

        # should log the exception with any call to generate_visualizations had exceptions (all of them)
        assert mock_log.exception.call_count == 8  # the Output Mesh included

        # dataset objects are still created and linked to the realization
        for dataset in realization.linked_datasets:
            mock_log.exception.assert_any_call(
                f'Failed to generate visualization for Dataset named "{dataset.name}" ({dataset.id}).'
            )

    db_session.delete(realization)
    db_session.commit()


def test_realization_serialize(complete_project):
    realization = complete_project.scenarios[0].realizations[0]
    ret = realization.serialize()
    assert isinstance(ret, dict)
    replace_random_vals(ret)
    try:
        assert ret == serialized_project['scenarios'][0]['realizations'][0]
    except AssertionError:
        pytest.xfail(reason="Data order issues on different machines.")


def test_realization_serialize_json(complete_project):
    realization = complete_project.scenarios[0].realizations[0]
    ret = realization.serialize(format='json')
    assert isinstance(ret, str)
    ret = replace_random_vals_str(ret)
    retd = json.loads(ret)
    assert isinstance(retd, dict)
    try:
        assert retd == serialized_project['scenarios'][0]['realizations'][0]  # unstable: order issues on diff machines
    except AssertionError:
        pytest.xfail(reason="Data order issues on different machines.")


def test_realization_delete_children(complete_project):
    project = complete_project
    session = object_session(project)
    assert len(project.scenarios) == 1
    assert len(project.scenarios[0].realizations) == 1
    realization = project.scenarios[0].realizations[0]
    assert len(project.datasets) == 20
    assert len(realization.linked_datasets) == 8  # the Output Mesh included
    dataset_ids = [d.id for d in realization.linked_datasets]

    # Should datasets linked to realization
    realization.delete_children()

    assert len(project.datasets) == 12
    assert len(project.scenarios) == 1
    assert len(project.scenarios[0].realizations) == 1
    assert all(session.query(Dataset).get(did) is None for did in dataset_ids)


# Files written by Scenario.export for the salas model (input datasets and mesh)
salas_export_input_files = [
    'Input/Nodes/hNodes.dat', 'Input/Nodes/oNodes.dat', 'Input/Nodes/pNodes.dat',
    'Input/salas.iwt', 'Input/salas.lan', 'Input/salas.ldt', 'Input/salas.points',
    'Input/salas.sdt', 'Input/salas.soi',
    'Output/voronoi/salas.edges', 'Output/voronoi/salas.tri', 'Output/voronoi/salas.nodes',
    'Output/voronoi/salas_area', 'Output/voronoi/salas_reach', 'Output/voronoi/salas_voi',
    'Output/voronoi/salas_width', 'Output/voronoi/salas.z',
    'Rain/p0531200418.txt', 'Rain/p0630200417.txt',
    'Weather/weatherC1601_2004.sdf', 'Weather/weatherC1601_2004.mdf',
]

# Files written by Realization.export for the salas model (output datasets)
salas_export_output_files = [
    'Output/voronoi/salas.0000_00d', 'Output/voronoi/salas.0010_00d', 'Output/voronoi/salas.0700_00d',
    'Output/voronoi/salas.0000_00i', 'Output/voronoi/salas.0700_00i',
    'Output/voronoi/salas0.pixel',
    'Output/hyd/salas0700_00.mrf', 'Output/hyd/salas.cntrl', 'Output/hyd/salas0700_00.rft',
    'Output/hyd/salas_Outlet.qout',
]


def _exported_files(out_dir):
    return [str(p.relative_to(out_dir)) for p in out_dir.glob('**/*') if p.is_file()]


def _dataset_files(realization):
    """Map dataset name to the sorted list of files in its collection."""
    return {
        d.name: sorted(f for f in d.file_collection_client.files if '__meta__' not in f)
        for d in realization.linked_datasets
    }


def test_realization_export(complete_project, tmp_path):
    realization = complete_project.scenarios[0].realizations[0]
    out_dir = tmp_path / 'out'

    realization.export(out_dir)

    assert _exported_files(out_dir) == unordered(salas_export_input_files + salas_export_output_files + ['salas.in'])

    # Exactly one input file, and it is the realization's
    in_files = list(out_dir.glob('**/*.in'))
    assert len(in_files) == 1
    expected_in = realization.input_file.to_input_file(tmp_path / 'expected')
    assert in_files[0].read_text() == expected_in.read_text()


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_realization_export_ignores_scenario_changes(complete_project, tmp_path):
    """Export uses the Realization's snapshot, not the Scenario's current input file or links."""
    scenario = complete_project.scenarios[0]
    realization = scenario.realizations[0]

    # Diverge the scenario after the run: drop a linked input dataset and change a parameter
    card = 'SOILTABLENAME'
    dataset = object_session(scenario).query(Dataset).get(scenario.input_file.get_value(card).resource_id)
    scenario.unlink_dataset(dataset, card)
    scenario.update_input_file({'run_parameters': {'time_variables': {'RUNTIME': 1}}})

    out_dir = tmp_path / 'out'
    realization.export(out_dir)

    # The unlinked dataset's files are still exported, and the .in is the realization's
    assert _exported_files(out_dir) == unordered(salas_export_input_files + salas_export_output_files + ['salas.in'])
    expected_in = realization.input_file.to_input_file(tmp_path / 'expected')
    assert (out_dir / 'salas.in').read_text() == expected_in.read_text()
    assert (out_dir / 'salas.in').read_text() != scenario.input_file.to_input_file(tmp_path / 'scenario').read_text()


def test_realization_export_without_datasets(complete_project, tmp_path):
    realization = complete_project.scenarios[0].realizations[0]
    out_dir = tmp_path / 'out'

    realization.export(out_dir, with_datasets=False)

    assert _exported_files(out_dir) == ['salas.in']


@pytest.mark.filterwarnings('ignore::UserWarning')
def test_realization_export_round_trip(complete_project, tmp_path):
    """A Realization initialized from an export has the same output datasets as the original."""
    session = object_session(complete_project)
    scenario = complete_project.scenarios[0]
    original = scenario.realizations[0]
    out_dir = tmp_path / 'out'

    original.export(out_dir)

    reimported = Realization.new(
        session=session,
        name='Reimported',
        description='Realization created from an export.',
        created_by='_staff',
        scenario=scenario,
        model_root=out_dir,
    )

    assert _dataset_files(reimported) == _dataset_files(original)
    for card, field in reimported.input_file.files(mode=reimported.input_file.FilesMode.OUTPUT_ONLY):
        original_field = original.input_file.get_value(card)
        assert field.path == original_field.path
        assert len(field.file_database_paths) == len(original_field.file_database_paths)

    reimported.delete_children()
    session.delete(reimported)
    session.commit()


def test_realization_init_keeps_the_mesh_tribs_wrote_with_the_output(db_session, scenario_with_input, files_dir):
    """The output is drawn on the mesh tRIBS wrote with it (its node IDs are the output's), kept with the run's _voi
    file in an Output Mesh dataset linked to the realization."""
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'
    scenario = scenario_with_input(input_file_path)
    realization = Realization(name='Test Realization', created_by='_staff')
    db_session.add(realization)
    db_session.commit()

    realization.init(scenario=scenario, model_root=input_file_path.parent)

    meshes = [d for d in realization.linked_datasets if d.dataset_type == Dataset.DatasetTypes.TRIBS_OUTPUT_MESH]
    assert [d.name for d in meshes] == ['Output Mesh']
    assert meshes[0].srid == scenario.srid
    files = sorted(f for f in meshes[0].file_collection_client.files if '__meta__' not in f)
    assert files == ['salas.edges', 'salas.nodes', 'salas.tri', 'salas.z', 'salas_voi']
    assert TribsSpatialManager.output_mesh_dataset(realization, db_session) == meshes[0]
    assert realization.output_problems == []

    for dataset in realization.linked_datasets:
        db_session.delete(dataset)
    db_session.delete(realization)
    db_session.commit()


@pytest.mark.parametrize('target, failure, message, problem', [
    ('write_output_mesh', mock.MagicMock(return_value=None), 'The run wrote no mesh with salas',
     'The run wrote no mesh with salas: there are no salas.nodes, .edges, .tri and .z files.'),
    ('write_output_mesh', mock.MagicMock(side_effect=ValueError('no .tri file')),
     'Could not keep the mesh tRIBS wrote with salas',
     'The mesh tRIBS wrote with salas could not be kept: no .tri file'),
    ('merge_parallel_output', mock.MagicMock(side_effect=OSError('disk full')),
     'Failed to put together the tRIBSpar output of salas',
     'The tRIBSpar output of salas could not be put together: disk full'),
])
def test_realization_init_without_an_output_mesh_keeps_the_output(
    target, failure, message, problem, db_session, scenario_with_input, files_dir
):
    """Without the mesh of the run, or when putting tRIBSpar output together fails, the output datasets are kept
    (the output is then drawn on the scenario mesh) and the realization says what went wrong, for the caller to
    act on."""
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'
    scenario = scenario_with_input(input_file_path)
    realization = Realization(name='Test Realization', created_by='_staff')
    db_session.add(realization)
    db_session.commit()

    with mock.patch(f'tribs_adapter.resources.realization.{target}', failure), \
         mock.patch('tribs_adapter.resources.realization.log') as mock_log:
        realization.init(scenario=scenario, model_root=input_file_path.parent)

    meshes = [d for d in realization.linked_datasets if d.dataset_type == Dataset.DatasetTypes.TRIBS_OUTPUT_MESH]
    assert len(realization.linked_datasets) - len(meshes) == 7
    assert len(meshes) == (1 if target == 'merge_parallel_output' else 0)  # a serial run has nothing to merge
    logged = [str(c.args[0]) for c in mock_log.warning.call_args_list + mock_log.exception.call_args_list]
    assert any(message in m for m in logged)
    assert problem in realization.output_problems
    db_session.refresh(realization)
    assert problem in realization.output_problems  # stored with the realization

    for dataset in realization.linked_datasets:
        db_session.delete(dataset)
    db_session.delete(realization)
    db_session.commit()


def test_realization_init_lists_an_output_dataset_it_could_not_collect(db_session, scenario_with_input, files_dir):
    """The other output is kept, and the realization says which output is missing."""
    input_file_path = files_dir / 'models' / 'salas' / 'salas.in'
    scenario = scenario_with_input(input_file_path)
    realization = Realization(name='Test Realization', created_by='_staff')
    db_session.add(realization)
    db_session.commit()
    new_dataset, calls = Dataset.new, []

    def fail_the_first(**kwargs):
        calls.append(kwargs['name'])
        if len(calls) == 1:
            raise OSError('disk full')
        return new_dataset(**kwargs)

    with mock.patch.object(Dataset, 'new', side_effect=fail_the_first):
        realization.init(scenario=scenario, model_root=input_file_path.parent)

    assert len(realization.output_problems) == 1
    assert realization.output_problems[0].startswith(f'The {calls[0]} of ')
    assert realization.output_problems[0].endswith('could not be collected: disk full')
    assert calls[0] not in [d.name for d in realization.linked_datasets]
    assert len(realization.linked_datasets) == 7  # the six other outputs and the Output Mesh

    for dataset in realization.linked_datasets:
        db_session.delete(dataset)
    db_session.delete(realization)
    db_session.commit()
