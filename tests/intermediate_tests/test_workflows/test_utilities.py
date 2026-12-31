import os
import sys
from unittest import mock
import pytest

from tribs_adapter.workflows.utilities import (
    get_gmt_offset, safe_str, get_condor_fdb_root, get_condor_proj_dir, get_geoserver_ports, get_gdal_data_dirs,
    get_mpl_config_dir, get_condor_env
)


def test_get_gmt_ofset():
    assert get_gmt_offset(0, 0) == 0
    assert get_gmt_offset(90, 0) == 0
    assert get_gmt_offset(0, 180) == 12
    assert (get_gmt_offset(42, -112) == -6.0 or get_gmt_offset(42, -112) == -7.0)


def test_safe_str():
    assert safe_str('abc123') == 'abc123'
    assert safe_str('abc 123') == 'abc_123'
    assert safe_str('abc_123') == 'abc_123'
    assert safe_str('abc!@#123') == 'abc123'
    assert safe_str('  abc 123  ') == 'abc_123'


def test_get_condor_fdb_root():
    with mock.patch.dict('os.environ', {'CONDOR_FDB_ROOT_DIR': '/some/path/condor'}, clear=True):
        assert get_condor_fdb_root(debug=True) == '/some/path/condor'
        assert get_condor_fdb_root(debug=False) == '/some/path/condor'

    with mock.patch.dict('os.environ', {'FDB_ROOT_DIR': '/some/path/nocondor'}, clear=True):
        assert get_condor_fdb_root(debug=True) == '/some/path/nocondor'
        assert get_condor_fdb_root(debug=False) == '/some/path/nocondor'

    with mock.patch.dict(
        'os.environ', {
            'FDB_ROOT_DIR': '/some/path/nocondor',
            'CONDOR_FDB_ROOT_DIR': '/some/path/condor',
        }, clear=True
    ):
        assert get_condor_fdb_root(debug=True) == '/some/path/condor'
        assert get_condor_fdb_root(debug=False) == '/some/path/condor'

    with pytest.raises(RuntimeError) as exc, mock.patch.dict('os.environ', {}, clear=True):
        get_condor_fdb_root(debug=True)
        get_condor_fdb_root(debug=False)

    assert 'CONDOR_FDB_ROOT_DIR and FDB_ROOT_DIR environment variables not set.' in str(exc.value)


def test_get_condor_proj_dir():
    with mock.patch.dict('os.environ', {}, clear=True):
        assert get_condor_proj_dir(debug=True) == {
            'PROJ_DATA': os.path.join(sys.prefix, 'share', 'proj'), 'PROJ_DEBUG': '3'
        }
        assert get_condor_proj_dir(debug=False) == {
            'PROJ_DATA': '/var/lib/condor/micromamba/envs/tethys/share/proj',
            'PROJ_DEBUG': '3'
        }

    with mock.patch.dict('os.environ', {'CONDOR_PROJ_LIB': '/some/path/on/condor'}, clear=True):
        assert get_condor_proj_dir(debug=True) == {'PROJ_DATA': '/some/path/on/condor', 'PROJ_DEBUG': '3'}
        assert get_condor_proj_dir(debug=False) == {'PROJ_DATA': '/some/path/on/condor', 'PROJ_DEBUG': '3'}


def test_get_gdal_data_dirs():
    with mock.patch.dict('os.environ', {"CONDA_PREFIX": "/some/path"}, clear=True):
        ret = get_gdal_data_dirs(debug=True)
        assert ret['GDAL_DATA'] == "/some/path/share/gdal"
        assert get_gdal_data_dirs(debug=False) == {
            'GDAL_DATA': '/var/lib/condor/micromamba/envs/tethys/share/gdal',
            'GDAL_DRIVER_PATH': '/var/lib/condor/micromamba/envs/tethys/lib/python3.1/site-packages/osgeo/gdalplugins'
        }

    with mock.patch.dict(
        'os.environ', {
            "CONDA_PREFIX": "/some/path",
            "CONDOR_GDAL_DATA": "/some/path/gdal",
            "CONDOR_GDAL_DRIVER_PATH": "/some/path/gdalplugins"
        },
        clear=True
    ):
        assert get_gdal_data_dirs(debug=True) == {
            'GDAL_DATA': "/some/path/gdal",
            'GDAL_DRIVER_PATH': "/some/path/gdalplugins"
        }
        assert get_gdal_data_dirs(debug=False) == {
            'GDAL_DATA': "/some/path/gdal",
            'GDAL_DRIVER_PATH': "/some/path/gdalplugins"
        }


def test_get_mpl_config_dir():
    with mock.patch.dict('os.environ', {}, clear=True):
        assert get_mpl_config_dir(debug=True) == {'MPLCONFIGDIR': '/tmp/matplotlib'}
        assert get_mpl_config_dir(debug=False) == {'MPLCONFIGDIR': '/tmp/matplotlib'}

    with mock.patch.dict('os.environ', {'CONDOR_MPLCONFIGDIR': '/some/path/mpl'}, clear=True):
        assert get_mpl_config_dir(debug=True) == {'MPLCONFIGDIR': '/some/path/mpl'}
        assert get_mpl_config_dir(debug=False) == {'MPLCONFIGDIR': '/some/path/mpl'}


def test_get_geoserver_ports():
    with mock.patch.dict('os.environ', {}, clear=True):
        assert get_geoserver_ports(debug=True) is None
        assert get_geoserver_ports(debug=False) is None

    with mock.patch.dict('os.environ', {'GEOSERVER_CLUSTER_PORTS': '[8080,8081]'}, clear=True):
        assert get_geoserver_ports(debug=True) == '[8080,8081]'
        assert get_geoserver_ports(debug=False) == '[8080,8081]'


@pytest.mark.skip
def test_get_condor_env_not_debug(mocker):
    # Unable to mock settings...
    mock_settings = mocker.patch('django.conf.settings')
    mock_settings.DEBUG = False
    with mock.patch.dict(
        'os.environ', {
            "CONDA_PREFIX": "/some/path",
            "CONDOR_GDAL_DATA": "/some/path/gdal",
            "CONDOR_GDAL_DRIVER_PATH": "/some/path/gdalplugins",
            "CONDOR_PROJ_LIB": "/some/path/on/condor",
            "CONDOR_FDB_ROOT_DIR": '/some/path/condor',
            "FDB_ROOT_DIR": '/some/path/nocondor',
            'GEOSERVER_CLUSTER_PORTS': '[8080,8081]',
        },
        clear=True
    ):
        assert get_condor_env() == ""


@pytest.mark.skip
def test_get_condor_env_debug(mocker):
    # Unable to mock settings...
    mock_settings = mocker.patch('django.conf.settings')
    mock_settings.DEBUG = True
    with mock.patch.dict(
        'os.environ', {
            "CONDA_PREFIX": "/some/path",
            "CONDOR_GDAL_DATA": "/some/path/gdal",
            "CONDOR_GDAL_DRIVER_PATH": "/some/path/gdalplugins",
            "CONDOR_PROJ_LIB": "/some/path/on/condor",
            "CONDOR_FDB_ROOT_DIR": '/some/path/condor',
            "FDB_ROOT_DIR": '/some/path/nocondor',
            'GEOSERVER_CLUSTER_PORTS': '[8080,8081]',
        },
        clear=True
    ):
        assert get_condor_env() == ""


CONDOR_ENVIRON = {
    'CONDOR_FDB_ROOT_DIR': '/some/path/condor',
    'GEOSERVER_CLUSTER_PORTS': '[8080,8081]',
    'EARTHDATA_USERNAME': 'someone',
    'EARTHDATA_PASSWORD': 'secret',
}


def _condor_env(mocker, environ, **kwargs):
    """get_condor_env() as a dict, run with the given environment variables only."""
    mocker.patch('django.conf.settings', mocker.Mock(DEBUG=False))
    with mock.patch.dict('os.environ', environ, clear=True):
        return dict(pair.split('=', 1) for pair in get_condor_env(**kwargs).split(';'))


def test_get_condor_env_leaves_out_the_earthdata_login(mocker):
    env = _condor_env(mocker, CONDOR_ENVIRON)

    assert 'EARTHDATA_USERNAME' not in env
    assert 'EARTHDATA_PASSWORD' not in env
    assert 'secret' not in env.values()
    assert env['GEOSERVER_CLUSTER_PORTS'] == '[8080,8081]'


def test_get_condor_env_with_earthdata_adds_the_login(mocker):
    env = _condor_env(mocker, CONDOR_ENVIRON, with_earthdata=True)

    assert env['EARTHDATA_USERNAME'] == 'someone'
    assert env['EARTHDATA_PASSWORD'] == 'secret'


def test_get_condor_env_with_earthdata_leaves_out_a_login_that_is_not_set(mocker):
    environ = {key: value for key, value in CONDOR_ENVIRON.items() if key != 'EARTHDATA_PASSWORD'}

    env = _condor_env(mocker, environ, with_earthdata=True)

    assert env['EARTHDATA_USERNAME'] == 'someone'
    assert 'EARTHDATA_PASSWORD' not in env
