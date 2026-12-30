from contextlib import contextmanager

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

    def __init__(self):
        self.options = {}
        self.statuses = {}
        self.workflow = _Lockable()

    def set_status(self, key, status):
        self.statuses[key] = status


class _Session:
    """Keeps what the step's statuses were at each commit."""
    def __init__(self, step):
        self.step = step
        self.committed = []

    def commit(self):
        self.committed.append(dict(self.step.statuses))


class _Database:
    """Stands in for the step, resource and session that the job script's arguments lead to."""
    def __init__(self):
        self.step = _Step()
        self.resource = _Lockable()
        self.session = _Session(self.step)
        self.error = None

    @contextmanager
    def step_of_this_job(self):
        if self.error:
            raise self.error
        yield self.session, self.step, self.resource


@pytest.fixture
def database(monkeypatch):
    database = _Database()
    monkeypatch.setattr(job, '_step_of_this_job', database.step_of_this_job)
    return database


@pytest.fixture
def atcore(monkeypatch):
    """atcore's workflow_step_job as far as this module sees it.

    Like atcore's, it runs the job at once if the job's file is the script being run, swallows an exception, and
    does nothing for a job that is imported. Returns a dict with the exception it swallowed, and with a
    'fails_before_the_job' key that a test can set to the error atcore's own preparation should fail with.
    """
    seen = {'swallowed': None, 'fails_before_the_job': None}

    def run(job_func):
        if job_func.__module__ != '__main__':
            return None
        try:
            if seen['fails_before_the_job']:
                raise seen['fails_before_the_job']
            return job_func(step='the job step')
        except Exception as error:
            seen['swallowed'] = error
            return None

    monkeypatch.setattr(job, 'workflow_step_job', run)
    return seen


def _script_job(result=None, error=None):
    """A job function as atcore sees one in a job script that is being run."""
    def main(**kwargs):
        if error:
            raise error
        return result

    main.__module__ = '__main__'
    return main


def test_a_job_that_succeeds_returns_its_value_and_does_not_exit(atcore, database):
    assert job.workflow_step_job_that_stops_the_dag(_script_job(result='assembled')) == 'assembled'
    assert database.session.committed == []
    assert database.step.statuses == {}


def test_a_job_that_fails_marks_the_step_failed_and_exits_with_code_1(atcore, database):
    error = ValueError('STARTDATE is before the rain and weather data')

    with pytest.raises(SystemExit) as exit_info:
        job.workflow_step_job_that_stops_the_dag(_script_job(error=error))

    assert exit_info.value.code == 1
    assert database.session.committed[0] == {'root': 'Failed'}
    assert database.resource.calls == []
    assert database.step.workflow.calls == []


def test_the_error_of_a_job_that_fails_reaches_atcore_which_records_and_prints_it(atcore, database):
    error = ValueError('no model')

    with pytest.raises(SystemExit):
        job.workflow_step_job_that_stops_the_dag(_script_job(error=error))

    assert atcore['swallowed'] is error


def test_a_failure_before_the_job_is_called_also_marks_the_step_failed_and_exits_with_code_1(atcore, database):
    atcore['fails_before_the_job'] = OSError('no workflow_params.json')

    with pytest.raises(SystemExit) as exit_info:
        job.workflow_step_job_that_stops_the_dag(_script_job(result='assembled'))

    assert exit_info.value.code == 1
    assert database.session.committed[0] == {'root': 'Failed'}


@pytest.mark.parametrize(
    'options, expected', [
        ({'unlock_resource_on_job_complete': True, 'unlock_workflow_on_job_complete': True}, (['unlock'], ['unlock'])),
        ({'lock_resource_on_job_complete': True, 'lock_workflow_on_job_complete': True}, (['lock'], ['lock'])),
        ({'lock_resource_on_job_complete': True}, (['lock'], [])),
        ({'unlock_workflow_on_job_complete': True}, ([], ['unlock'])),
    ]
)
def test_a_job_that_fails_applies_the_lock_options_of_the_step(atcore, database, options, expected):
    database.step.options = options

    with pytest.raises(SystemExit):
        job.workflow_step_job_that_stops_the_dag(_script_job(error=ValueError('no model')))

    assert (database.resource.calls, database.step.workflow.calls) == expected
    assert len(database.session.committed) == 2


def test_lock_options_that_contradict_each_other_lock_nothing_and_the_status_is_still_saved(atcore, database, caplog):
    database.step.options = {'lock_resource_on_job_complete': True, 'unlock_resource_on_job_complete': True}

    with pytest.raises(SystemExit) as exit_info:
        job.workflow_step_job_that_stops_the_dag(_script_job(error=ValueError('no model')))

    assert exit_info.value.code == 1
    assert database.session.committed == [{'root': 'Failed'}]
    assert database.resource.calls == []
    assert 'both set' in caplog.text


def test_a_job_that_fails_still_exits_with_code_1_when_the_status_cannot_be_saved(atcore, database, caplog):
    database.error = RuntimeError('connection lost')

    with pytest.raises(SystemExit) as exit_info:
        job.workflow_step_job_that_stops_the_dag(_script_job(error=ValueError('no model')))

    assert exit_info.value.code == 1
    assert 'connection lost' in caplog.text


@pytest.mark.parametrize('code, statuses', [(3, [{'root': 'Failed'}]), (0, []), (None, [])])
def test_a_job_that_exits_by_itself_keeps_its_exit_code_and_fails_the_step_unless_the_code_is_0(
    monkeypatch, database, code, statuses
):
    def run(job_func):
        job_func()

    def main():
        raise SystemExit(code)

    main.__module__ = '__main__'
    monkeypatch.setattr(job, 'workflow_step_job', run)

    with pytest.raises(SystemExit) as exit_info:
        job.workflow_step_job_that_stops_the_dag(main)

    assert exit_info.value.code == code
    assert database.session.committed[:1] == statuses


def test_a_job_file_that_is_imported_runs_nothing_and_does_not_exit(atcore, database):
    def main(**kwargs):
        raise AssertionError('atcore does not run an imported job')

    assert job.workflow_step_job_that_stops_the_dag(main) is None
    assert database.session.committed == []


def test_the_job_keeps_its_module_name_so_that_atcore_runs_it_as_a_script(monkeypatch):
    seen = {}

    def run(job_func):
        seen['module'] = job_func.__module__
        seen['name'] = job_func.__name__

    monkeypatch.setattr(job, 'workflow_step_job', run)

    def main(**kwargs):
        return None

    job.workflow_step_job_that_stops_the_dag(main)

    assert seen == {'module': main.__module__, 'name': 'main'}
