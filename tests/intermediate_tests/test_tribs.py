import math
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tribs_adapter.tribs import get_tribs_path
from tribs_adapter.workflows.utilities import get_mpi_launcher, run_tribs

SALAS_V6 = Path(__file__).parents[1] / 'files' / 'models' / 'salas_v6'


def _skip_unless_ci(reason):
    """Skip a test that cannot run here, except in CI, where the binaries and an MPI runtime must be present."""
    if os.environ.get('CI'):
        pytest.fail(f'{reason}. CI must be able to run the bundled tRIBS binaries.')
    pytest.skip(reason)


def _mpi_environment():
    """The environment to run tRIBSpar in; skips (fails in CI) when no MPI runtime is installed."""
    try:
        _, env = get_mpi_launcher()
    except FileNotFoundError:
        _skip_unless_ci('mpirun (OpenMPI) not found')
    return env


def test_tribs_version():
    """Test that tRIBS executable exists and returns version information."""
    # Get the path to the tRIBS executable
    tribs_executable = get_tribs_path(parallel=False)
    if not tribs_executable.exists():
        _skip_unless_ci(f"tRIBS executable not found at {tribs_executable}")

    # Run tRIBS without arguments to get version information
    try:
        result = subprocess.run([str(tribs_executable)], capture_output=True, text=True, timeout=30)

        # tRIBS exits with code 1 when no input file is provided, but still shows version info
        # Check that version information is present in stdout or stderr
        version_output = result.stdout + result.stderr
        assert len(version_output.strip()) > 0, "No version information returned"

        # Check for specific version information
        assert 'tRIBS Version 6.0.1, Fall 2026' in version_output, "Version string not found in output"
        assert 'tRIBS Distributed Hydrologic Model' in version_output, "Program title not found in output"

        print(f"tRIBS version output: {version_output}")

    except subprocess.TimeoutExpired:
        pytest.fail("tRIBS command timed out")
    except Exception as e:
        pytest.fail(f"Failed to run tRIBS: {e}")


def test_tribspar_version():
    """Test that tRIBSpar executable exists and returns version information."""
    # Get the path to the tRIBSpar executable
    tribspar_executable = get_tribs_path(parallel=True)
    if not tribspar_executable.exists():
        _skip_unless_ci(f"tRIBSpar executable not found at {tribspar_executable}")

    # tRIBSpar needs OpenMPI's libmpi.so.40, which may not be on the loader's default path (a conda environment).
    env = _mpi_environment()

    # Run tRIBSpar without arguments to get version information
    try:
        result = subprocess.run([str(tribspar_executable)], capture_output=True, text=True, timeout=30, env=env)

        # tRIBSpar exits with code 1 when no input file is provided, but still shows version info
        # Check that version information is present in stdout or stderr
        version_output = result.stdout + result.stderr
        assert len(version_output.strip()) > 0, "No version information returned"

        # Check for specific version information
        assert 'tRIBS Version 6.0.1, Fall 2026' in version_output, "Version string not found in output"
        assert 'tRIBS Distributed Hydrologic Model' in version_output, "Program title not found in output"

        print(f"tRIBSpar version output: {version_output}")

    except subprocess.TimeoutExpired:
        pytest.fail("tRIBSpar command timed out")
    except Exception as e:
        pytest.fail(f"Failed to run tRIBSpar: {e}")


def test_tribspar_runs_a_v6_model_on_two_processes(tmp_path, monkeypatch):
    """The bundled tRIBSpar runs a tRIBS 6 model to the end under ``mpirun -np 2``, partitioning the mesh itself."""
    _mpi_environment()
    model_dir = tmp_path / 'salas_v6'
    shutil.copytree(SALAS_V6, model_dir)
    (model_dir / 'Output' / 'voronoi').mkdir(parents=True)
    # Containers run the tests as root and may offer a single core; mpirun refuses both unless told otherwise.
    monkeypatch.setenv('OMPI_ALLOW_RUN_AS_ROOT', '1')
    monkeypatch.setenv('OMPI_ALLOW_RUN_AS_ROOT_CONFIRM', '1')
    monkeypatch.setenv('OMPI_MCA_rmaps_base_oversubscribe', '1')

    result = run_tribs(
        str(model_dir), 'salas.in', tribs_executable=get_tribs_path(parallel=True), num_procs=2, timeout=300
    )

    output = result.stdout + result.stderr
    assert result.returncode == 0, output[-2000:]
    assert 'Simulation completed' in output, output[-2000:]
    outlet = (model_dir / 'Output' / 'voronoi' / 'salas_Outlet.qout').read_text().splitlines()
    assert outlet[0] == 'Time_hr,Qstrm_m3_s,Hlev_m'
    rows = [[float(value) for value in line.split(',')] for line in outlet[1:]]
    assert rows[-1][0] == pytest.approx(12.0)
    assert all(math.isfinite(value) for row in rows for value in row)
    # tRIBS 6 writes one set of files for all processes: no per-process ".0" / ".1" copies.
    assert not list((model_dir / 'Output' / 'voronoi').glob('*.[0-9]'))
