import pytest

from tribs_adapter.workflows import job


class _Lockable:
    def __init__(self):
        self.calls = []

    def acquire_user_lock(self):
        self.calls.append('lock')

    def release_user_lock(self):
        self.calls.append('unlock')


class _Step:
    ROOT_STATUS_KEY = 'root'
    STATUS_FAILED = 'Failed'

    def __init__(self, options=None):
        self.options = options or {}
        self.statuses = {}
        self.workflow = _Lockable()

    def set_status(self, key, status):
        self.statuses[key] = status


class _Session:
    def __init__(self, error=None):
        self.commits = 0
        self.error = error

    def commit(self):
        if self.error:
            raise self.error
        self.commits += 1


@pytest.fixture
def atcore_decorator(monkeypatch):
    """atcore's workflow_step_job as far as this module sees it: it runs the job at once and swallows its error.

    Returns the keyword arguments it calls the job with, so that a test can read what the job did to them.
    """
    kwargs = {'step': _Step(), 'resource': _Lockable(), 'resource_db_session': _Session()}

    def run(job_func):
        try:
            return job_func(**kwargs)
        except Exception:
            return None

    monkeypatch.setattr(job, 'workflow_step_job', run)
    return kwargs


def test_a_job_that_succeeds_returns_its_value_and_does_not_exit(atcore_decorator):
    def main(**kwargs):
        return 'assembled'

    assert job.workflow_step_job_that_stops_the_dag(main) == 'assembled'
    assert atcore_decorator['step'].statuses == {}
    assert atcore_decorator['resource_db_session'].commits == 0


def test_a_job_that_fails_marks_the_step_failed_and_exits_with_code_1(atcore_decorator):
    def main(**kwargs):
        raise ValueError('STARTDATE is before the rain and weather data')

    with pytest.raises(SystemExit) as exit_info:
        job.workflow_step_job_that_stops_the_dag(main)

    assert exit_info.value.code == 1
    assert atcore_decorator['step'].statuses == {'root': 'Failed'}
    assert atcore_decorator['resource_db_session'].commits == 1
    assert atcore_decorator['resource'].calls == []
    assert atcore_decorator['step'].workflow.calls == []


def test_a_job_that_fails_applies_the_lock_options_of_the_step(atcore_decorator):
    atcore_decorator['step'].options = {
        'unlock_resource_on_job_complete': True, 'unlock_workflow_on_job_complete': True,
    }

    def main(**kwargs):
        raise ValueError('no model')

    with pytest.raises(SystemExit):
        job.workflow_step_job_that_stops_the_dag(main)

    assert atcore_decorator['resource'].calls == ['unlock']
    assert atcore_decorator['step'].workflow.calls == ['unlock']

    atcore_decorator['step'].options = {'lock_resource_on_job_complete': True, 'lock_workflow_on_job_complete': True}
    with pytest.raises(SystemExit):
        job.workflow_step_job_that_stops_the_dag(main)

    assert atcore_decorator['resource'].calls == ['unlock', 'lock']
    assert atcore_decorator['step'].workflow.calls == ['unlock', 'lock']


def test_a_job_that_fails_still_exits_with_code_1_when_the_status_cannot_be_saved(atcore_decorator, capsys):
    atcore_decorator['resource_db_session'].error = RuntimeError('connection lost')

    def main(**kwargs):
        raise ValueError('no model')

    with pytest.raises(SystemExit) as exit_info:
        job.workflow_step_job_that_stops_the_dag(main)

    assert exit_info.value.code == 1
    assert 'connection lost' in capsys.readouterr().err


def test_the_job_keeps_its_module_name_so_that_atcore_runs_it_as_a_script(atcore_decorator, monkeypatch):
    seen = {}

    def run(job_func):
        seen['module'] = job_func.__module__
        seen['name'] = job_func.__name__

    monkeypatch.setattr(job, 'workflow_step_job', run)

    def main(**kwargs):
        return None

    job.workflow_step_job_that_stops_the_dag(main)

    assert seen == {'module': main.__module__, 'name': 'main'}
