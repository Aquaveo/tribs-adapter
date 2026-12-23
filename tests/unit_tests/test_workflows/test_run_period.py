from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from tribs_adapter.io.input_file import tRIBSInput
from tribs_adapter.workflows.run_simulation.run_period import (
    RunPeriod, read_mdf_period, resolve_run_period, station_cards, station_data_period
)

STATION_CARDS = ['GAUGESTATIONS', 'HYDROMETSTATIONS']
DATA_START = datetime(1979, 1, 1, 13)
DATA_END = datetime(2022, 11, 19, 12)


def _write_mdf(path, start, hours, columns='Y\tM\tD\tH\tR'):
    """Write an hourly .mdf file of ``hours`` rows from ``start``; return its path."""
    rows = [columns]
    for i in range(hours):
        t = start + timedelta(hours=i)
        rows.append(f'{t.year}\t{t.month}\t{t.day}\t{t.hour}\t0.0000')
    path.write_text('\n'.join(rows) + '\n')
    return path


# resolve_run_period -------------------------------------------------------------------------------------------------

def test_resolve_keeps_a_startdate_the_data_covers():
    period = resolve_run_period(datetime(2020, 1, 1), 25248.0, DATA_START, DATA_END)

    assert period == RunPeriod(startdate=datetime(2020, 1, 1), runtime=25248.0, notes=())


def test_resolve_refuses_a_startdate_before_the_data():
    with pytest.raises(ValueError, match='STARTDATE 06/01/1970 00:00 is before the rain and weather data'):
        resolve_run_period(datetime(1970, 6, 1), 100.0, DATA_START, DATA_END)


def test_resolve_starts_with_the_data_when_startdate_is_not_set():
    period = resolve_run_period(None, 100.0, DATA_START, DATA_END)

    assert period.startdate == DATA_START
    assert period.notes == (
        'STARTDATE is not set. The run starts at the start of the rain and weather data, 01/01/1979 13:00.',
    )


def test_resolve_shortens_a_runtime_past_the_end_of_the_data_counting_from_startdate():
    period = resolve_run_period(datetime(2022, 11, 1), 1000.0, DATA_START, DATA_END)

    assert period.startdate == datetime(2022, 11, 1)
    assert period.runtime == 444.0  # 11/01 00:00 to 11/19 12:00
    assert period.notes == (
        'RUNTIME 1000 hours runs past the end of the rain and weather data at 11/19/2022 12:00. '
        'The run is shortened to 444 hours.',
    )


def test_resolve_keeps_a_runtime_that_ends_exactly_at_the_end_of_the_data():
    period = resolve_run_period(datetime(2022, 11, 1), 444.0, DATA_START, DATA_END)

    assert period.runtime == 444.0
    assert period.notes == ()


@pytest.mark.parametrize('startdate', [DATA_END, DATA_END + timedelta(days=1)])
def test_resolve_refuses_a_startdate_at_or_after_the_end_of_the_data(startdate):
    with pytest.raises(ValueError, match='nothing to run'):
        resolve_run_period(startdate, 10.0, DATA_START, DATA_END)


# read_mdf_period ----------------------------------------------------------------------------------------------------

def test_read_mdf_period_reads_the_first_and_last_rows(tmp_path):
    path = _write_mdf(tmp_path / 'rain.mdf', DATA_START, 20000)

    assert read_mdf_period(path) == (DATA_START, DATA_START + timedelta(hours=19999))


def test_read_mdf_period_finds_the_time_columns_by_name_and_ignores_trailing_blank_lines(tmp_path):
    path = tmp_path / 'weather.mdf'
    path.write_text('PA\tY\tM\tD\tH\n860.1\t2020\t1\t1\t0\n860.2\t2020\t1\t1\t1\n\n\n')

    assert read_mdf_period(path) == (datetime(2020, 1, 1, 0), datetime(2020, 1, 1, 1))


def test_read_mdf_period_refuses_a_file_without_time_columns(tmp_path):
    path = tmp_path / 'bad.mdf'
    path.write_text('Y\tM\tR\n2020\t1\t0.0\n')

    with pytest.raises(ValueError, match='no D, H column'):
        read_mdf_period(path)


def test_read_mdf_period_refuses_a_file_with_only_a_header(tmp_path):
    path = tmp_path / 'empty.mdf'
    path.write_text('Y\tM\tD\tH\tR\n')

    with pytest.raises(ValueError, match='no data rows'):
        read_mdf_period(path)


# station_data_period ------------------------------------------------------------------------------------------------

def _scenario_with_station_data(tmp_path, rain_files, weather_files):
    """A stub session and scenario whose GAUGESTATIONS and HYDROMETSTATIONS datasets hold the given .mdf files."""
    datasets = {}
    for card, files in (('GAUGESTATIONS', rain_files), ('HYDROMETSTATIONS', weather_files)):
        folder = tmp_path / card
        folder.mkdir()
        for name, (start, hours) in files.items():
            _write_mdf(folder / name, start, hours)
        datasets[card] = SimpleNamespace(
            file_collection_client=SimpleNamespace(path=str(folder), files=sorted(files) + ['stations.sdf'])
        )

    values = {card: SimpleNamespace(resource_id=card) for card in datasets}
    scenario = SimpleNamespace(name='CF1', input_file=SimpleNamespace(get_value=values.get))
    session = SimpleNamespace(query=lambda model: SimpleNamespace(get=datasets.get))
    return session, scenario


def test_station_data_period_is_the_shared_start_and_the_earlier_end(tmp_path):
    session, scenario = _scenario_with_station_data(
        tmp_path, {'rain.mdf': (DATA_START, 100)}, {'a.mdf': (DATA_START, 50), 'b.mdf': (DATA_START, 50)}
    )

    assert station_data_period(session, scenario, STATION_CARDS) == (DATA_START, DATA_START + timedelta(hours=49))


def test_station_data_period_is_the_latest_start_and_the_earliest_end_of_all_files(tmp_path):
    session, scenario = _scenario_with_station_data(
        tmp_path,
        {'a.mdf': (DATA_START, 100), 'b.mdf': (DATA_START + timedelta(hours=2), 100)},
        {'weather.mdf': (DATA_START + timedelta(hours=1), 50)},
    )

    period = station_data_period(session, scenario, STATION_CARDS)

    assert period == (DATA_START + timedelta(hours=2), DATA_START + timedelta(hours=50))


def test_station_data_period_refuses_data_with_no_time_in_common(tmp_path):
    session, scenario = _scenario_with_station_data(
        tmp_path, {'rain.mdf': (DATA_START, 10)}, {'weather.mdf': (DATA_START + timedelta(hours=20), 10)}
    )

    with pytest.raises(ValueError, match='no time in common'):
        station_data_period(session, scenario, STATION_CARDS)


def test_station_data_period_refuses_a_dataset_without_mdf_files(tmp_path):
    session, scenario = _scenario_with_station_data(tmp_path, {'rain.mdf': (DATA_START, 10)}, {})

    with pytest.raises(ValueError, match='HYDROMETSTATIONS dataset of scenario "CF1" has no .mdf file'):
        station_data_period(session, scenario, STATION_CARDS)


def test_station_data_period_reads_only_the_cards_given(tmp_path):
    session, scenario = _scenario_with_station_data(tmp_path, {}, {'weather.mdf': (DATA_START, 10)})

    period = station_data_period(session, scenario, ['HYDROMETSTATIONS'])

    assert period == (DATA_START, DATA_START + timedelta(hours=9))


@pytest.mark.parametrize('rainsource,metdataoption,expected', [
    (2, 1, ['GAUGESTATIONS', 'HYDROMETSTATIONS']), (1, 1, ['HYDROMETSTATIONS']), (2, 2, ['GAUGESTATIONS']), (1, 0, []),
])
def test_station_cards_are_those_the_options_read(rainsource, metdataoption, expected):
    input_file = tRIBSInput().set_value('RAINSOURCE', rainsource).set_value('METDATAOPTION', metdataoption)

    assert station_cards(input_file) == expected


def test_read_mdf_period_reads_a_tribs_6_file(tmp_path):
    path = tmp_path / 'rain.mdf'
    path.write_text('Year,Month,Day,Hour,Rain_mm/hr\n2020,1,1,0,0.0\n2020,1,1,1,0.0\n2020,2,3,4,0.0\n')

    assert read_mdf_period(path) == (datetime(2020, 1, 1, 0), datetime(2020, 2, 3, 4))


def test_station_cards_leave_out_the_weather_without_evapotranspiration():
    input_file = tRIBSInput().set_value('METDATAOPTION', 1).set_value('OPTEVAPOTRANS', 0)

    assert station_cards(input_file) == ['GAUGESTATIONS']
