import math
import os
from pathlib import Path

from ..utilities import safe_str, get_condor_env

REQUEST_CPUS_PER_JOB = 1
CORES_PER_MACHINE = 8  # cores per Condor execute machine; MPI processes packed per parallel-universe slot
JOB_EXECUTABLES_DIR = Path(__file__).parent / 'job_executables'


def preprocess_parallel_partition_dataset_job_callback(condor_workflow):
    """
    Define the Condor Job for the Preprocess METIS Dataset step.

    Returns:
        list<dicts>: Condor Job dicts, one for each job.
    """
    condor_env = get_condor_env()
    resource_workflow = condor_workflow.resource_workflow
    step = resource_workflow.get_step_by_name("Select a Parallel Partitioning Dataset")
    dataset = step.get_parameter('form-values')['parallel_partitioning_dataset']
    dataset_name, dataset_id = dataset.split(':')
    dataset_name = safe_str(dataset_name)

    job_name = 'preprocess_parallel_partitioning_dataset'
    executable = f'{job_name}.py'
    job = {
        'name': job_name,
        'condorpy_template_name': 'vanilla_transfer_files',
        'category': 'generic_job',
        'remote_input_files': [str(JOB_EXECUTABLES_DIR / executable), ],
        'attributes': {
            'executable': executable,
            'arguments': [dataset_name, dataset_id],
            'transfer_input_files': [],
            'transfer_output_files': [],
            'environment': condor_env,
            'request_cpus': REQUEST_CPUS_PER_JOB
        }
    }
    return [job]


def build_run_jobs_callback(condor_workflow):
    """
    Define the Condor Job for the run step.

    Returns:
        list<dicts>: Condor Job dicts, one for each job.
    """
    condor_env = get_condor_env()
    resource_workflow = condor_workflow.resource_workflow
    job_executables_dir = Path(__file__).parent / 'job_executables'
    num_procs = resource_workflow.get_attribute('preprocess_parallel_partition_output').get('num_procs')

    assemble_job = {
        'name': 'assemble_files',
        'condorpy_template_name': 'vanilla_transfer_files',
        'remote_input_files': [os.path.join(job_executables_dir, 'assemble_files.py'), ],
        'attributes': {
            'executable': 'assemble_files.py',
            'transfer_output_files': ['tRIBS'],
            'environment': condor_env,
            'request_cpus': REQUEST_CPUS_PER_JOB
        },
    }

    # Parallel universe: Condor claims machine_count slots of request_cpus each, and openmpiscript (run on every
    # slot) has node 0 launch `mpirun -np $TRIBS_NUM_PROCS tRIBSpar tRIBS.in` across them, one MPI process per
    # partition in the GRAPHFILE (.reach). Up to CORES_PER_MACHINE processes are packed on each machine.
    machine_count = math.ceil(num_procs / CORES_PER_MACHINE)
    run_job = {
        'name': 'run_tribs',
        'condorpy_template_name': 'vanilla_transfer_files',
        'remote_input_files': [
            os.path.join(job_executables_dir, 'openmpiscript'),
        ],
        'attributes': {
            'universe': 'parallel',
            'executable': 'openmpiscript',
            'arguments': ['tRIBSpar', 'tRIBS.in'],
            'transfer_input_files': [
                '../assemble_files/tRIBS/Input',
                '../assemble_files/tRIBS/Output',
                '../assemble_files/tRIBS/Rain',
                '../assemble_files/tRIBS/Weather',
                '../assemble_files/tRIBS/tRIBS.in',
                '../assemble_files/tRIBS/tRIBSpar',
            ],
            'transfer_output_files': ['Output'],
            'environment': f'{condor_env};TRIBS_NUM_PROCS={num_procs}',
            'machine_count': machine_count,
            'request_cpus': min(num_procs, CORES_PER_MACHINE),
            'should_transfer_files': 'YES',
            # Remove a runaway job before it fills the disk (e.g. a flood of tRIBS warnings) or the memory of the
            # execute host (Condor does not enforce request_memory here). DiskUsage and ResidentSetSize are in KiB:
            # ~10 GB of scratch disk, ~14 GB of RAM across the job's processes.
            'periodic_remove': 'DiskUsage > 10000000 || ResidentSetSize > 14000000',
            'transfer_executable': 'TRUE',
            'when_to_transfer_output': 'ON_EXIT_OR_EVICT',
        },
        'parents': [assemble_job['name']],
        'use_atcore_args': False  # openmpiscript takes only the MPI executable and its arguments
    }

    realization_job = {
        'name': 'create_realization',
        'condorpy_template_name': 'vanilla_transfer_files',
        'remote_input_files': [os.path.join(job_executables_dir, 'create_realization.py'), ],
        'attributes': {
            'executable': 'create_realization.py',
            'transfer_input_files': [f'../{run_job["name"]}/Output'],
            'environment': condor_env,
            'request_cpus': REQUEST_CPUS_PER_JOB,
        },
        'parents': [run_job['name']],
    }

    return [assemble_job, run_job, realization_job]


def build_jobs_callback(condor_workflow):
    """
    Define the Condor Jobs for the run step.

    Returns:
        list<dicts>: Condor Job dicts, one for each job.
    """
    jobs = []
    condor_env = get_condor_env()
    resource_workflow = condor_workflow.resource_workflow

    # Get the selected scenarios
    points_step = resource_workflow.get_step_by_name('Generic Spatial Input Step')
    points_geometry = points_step.get_parameter('geometry')

    post_process_tif = []
    post_process_input_files = []
    post_process_parents = []

    # Create one job per point
    for idx, point in enumerate(points_geometry.get('features', [])):
        # Set up the job for the generic job
        executable = 'run_generic_job.py'
        point_name = safe_str(point.get('properties', {}).get('point_name', f'point_{idx + 1}'))
        job_name = f'run_{point_name}'
        output_filename = f'{job_name}_out.json'

        job = {
            'name': job_name,
            'condorpy_template_name': 'vanilla_transfer_files',
            'category': 'generic_job',
            'remote_input_files': [str(JOB_EXECUTABLES_DIR / executable), ],
            'attributes': {
                'executable': executable,
                'arguments': [point_name, idx, output_filename],
                'transfer_input_files': [f'../{executable}', ],
                'transfer_output_files': [output_filename, ],
                'environment': condor_env,
                'request_cpus': REQUEST_CPUS_PER_JOB
            }
        }

        # Add output file as input to post processing job
        post_process_tif.append(f'../{job_name}/{output_filename}')
        post_process_input_files.append(output_filename)

        # Add job as parent to post processing job
        post_process_parents.append(job['name'])

        # Add to workflow jobs
        jobs.append(job)

    # Setup post processing job
    post_process_executable = 'run_post_process.py'
    post_process_job = {
        'name': 'post_processing',
        'condorpy_template_name': 'vanilla_transfer_files',
        'remote_input_files': [str(JOB_EXECUTABLES_DIR / post_process_executable), ],
        'attributes': {
            'executable': post_process_executable,
            'arguments': [','.join(post_process_input_files)],
            'transfer_input_files': post_process_tif,
            'transfer_output_files': [],
            'request_cpus': REQUEST_CPUS_PER_JOB,
            'environment': condor_env,
        },
        'parents': post_process_parents,
    }
    jobs.append(post_process_job)

    return jobs
