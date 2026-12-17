"""Tests for the job arguments written to a condor job's log (tribs_adapter/common/job_args.py)."""
from tribs_adapter.common.job_args import loggable_args

DB_URL = 'postgresql://tethys_super:db-secret@db:5432/tribs_primary_db'


def test_loggable_args_hide_the_password_of_a_url():
    assert loggable_args([DB_URL, 'upload']) == ['postgresql://tethys_super:***@db:5432/tribs_primary_db', 'upload']


def test_loggable_args_hide_a_url_password_with_an_at_sign_in_it():
    logged = loggable_args(['postgresql://tethys_super:p@ss@db:5432/tribs_primary_db'])

    assert logged == ['postgresql://tethys_super:***@db:5432/tribs_primary_db']


def test_loggable_args_leave_a_url_without_a_password_alone():
    url = 'http://geoserver:8080/geoserver/rest/'

    assert loggable_args([url, 'admin@example.com']) == [url, 'admin@example.com']


def test_loggable_args_hide_the_argument_at_the_password_position():
    args = [DB_URL, 'SALAS.zip', 'admin', 'gs-secret', 'upload']

    assert loggable_args(args, password_position=3) == [
        'postgresql://tethys_super:***@db:5432/tribs_primary_db', 'SALAS.zip', 'admin', '***', 'upload'
    ]


def test_loggable_args_turn_every_argument_into_text():
    assert loggable_args([26913, None]) == ['26913', 'None']
