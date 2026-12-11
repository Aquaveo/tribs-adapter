"""
The period a Run Simulation run covers: the scenario's STARTDATE and RUNTIME checked against its rain and weather data.

A scenario's rain (GAUGESTATIONS) and weather (HYDROMETSTATIONS) data can cover more than the period the model runs,
e.g. a record from 1979 for a model of 2020-2022, so STARTDATE is kept when the data covers it. It is moved only when
there is no data for it, and RUNTIME is shortened only when it runs past the end of the data. Each change comes with a
note, written for the user, saying what was changed and why.
"""
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

DATE_FORMAT = '%m/%d/%Y %H:%M'
STATION_CARDS = ('GAUGESTATIONS', 'HYDROMETSTATIONS')
_TIME_COLUMNS = (b'Y', b'M', b'D', b'H')


@dataclass(frozen=True)
class RunPeriod:
    """The STARTDATE and RUNTIME (hours) a run uses, and a note for each change made to the scenario's values."""
    startdate: datetime
    runtime: float
    notes: tuple[str, ...] = ()


def read_mdf_period(path: Path | str) -> tuple[datetime, datetime]:
    """The times of the first and last rows of a tRIBS .mdf file, read from those two rows only.

    Args:
        path: The .mdf file: a header row naming the columns, Y, M, D and H among them, then one row per time.

    Raises:
        ValueError: When the header has no Y, M, D or H column, or the file has no data rows.
    """
    with open(path, 'rb') as f:
        header = f.readline().split()
        missing = [c.decode() for c in _TIME_COLUMNS if c not in header]
        if missing:
            raise ValueError(f'{path} has no {", ".join(missing)} column in its header.')
        columns = [header.index(c) for c in _TIME_COLUMNS]

        first = f.readline()
        # The last row is in the file's last few KB: rows are a few hundred bytes at most.
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - 8192))
        last = next((row for row in reversed(f.read().splitlines()) if row.strip()), b'')

    if not first.strip() or not last.strip() or last.split() == header:
        raise ValueError(f'{path} has no data rows.')

    def _time(row: bytes) -> datetime:
        values = row.split()
        return datetime(*(int(float(values[i])) for i in columns))

    return _time(first), _time(last)


def station_data_period(session, scenario) -> tuple[datetime, datetime]:
    """The period the scenario's rain and weather data both cover: the start they share and the earlier end.

    Args:
        session: Session of the database the scenario's datasets are in.
        scenario: The scenario, with GAUGESTATIONS and HYDROMETSTATIONS datasets of .mdf files.

    Raises:
        ValueError: When a dataset is missing or has no .mdf file, its .mdf files start or end at different times, or
            the rain and weather data start at different times.
    """
    from tribs_adapter.resources import Dataset

    periods = {}
    for card in STATION_CARDS:
        value = scenario.input_file.get_value(card)
        dataset = session.query(Dataset).get(value.resource_id) if getattr(value, 'resource_id', None) else None
        if dataset is None:
            raise ValueError(f'Scenario "{scenario.name}" has no {card} dataset.')

        client = dataset.file_collection_client
        file_periods = {read_mdf_period(os.path.join(client.path, f)) for f in client.files if f.endswith('.mdf')}
        if not file_periods:
            raise ValueError(f'The {card} dataset of scenario "{scenario.name}" has no .mdf file.')
        if len({start for start, _ in file_periods}) > 1:
            raise ValueError(f'The .mdf files of the {card} dataset start at different times.')
        if len({end for _, end in file_periods}) > 1:
            raise ValueError(f'The .mdf files of the {card} dataset end at different times.')
        periods[card] = file_periods.pop()

    (rain_start, rain_end), (weather_start, weather_end) = (periods[card] for card in STATION_CARDS)
    if rain_start != weather_start:
        raise ValueError(
            f'The rain data starts at {rain_start:{DATE_FORMAT}} but the weather data starts at '
            f'{weather_start:{DATE_FORMAT}}: they must start at the same time.'
        )
    return rain_start, min(rain_end, weather_end)


def resolve_run_period(
    startdate: datetime | None, runtime: float, data_start: datetime, data_end: datetime
) -> RunPeriod:
    """The STARTDATE and RUNTIME a run uses, given the scenario's values and the period its data covers.

    STARTDATE is kept when the data covers it; when it is not set or is before the data, the run starts with the
    data. RUNTIME is kept unless it runs past the end of the data, where it is shortened to end there.

    Args:
        startdate: The scenario's STARTDATE, or None when it is not set.
        runtime: The scenario's RUNTIME, in hours.
        data_start: The first time of the rain and weather data.
        data_end: The last time of the rain and weather data.

    Raises:
        ValueError: When the run would start at or after the end of the data, leaving nothing to run.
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
        start = data_start
        notes.append(
            f'STARTDATE {startdate:{DATE_FORMAT}} is before the rain and weather data, which start at '
            f'{data_start:{DATE_FORMAT}}. The run starts at {data_start:{DATE_FORMAT}}.'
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
