"""
The period a Run Simulation run covers: the scenario's STARTDATE and RUNTIME checked against its rain and weather data.

A scenario's rain (GAUGESTATIONS) and weather (HYDROMETSTATIONS) data can cover more than the period the model runs,
e.g. a record from 1979 for a model of 2020-2022, so STARTDATE is kept when the data covers it. A STARTDATE before the
data is refused, one that is not set starts the run with the data, and RUNTIME is shortened only when it runs past the
end of the data. Each change comes with a note, written for the user, saying what was changed and why.
"""
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from tribs_adapter.io.description_files import station_data_column
from tribs_adapter.io.options import OptEvapTrans, OptMetData, OptRainSource

DATE_FORMAT = '%m/%d/%Y %H:%M'
_TIME_COLUMNS = ('Y', 'M', 'D', 'H')


@dataclass(frozen=True)
class RunPeriod:
    """The STARTDATE and RUNTIME (hours) a run uses, and a note for each change made to the scenario's values."""
    startdate: datetime
    runtime: float
    notes: tuple[str, ...] = ()


def read_mdf_period(path: Path | str) -> tuple[datetime, datetime]:
    """The times of the first and last rows of a tRIBS .mdf file, read from those two rows only.

    Args:
        path: The .mdf file: a header row naming the columns, the year, month, day and hour among them, then one row
            per time. Comma separated (tRIBS 6) or whitespace separated (tRIBS 5.x).

    Raises:
        ValueError: When the header has no year, month, day or hour column, or the file has no data rows.
    """
    with open(path, 'rb') as f:
        first_line = f.readline().decode()
        separator = ',' if ',' in first_line else None
        header = [station_data_column(name) for name in first_line.split(separator)]
        missing = [c for c in _TIME_COLUMNS if c not in header]
        if missing:
            raise ValueError(f'{path} has no {", ".join(missing)} column in its header.')
        columns = [header.index(c) for c in _TIME_COLUMNS]

        data_start = f.tell()
        first = f.readline().decode()
        # The last row is in the file's last few KB: rows are a few hundred bytes at most.
        size = f.seek(0, os.SEEK_END)
        f.seek(max(data_start, size - 8192))
        last = next((row for row in reversed(f.read().decode().splitlines()) if row.strip()), '')

    if not first.strip() or not last.strip():
        raise ValueError(f'{path} has no data rows.')

    def _time(row: str) -> datetime:
        values = row.split(separator)
        return datetime(*(int(float(values[i])) for i in columns))

    return _time(first), _time(last)


def station_cards(input_file) -> list[str]:
    """The cards of the station data tRIBS reads with the options of the tRIBS 6 input file. The weather is read only
    for evapotranspiration."""
    cards = []
    if input_file.run_options.RAINSOURCE == OptRainSource.rainGauges:
        cards.append('GAUGESTATIONS')
    has_weather = input_file.run_options.OPTEVAPOTRANS != OptEvapTrans.inactive
    if has_weather and input_file.run_options.METDATAOPTION == OptMetData.stations:
        cards.append('HYDROMETSTATIONS')
    return cards


def station_data_period(session, scenario, cards) -> tuple[datetime, datetime]:
    """The period all of the scenario's rain and weather .mdf files cover: the latest start and the earliest end.

    Args:
        session: Session of the database the scenario's datasets are in.
        scenario: The scenario, with a dataset of .mdf files for each of the cards.
        cards: The station cards the run reads (see ``station_cards``), at least one.

    Raises:
        ValueError: When a dataset is missing or has no .mdf file, or the files have no time in common.
    """
    from tribs_adapter.resources import Dataset

    starts, ends = [], []
    for card in cards:
        value = scenario.input_file.get_value(card)
        dataset = session.query(Dataset).get(value.resource_id) if getattr(value, 'resource_id', None) else None
        if dataset is None:
            raise ValueError(f'Scenario "{scenario.name}" has no {card} dataset.')

        client = dataset.file_collection_client
        file_periods = {read_mdf_period(os.path.join(client.path, f)) for f in client.files if f.endswith('.mdf')}
        if not file_periods:
            raise ValueError(f'The {card} dataset of scenario "{scenario.name}" has no .mdf file.')
        starts.extend(s for s, _ in file_periods)
        ends.extend(e for _, e in file_periods)

    start, end = max(starts), min(ends)
    if start >= end:
        raise ValueError(
            f'The rain and weather data have no time in common: the latest start, {start:{DATE_FORMAT}}, '
            f'is not before the earliest end, {end:{DATE_FORMAT}}.'
        )
    return start, end


def resolve_run_period(
    startdate: datetime | None, runtime: float, data_start: datetime, data_end: datetime
) -> RunPeriod:
    """The STARTDATE and RUNTIME a run uses, given the scenario's values and the period its data covers.

    STARTDATE is kept when the data covers it; when it is not set, the run starts with the data. RUNTIME is kept
    unless it runs past the end of the data, where it is shortened to end there.

    Args:
        startdate: The scenario's STARTDATE, or None when it is not set.
        runtime: The scenario's RUNTIME, in hours.
        data_start: The first time of the rain and weather data.
        data_end: The last time of the rain and weather data.

    Raises:
        ValueError: When STARTDATE is before the data, or the run would start at or after the end of the data,
            leaving nothing to run.
    """
    notes = []
    start = startdate
    if start is None:
        start = data_start
        notes.append(
            f'STARTDATE is not set. The run starts at the start of the rain and weather data, '
            f'{data_start:{DATE_FORMAT}}.'
        )
    elif start < data_start:
        raise ValueError(
            f'STARTDATE {startdate:{DATE_FORMAT}} is before the rain and weather data, which start at '
            f'{data_start:{DATE_FORMAT}}. Set STARTDATE to {data_start:{DATE_FORMAT}} or later.'
        )

    if start >= data_end:
        raise ValueError(
            f'STARTDATE {start:{DATE_FORMAT}} is not before the end of the rain and weather data, '
            f'{data_end:{DATE_FORMAT}}: there is nothing to run.'
        )

    available = (data_end - start).total_seconds() / 3600
    if runtime > available:
        notes.append(
            f'RUNTIME {runtime:g} hours runs past the end of the rain and weather data at {data_end:{DATE_FORMAT}}. '
            f'The run is shortened to {available:g} hours.'
        )
        runtime = available

    return RunPeriod(startdate=start, runtime=runtime, notes=tuple(notes))
