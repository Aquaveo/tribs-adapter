"""A job decorator for workflow steps whose later jobs must not run after an earlier one fails."""
from contextlib import contextmanager
import functools
import logging
import sys

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tethysext.atcore.models.app_users import ResourceWorkflowStep
from tethysext.atcore.services.resource_workflows.decorators import workflow_step_job
from tethysext.atcore.services.resource_workflows.helpers import parse_workflow_step_args
from tethysext.atcore.utilities import import_from_string

log = logging.getLogger(__name__)

LOCK_OPTIONS = ('lock_{}_on_job_complete', 'unlock_{}_on_job_complete')


@contextmanager
def _step_of_this_job():
    """The step and resource this job script was started for, on a session of their own.

    Yields:
        (session, step, resource), with the step's row locked as atcore locks it for its own status writes.
    """
    args, _ = parse_workflow_step_args()
    engine = create_engine(args.resource_db_url)
    session = sessionmaker(bind=engine)()
    try:
        # Importing the classes lets SQLAlchemy resolve the step's and the resource's polymorphic identities.
        resource_class = import_from_string(args.resource_class)
        import_from_string(args.workflow_class)
        step = session.query(ResourceWorkflowStep).populate_existing().with_for_update() \
            .filter_by(id=args.resource_workflow_step_id).one()
        resource = session.query(resource_class).get(args.resource_id)
        yield session, step, resource
    finally:
        session.close()
        engine.dispose()


def _apply_lock_options(step, resource):
    """Lock or unlock the resource and the workflow as the step's options ask, as the finalize job does."""
    options = step.options
    for name, lockable in (('resource', resource), ('workflow', step.workflow)):
        lock, unlock = (options.get(option.format(name)) for option in LOCK_OPTIONS)
        if lock and unlock:
            raise RuntimeError(f'The options to lock and to unlock the {name} when the job is done are both set.')
        if lock:
            lockable.acquire_user_lock()
        if unlock:
            lockable.release_user_lock()


def _finish_step_as_failed():
    """Give the step the status and locks that its finalize job would have given it. Never raises.

    atcore adds a finalize job to the end of each step's DAG. It sets the step's status from the statuses of the
    other jobs, and applies the step's lock options. DAGMan does not run it when a job before it fails, so the step
    would stay Working. This does that job's work for the failed case.

    It uses a session of its own: the job's session is closed by now, and may hold changes the job never finished.
    The status is committed before the locks are touched, so that a lock that cannot be applied does not lose it.
    """
    try:
        with _step_of_this_job() as (session, step, resource):
            step.set_status(step.ROOT_STATUS_KEY, step.STATUS_FAILED)
            session.commit()
            _apply_lock_options(step, resource)
            session.commit()
    except Exception:
        log.exception('Could not finish the step as failed. It may still show as running.')


def workflow_step_job_that_stops_the_dag(job_func):
    """atcore's workflow_step_job, for a job whose failure must stop the jobs that depend on it.

    workflow_step_job catches any exception, from the job or from its own preparation (the database connection, the
    step, the parameters file), records the job as Failed where it can, prints the error, and the process still exits
    with code 0. DAGMan takes that for success and starts the next job: Run Simulation went on to run tRIBS on a model
    that was never assembled, and the assembly error was buried under tRIBS's.

    With this decorator the error is recorded and printed in the same way. Then, unless the job ran to its end, the
    step is marked Failed and the process exits with code 1, so DAGMan starts no job that depends on this one.

    Use it only on a job that no other job of the step runs beside: the step's status is set from this job alone.
    """
    # atcore runs the job only when its file is the script being run, and does nothing when it is imported.
    runs_now = job_func.__module__ == '__main__'
    completed = []

    @functools.wraps(job_func)
    def recording_job(*args, **kwargs):
        result = job_func(*args, **kwargs)
        completed.append(True)
        return result

    try:
        result = workflow_step_job(recording_job)
    except BaseException as error:
        # atcore lets these through: sys.exit() in the job, or an interrupt. Only an exit with no code is a success.
        if runs_now and not (isinstance(error, SystemExit) and not error.code):
            _finish_step_as_failed()
        raise

    if runs_now and not completed:
        _finish_step_as_failed()
        sys.exit(1)
    return result
