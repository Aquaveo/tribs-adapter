"""A job decorator for workflow steps whose later jobs must not run after an earlier one fails."""
import functools
import logging
import sys
import traceback

from tethysext.atcore.services.resource_workflows.decorators import workflow_step_job

log = logging.getLogger(__name__)


def _finish_step_as_failed(step, resource, resource_db_session):
    """Give the step the status and locks that its finalize job would have given it.

    atcore adds a finalize job to the end of each step's DAG. It sets the step's status from the statuses of the
    other jobs, and applies the step's lock options. DAGMan does not run it when a job before it fails, so the step
    would stay Working. This does that job's work for the failed case, and never raises.
    """
    try:
        step.set_status(step.ROOT_STATUS_KEY, step.STATUS_FAILED)
        options = step.options
        if options.get('lock_resource_on_job_complete'):
            resource.acquire_user_lock()
        if options.get('lock_workflow_on_job_complete'):
            step.workflow.acquire_user_lock()
        if options.get('unlock_resource_on_job_complete'):
            resource.release_user_lock()
        if options.get('unlock_workflow_on_job_complete'):
            step.workflow.release_user_lock()
        resource_db_session.commit()
    except Exception:
        log.exception('Could not record that the step failed.')
        traceback.print_exc(file=sys.stderr)


def workflow_step_job_that_stops_the_dag(job_func):
    """atcore's workflow_step_job, for a job whose failure must stop the jobs that depend on it.

    workflow_step_job catches an exception from the job, records the job as Failed and prints the error, and the
    process still exits with code 0. DAGMan takes that for success and starts the next job: Run Simulation went on to
    run tRIBS on a model that was never assembled, and the assembly error was buried under tRIBS's.

    With this decorator the error is recorded and printed in the same way, the step is marked Failed, and the process
    exits with code 1, so DAGMan starts no job that depends on this one.
    """
    failed = []

    @functools.wraps(job_func)
    def recording_job(*args, **kwargs):
        try:
            return job_func(*args, **kwargs)
        except Exception:
            failed.append(True)
            _finish_step_as_failed(kwargs.get('step'), kwargs.get('resource'), kwargs.get('resource_db_session'))
            raise

    result = workflow_step_job(recording_job)
    if failed:
        sys.exit(1)
    return result
