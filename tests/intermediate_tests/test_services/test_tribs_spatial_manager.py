import datetime
import json
import os
from pathlib import Path
import requests
from unittest.mock import MagicMock

import pytest


def test_get_extent_for_project(tsm, minimal_project):
    """Test get_extent_for_project."""
    extent = tsm.get_extent_for_project()
    assert extent == [-124.67, 25.84, -66.95, 49.38]  # CONUS


def test_create_and_delete_all_layers(tsm, project_with_datasets, mock_geoserver_engine, mocker):
    """Test create_all_layers and delete_all_layers."""
    mock_get_extent_for_dataset = mocker.patch(
        'tribs_adapter.services.tribs_spatial_manager.TribsSpatialManager.get_extent_for_dataset',
        return_value=[-107.0, 38.0, -106.0, 39.0]
    )
    mock_get_data_for_files = mocker.patch(
        'tribs_adapter.services.tribs_spatial_manager.TribsSpatialManager.get_data_for_files',
        return_value=([-107.0, 38.0, -106.0, 39.0], [0, 39, -9999])
    )

    srid = 32613
    session = MagicMock()
    tsm.create_all_layers(project_with_datasets, srid, session=session, reload_config=False)
    assert mock_geoserver_engine.create_shapefile_resource.call_count == 1
    assert mock_geoserver_engine.create_coverage_layer.call_count == 6
    assert mock_geoserver_engine.enable_time_dimension.call_count == 4
    assert mock_get_extent_for_dataset.call_count == 5
    assert mock_get_data_for_files.call_count == 7
    tsm.delete_all_layers(project_with_datasets)
    assert mock_geoserver_engine.delete_layer.call_count == 1
    assert mock_geoserver_engine.delete_coverage_store.call_count == 6


def test_create_workspace(tsm, mock_geoserver_engine):
    """Test create_workspace."""
    tsm.create_workspace()
    mock_geoserver_engine.create_workspace.assert_called_once_with(tsm.WORKSPACE, tsm.URI)


def test_create_and_delete_all_styles(tsm, mock_geoserver_engine):
    """Test create_all_styles and delete_all_styles."""
    tsm.create_all_styles(overwrite=True)
    sld = str(
        Path(__file__).parent.parent.parent.parent / 'tribs_adapter' / 'templates' / 'sld_templates' /
        'parallel_partition.sld'
    )
    mock_geoserver_engine.create_style.assert_called_with(
        style_id='tribs:parallel_partition', sld_template=sld, sld_context={}, overwrite=True
    )
    assert mock_geoserver_engine.create_style.call_count == 8
    tsm.delete_all_styles()
    assert mock_geoserver_engine.delete_style.call_count == 7


def test_create_raster_timeseries_geotiff_timeout(tsm, mock_geoserver_engine, geotiff_timesereies_dataset, mocker):
    """Test create_raster_timeseries_geotiff_layer with a timeout."""
    mock_geoserver_engine.create_coverage_layer.side_effect = requests.RequestException('exception')
    mocker.patch('os.path.splitext', return_value=['p12345678', '.tif'])
    files = os.listdir(geotiff_timesereies_dataset.file_collection_client.path)
    fc = geotiff_timesereies_dataset.file_collection_client
    with pytest.raises(requests.RequestException):
        tsm.create_raster_timeseries_geotiff_layer(
            geotiff_timesereies_dataset,
            4326,
            raster_map_files=[os.path.join(fc.path, f) for f in files if not f.endswith('.json')]
        )


def test_projection_string_function(tsm, minimal_project):
    """Test the _get_projection_string function."""
    string1 = tsm._get_projection_string(minimal_project, 4326, proj_format=tsm.PRO_WKT)
    assert string1 == (
        'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563,'
        'AUTHORITY["EPSG","7030"]],AUTHORITY["EPSG","6326"]],PRIMEM["Greenwich",0,' +
        'AUTHORITY["EPSG","8901"]],UNIT["degree",0.0174532925199433,AUTHORITY' +
        '["EPSG","9122"]],AUTHORITY["EPSG","4326"]]'
    )

    with pytest.raises(ValueError):
        tsm._get_projection_string(minimal_project, 4326, proj_format='invalid')

    string2 = tsm._get_projection_string(minimal_project, 4326, proj_format=tsm.PRO_PROJ4)
    assert string2 == '+proj=longlat +datum=WGS84 +no_defs '


def _gltf_file_counts(dataset_path):
    """(number of .glb files, number of legend PNGs) in the dataset's ``gltf`` directory."""
    gltf_files = os.listdir(os.path.join(dataset_path, 'gltf'))
    return len([f for f in gltf_files if f.endswith('.glb')]), len([f for f in gltf_files if f.endswith('_legend.png')])


def test_create_time_integrated_raster_layer(tsm, time_integrated_dataset, node_file_dataset):
    """Time-integrated output is shown at the end of the run only: of the _i files (hour 0 and hour 10) the last one
    is rendered, so every variable has a single time step. Without a variable table every column is rendered."""
    meta = tsm.create_tribs_tin_layer(node_file_dataset, 32613, time_integrated_dataset)

    dataset_path = time_integrated_dataset.file_collection_client.path
    # 55 variables, one glTF file and one legend each, all from the last file
    assert _gltf_file_counts(dataset_path) == (55, 55)
    assert len(meta['files']) == 55
    assert {os.path.basename(f['output_file']) for f in meta['files']} == {'examplebasin.0010_00i'}
    # The dataset keeps both _i files
    assert {f for f in os.listdir(dataset_path) if f.endswith('_00i')} == {
        'examplebasin.0000_00i', 'examplebasin.0010_00i'
    }

    # The viz attribute groups the glTF files into per-variable time series and survives JSON serialization
    viz = tsm._build_gltf_viz(
        time_integrated_dataset, meta, start_date=datetime.datetime(2004, 6, 1), fallback_step_hours=10
    )
    assert viz['type'] == 'gltf'
    assert len(viz['url']) == 55 and len(viz['legend']) == 55
    assert viz['url'] == sorted(viz['url'])
    url_dir = os.path.join(
        str(time_integrated_dataset.file_collection.file_database_id), str(time_integrated_dataset.file_collection.id),
        'gltf'
    )
    assert all(u.startswith(url_dir) for u in viz['url'])
    variables = {v['name']: v for v in viz['variables']}
    assert 'ID' not in variables and 'BndCd' not in variables
    assert 'AvLeafAI' in variables
    av_sm = variables['AvSM']
    # One time step, at the time of the last file: this is the time the legend shows
    (step,) = av_sm['timesteps']
    assert (step['hours'], step['time']) == (10, '2004-06-01T10:00:00Z')
    assert step['url'].endswith('0010_00i_AvSM.glb') and step['legend'].endswith('_AvSM_legend.png')
    assert av_sm['start'] == av_sm['end'] == '2004-06-01T10:00:00Z'
    # The value range the colors are scaled to, for client-drawn legends
    assert isinstance(av_sm['min'], float) and isinstance(av_sm['max'], float) and av_sm['min'] < av_sm['max']
    assert step['url'] in viz['url'] and step['legend'] in viz['legend']

    time_integrated_dataset.set_attribute('viz', viz)
    serialized = time_integrated_dataset.serialize()
    assert serialized['viz']['variables'] == viz['variables']

    tsm.delete_tribs_tin_layer(time_integrated_dataset)
    assert not os.path.exists(os.path.join(dataset_path, 'gltf'))


def test_create_time_integrated_layer_offers_only_sheet_variables(tsm, time_integrated_dataset, node_file_dataset):
    """With the integrated variable table only priority and secondary variables are rendered, labelled and scaled."""
    meta = tsm.create_tribs_tin_layer(node_file_dataset, 32613, time_integrated_dataset, variable_kind='integrated')
    dataset_path = time_integrated_dataset.file_collection_client.path
    # examplebasin _i header: 6 priority (Z, AvSM, AvRtM, peakWE, cSnSub, cSnEvap) + 9 secondary, each written once
    # (from the last file)
    assert _gltf_file_counts(dataset_path) == (15, 15)
    written = [f['variable'] for f in meta['files']]
    assert 'BndCd' not in written and 'Ks' not in written and 'VAr' not in written

    viz = tsm._build_gltf_viz(time_integrated_dataset, meta, variable_kind='integrated')
    names = [v['name'] for v in viz['variables']]
    assert names[:6] == ['Z', 'AvSM', 'AvRtM', 'peakWE', 'cSnSub', 'cSnEvap']  # priority first, file order
    assert [v['tier'] for v in viz['variables']] == ['priority'] * 6 + ['secondary'] * 9
    av_sm = next(v for v in viz['variables'] if v['name'] == 'AvSM')
    assert (av_sm['label'], av_sm['units']) == ('Mean Surface Soil Moisture (Top 10 cm)', '% saturation')
    assert av_sm['factor'] == 100.0 and 0 <= av_sm['min'] <= av_sm['max'] <= 100
    assert av_sm['description']
    json.dumps(viz)
    tsm.delete_tribs_tin_layer(time_integrated_dataset)


def test_create_time_dynamic_layer_scales_snow_losses_by_the_met_time_step(
    tsm, time_dynamic_dataset, node_file_dataset, mocker
):
    """The snow losses in total ET are depths per met time step: with a half-hour step they count double per hour."""
    from tribs_adapter.io.tribs_mesh import tRIBSMeshViz
    add = mocker.spy(tRIBSMeshViz, 'add_derived_variable')

    tsm.create_tribs_tin_layer(
        node_file_dataset, 32613, time_dynamic_dataset, output_variables=['TotalET'], variable_kind='dynamic',
        met_step_hours=0.5,
    )

    terms = {call.args[1]: call.args[2] for call in add.call_args_list}
    assert terms['TotalET'] == [('ET', 1.0), ('SnSub', -20.0), ('SnEvap', -20.0), ('IntSub', -20.0)]
    assert terms['SnowWE'] == [('IWE', 10.0), ('LWE', 10.0)]
    tsm.delete_tribs_tin_layer(time_dynamic_dataset)


def test_create_time_dynamic_layer_offers_only_sheet_variables(tsm, time_dynamic_dataset, node_file_dataset):
    """With the dynamic variable table the priority and secondary variables are rendered, then the columns the sheet
    does not list. Snow water equivalent and total ET are computed from their columns, which are then not rendered
    by themselves. A variable that is the same in both time steps is written once and shared by them."""
    meta = tsm.create_tribs_tin_layer(
        node_file_dataset, 32613, time_dynamic_dataset, variable_kind='dynamic', met_step_hours=1.0
    )
    dataset_path = time_dynamic_dataset.file_collection_client.path
    gltf_files = os.listdir(os.path.join(dataset_path, 'gltf'))
    written = [f['variable'] for f in meta['files']]
    # 21 variables. SoilID and LUseID are only in the first file; the other 19 have an entry per time step, and
    # those that do not change between the 2 time steps share one glTF file.
    assert len(written) == 19 * 2 + 2
    distinct_files = {os.path.basename(f['gltf']) for f in meta['files']}
    assert sorted(f for f in gltf_files if f.endswith('.glb')) == sorted(distinct_files)
    # 7 variables differ between the 2 time steps and have a file for each; the other 14 have one file
    files_by_variable = {}
    for f in meta['files']:
        files_by_variable.setdefault(f['variable'], set()).add(f['gltf'])
    changing = sorted(variable for variable, files in files_by_variable.items() if len(files) == 2)
    assert changing == ['EvpSoil', 'GFlux', 'HFlux', 'LFlux', 'RootMoist', 'SoilMoist', 'TotalET']
    assert len(distinct_files) == 7 * 2 + 14
    assert len([f for f in gltf_files if f.endswith('_legend.png')]) == 21
    assert not {'ID', 'Mu', 'Mi', 'Upack', 'StomRes'} & set(written)  # index, hidden and ignored columns
    assert not {'IWE', 'LWE', 'SnSub', 'SnEvap', 'IntSub', 'ET'} & set(written)  # shown combined instead

    viz = tsm._build_gltf_viz(
        time_dynamic_dataset, meta, start_date=datetime.datetime(2004, 6, 1), fallback_step_hours=10,
        variable_kind='dynamic',
    )
    names = [v['name'] for v in viz['variables']]
    # This build has no SnMelt column and writes VegFraction padded with spaces in the header
    assert names == [
        'Nwt', 'Rain', 'SnowWE', 'SoilMoist', 'RootMoist', 'EvpSoil', 'TotalET',
        'Srf', 'GFlux', 'HFlux', 'LFlux', 'Qstrm', 'VegFraction', 'LeafAI',
        'Z', 'S', 'CAr', 'SWE', 'DU', 'SoilID', 'LUseID',
    ]
    assert [v['tier'] for v in viz['variables']] == ['priority'] * 7 + ['secondary'] * 7 + [None] * 7
    variables = {v['name']: v for v in viz['variables']}
    nwt = variables['Nwt']
    assert (nwt['label'], nwt['units'], nwt['factor']) == ('Depth to Groundwater', 'm', 0.001)
    snow_we, total_et = variables['SnowWE'], variables['TotalET']
    assert (snow_we['label'], snow_we['units'], snow_we['factor']) == ('Snow Water Equivalent', 'mm', 1.0)
    assert (total_et['label'], total_et['units'], total_et['factor']) == ('Evapotranspiration', 'mm/hr', 1.0)
    assert total_et['min'] <= total_et['max'] and total_et['description']
    steps = {name: [t['hours'] for t in v['timesteps']] for name, v in variables.items()}
    assert steps.pop('SoilID') == [0] and steps.pop('LUseID') == [0]
    assert set(map(tuple, steps.values())) == {(0, 10)}
    urls = {name: [t['url'] for t in v['timesteps']] for name, v in variables.items()}
    assert urls['VegFraction'][0] == urls['VegFraction'][1]  # never changes: one file for both time steps
    assert urls['TotalET'][0] != urls['TotalET'][1]
    json.dumps(viz)

    tsm.delete_tribs_tin_layer(time_dynamic_dataset)
    assert not os.path.exists(os.path.join(dataset_path, 'gltf'))


def test_create_tribs_tin_layer(tsm, tin_dataset, tin_dataset_empty, tin_output_dataset):
    # Ensure empty dataset throws value error
    with pytest.raises(ValueError):
        tsm.create_tribs_tin_layer(tin_dataset_empty, 32613)

    tsm.delete_tribs_tin_layer(tin_dataset)

    tin_dataset_path = tin_dataset.file_collection_client.path
    tin_output_dataset_path = tin_output_dataset.file_collection_client.path
    tsm.create_tribs_tin_layer(tin_dataset, 32613)
    assert os.path.exists(os.path.join(tin_dataset_path, 'gltf'))
    assert len(os.listdir(os.path.join(tin_dataset_path, 'gltf'))) == 2

    tsm.create_tribs_tin_layer(tin_dataset, 32613, output_dataset=tin_output_dataset, output_variables=['S', 'ET'])
    # ET for each of the 5 time steps, the slope (the same in all of them) once; one legend each
    assert _gltf_file_counts(tin_output_dataset_path) == (6, 2)

    # Creating the layer again replaces the files instead of adding to them
    tsm.create_tribs_tin_layer(tin_dataset, 32613, output_dataset=tin_output_dataset, output_variables=['S', 'ET'])
    assert _gltf_file_counts(tin_output_dataset_path) == (6, 2)

    tsm.delete_tribs_tin_layer(tin_output_dataset)
    assert not os.path.exists(os.path.join(tin_output_dataset_path, 'gltf'))
