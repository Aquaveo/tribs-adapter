import os
from datetime import datetime
from pathlib import Path
import shutil
import subprocess
import sys

import osgeo
import pytz
import timezonefinder


def get_gmt_offset(lat, long):
    """Gets the GMT offset for a given latitude and longitude.

    Args:
        lat (float): Lattitude.
        long (float): Longitude

    Returns:
        gmt (float): The GMT offset in hours.
    """
    tf = timezonefinder.TimezoneFinder()
    timezone_str = tf.certain_timezone_at(lat=lat, lng=long)
    timezone = pytz.timezone(timezone_str)
    dt = datetime.now(timezone)
    return dt.utcoffset().total_seconds() / 3600


def safe_str(s):
    """Sanitize a string for use in file names and HTCondor job arguments.

    Strips leading/trailing whitespace, removes characters that are not
    alphanumeric, spaces, or underscores, and replaces internal spaces
    with underscores.

    Args:
        s (str): The input string to sanitize.

    Returns:
        str: The sanitized string.

    Examples:
        >>> safe_str('abc 123')
        'abc_123'
        >>> safe_str('abc_123')
        'abc_123'
        >>> safe_str('abc!@#123')
        'abc123'
        >>> safe_str('  abc 123  ')
        'abc_123'
    """
    s_safe = "".join([c for c in s if c.isalpha() or c.isdigit() or c in [' ', '_']]).strip()
    s_safe = s_safe.replace(' ', '_')
    return s_safe


def get_condor_fdb_root(debug=False):
    """This function should only be called in an app-available environment (don't call in job scripts)."""
    # Use CONDOR_FDB_ROOT_DIR if set, otherwise use FDB_ROOT_DIR
    dir = os.environ.get('CONDOR_FDB_ROOT_DIR', os.environ.get('FDB_ROOT_DIR', None))
    if not dir:
        raise RuntimeError('CONDOR_FDB_ROOT_DIR and FDB_ROOT_DIR environment variables not set.')
    return dir


def get_condor_proj_dir(debug=False):
    """This function should only be called in an app-available environment (don't call in job scripts)."""
    CONTAINER_PROJ_DIR = '/var/lib/condor/micromamba/envs/tethys/share/proj'

    # If in debug mode, use the local proj lib as fallback, otherwise use the container proj as fallback.
    # NOTE: Don't use pyproj.datadir.get_data_dir() here: pip-installed pyproj bundles its own proj.db (v4),
    # while the activated conda environment uses conda's proj.db (v6) via its proj activation hook. Condor
    # jobs must use the same proj.db as the local environment, so point at the env's share/proj explicitly.
    if debug:
        fallback = os.path.join(sys.prefix, 'share', 'proj')
    else:
        fallback = CONTAINER_PROJ_DIR

    dir = os.environ.get('CONDOR_PROJ_LIB', fallback)
    return {'PROJ_DATA': dir, 'PROJ_DEBUG': '3'}


def get_gdal_data_dirs(debug=False):
    """This function should only be called in an app-available environment (don't call in job scripts)."""
    CONTAINER_CONDA_PREFIX = '/var/lib/condor/micromamba/envs/tethys'
    CONTAINER_GDAL_DIR = 'share/gdal'
    CONTAINER_GDAL_PLUGINS = 'lib/python3.1/site-packages/osgeo/gdalplugins'

    if debug:
        gdal_path = os.path.dirname(osgeo.__file__)
        conda_prefix = os.environ.get('CONDA_PREFIX')
        gdal_driver_path = os.path.join(gdal_path, 'gdalplugins')
        gdal_data_path = os.path.join(conda_prefix, 'share', 'gdal')
    else:
        conda_prefix = '/var/lib/condor/micromamba/envs/tethys'
        gdal_data_path = os.path.join(CONTAINER_CONDA_PREFIX, CONTAINER_GDAL_DIR)
        gdal_driver_path = os.path.join(CONTAINER_CONDA_PREFIX, CONTAINER_GDAL_PLUGINS)

    gdal_data_path = os.environ.get('CONDOR_GDAL_DATA', gdal_data_path)
    gdal_driver_path = os.environ.get('CONDOR_GDAL_DRIVER_PATH', gdal_driver_path)

    return {'GDAL_DATA': gdal_data_path, 'GDAL_DRIVER_PATH': gdal_driver_path}


def get_mpl_config_dir(debug=False):
    """This function should only be called in an app-available environment (don't call in job scripts)."""
    # Condor jobs run with HOME=/nonexistent, so matplotlib can't create its default config/cache dir.
    dir = os.environ.get('CONDOR_MPLCONFIGDIR', '/tmp/matplotlib')
    return {'MPLCONFIGDIR': dir}


def get_numba_cache_dir(debug=False):
    """This function should only be called in an app-available environment (don't call in job scripts)."""
    # Condor jobs run with HOME=/nonexistent and a read-only site-packages, so numba has nowhere to write its cache.
    dir = os.environ.get('CONDOR_NUMBA_CACHE_DIR', '/tmp/numba_cache')
    return {'NUMBA_CACHE_DIR': dir}


def get_geoserver_ports(debug=False):
    return os.environ.get('GEOSERVER_CLUSTER_PORTS')


EARTHDATA_ENV_VARS = ('EARTHDATA_USERNAME', 'EARTHDATA_PASSWORD')


def get_condor_env(with_earthdata=False):
    """Build the condor environment variables string. This function should only be called in an app-available environment (don't call in job scripts).

    Args:
        with_earthdata(bool): Add the NASA Earthdata login (EARTHDATA_USERNAME, EARTHDATA_PASSWORD) of this
            environment. Condor writes a job's environment into its submit file and its ClassAd in clear text, so
            ask for it only for a job that downloads from Earthdata. One that is not set is left out.
    """  # noqa: E501
    from django.conf import settings
    debug = settings.DEBUG
    job_env = {
        'FDB_ROOT_DIR': get_condor_fdb_root(debug),
        'GEOSERVER_CLUSTER_PORTS': get_geoserver_ports(debug),
    }
    if with_earthdata:
        job_env.update({var: os.environ[var] for var in EARTHDATA_ENV_VARS if os.environ.get(var)})
    job_env.update(get_gdal_data_dirs(debug))
    job_env.update(get_condor_proj_dir(debug))
    job_env.update(get_mpl_config_dir(debug))
    job_env.update(get_numba_cache_dir(debug))
    job_env_str = ';'.join([f'{k}={v}' for k, v in job_env.items()])
    return job_env_str


def get_tribs_executable_path():
    """
    Gets the path the tRIBS executable.

    Returns:
        The path to the tRIBS executable.
    """
    script_path = Path(__file__)
    tribs_adapter_dir = script_path.parent.parent
    tribs_executable = tribs_adapter_dir.joinpath('tribs', 'tRIBS')
    return tribs_executable


def get_tribspar_executable_path():
    """
    Gets the path the tRIBSpar executable.

    Returns:
        The path to the tRIBSpar executable.
    """
    script_path = Path(__file__)
    tribs_adapter_dir = script_path.parent.parent
    tribs_executable = tribs_adapter_dir.joinpath('tribs', 'tRIBSpar')
    return tribs_executable


def get_mpi_launcher():
    """Locate ``mpirun`` and build the environment to launch the parallel tRIBS binary with.

    Condor jobs run with a minimal environment (often without a usable PATH), so ``mpirun`` is looked up on the PATH
    first and then next to the Python interpreter running the job (an MPI runtime installed in the same conda
    environment). The ``lib`` directory of that runtime is added to ``LD_LIBRARY_PATH`` so that tRIBSpar, which is
    dynamically linked against ``libmpi.so.40`` and ``libmpi_cxx.so.40`` without an rpath, can find the libraries.

    Returns:
        Tuple of the path to ``mpirun`` and the environment dictionary for the subprocess.

    Raises:
        FileNotFoundError: If no ``mpirun`` can be found.
    """
    env = os.environ.copy()
    mpirun = shutil.which('mpirun')
    if mpirun is None:
        candidate = Path(sys.executable).resolve().parent / 'mpirun'
        if candidate.exists():
            mpirun = str(candidate)
    if mpirun is None:
        raise FileNotFoundError(
            'mpirun was not found on the PATH or next to the Python interpreter. An MPI runtime (OpenMPI 4) is '
            'required to run tRIBSpar.'
        )
    lib_dir = Path(mpirun).resolve().parent.parent / 'lib'
    if lib_dir.is_dir():
        env['LD_LIBRARY_PATH'] = os.pathsep.join(p for p in [str(lib_dir), env.get('LD_LIBRARY_PATH')] if p)
    return mpirun, env


def run_tribs(project_dir, project_file, tribs_executable=None, silent=False, num_procs=None):
    """
    Executes tRIBS synchronously on a separate process.

    Args:
        project_dir(str): Directory containing the tRIBS project file.
        project_file(str): Name of tRIBS project file.
        num_procs(int): Number of MPI processes to launch (``mpirun -np``). Must equal the number of partitions in
            the GRAPHFILE (.reach), one process per partition. When None, mpirun picks the count itself (one per
            visible core), which does not match a partitioned model.

    Returns:
        CompletedProcess: represents the finished process.
    """
    if tribs_executable is None:
        tribs_executable = get_tribspar_executable_path()

    mpirun, mpi_env = get_mpi_launcher()

    # Command and arguments:  mpirun -np <num_procs> tRIBSpar tRIBS.in
    tribs_command = [mpirun]
    if num_procs is not None:
        tribs_command += ['-np', str(num_procs)]
    tribs_command += [os.path.join(project_dir, str(tribs_executable)), project_file]

    # Run tRIBS
    print(f'\nRunning tRIBS:\n\tWith command:  {tribs_command}\n')
    p = subprocess.run(tribs_command, capture_output=True, universal_newlines=True, cwd=project_dir, env=mpi_env)

    if not silent:
        try:
            stdout = p.stdout.split('\n')
            for line in stdout:
                print(line)
        except AttributeError:
            print('An unexpected error occurred when writing stdout...')

        try:
            stderr = p.stderr.split('\n')
            for line in stderr:
                print(line)
        except AttributeError:
            print('An unexpected error occurred when writing stderr...')

    return p
