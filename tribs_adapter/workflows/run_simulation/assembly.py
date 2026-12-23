"""
Run assembly: the model folder of a Run Simulation run, written from a tRIBS 6 scenario.
"""
import os
from pathlib import Path

import numpy as np

from tribs_adapter.common.czml_converters import reproject
from tribs_adapter.io.description_files import (
    GDF, SDF, InputFileError, is_tribs_6_file, missing_data_files, read_stations
)
from tribs_adapter.io.file_paths import FileDatabasePath, FileDatabasePathCollection
from tribs_adapter.io.options import (
    OptBedrock, OptEvapTrans, OptLanduse, OptMeshInput, OptMetData, OptParallelMode, OptRainSource, OptSoilType
)
from tribs_adapter.workflows.run_simulation.run_period import (
    DATE_FORMAT, resolve_run_period, station_cards, station_data_period
)
from tribs_adapter.workflows.utilities import get_gmt_offset, safe_str

RUN_INPUT_FILE = 'tRIBS.in'  # the run job starts tRIBS with this input file
OUTPUT_DIR = os.path.join('Output', 'voronoi')
# (option card, its value) -> the cards tRIBS reads with it
REQUIRED_CARDS = {
    ('OPTMESHINPUT', OptMeshInput.tMesh): ['INPUTDATAFILE'],
    ('OPTMESHINPUT', OptMeshInput.points): ['POINTFILENAME'],
    ('RAINSOURCE', OptRainSource.grids): ['RAINFILE', 'RAINEXTENSION'],
    ('RAINSOURCE', OptRainSource.rainGauges): ['GAUGESTATIONS'],
    ('METDATAOPTION', OptMetData.stations): ['HYDROMETSTATIONS'],
    ('METDATAOPTION', OptMetData.hydroMetGrid): ['HYDROMETGRID'],
    ('OPTBEDROCK', OptBedrock.gridded): ['BEDROCKFILE'],
    ('OPTLANDUSE', OptLanduse.dynamic): ['LUGRID'],
    ('OPTLANDUSE', OptLanduse.staticGrids): ['LUGRID'],
    ('OPTSOILTYPE', OptSoilType.gridded): ['SCGRID'],
}


def assemble_model(session, scenario, directory):
    """Write the scenario's model to the directory, ready for tRIBSpar.

    The scenario gets the values the run needs and does not have (see ``update_run_period``, ``update_location`` and
    ``update_run_cards``). They are saved only when the whole model was written.

    Args:
        session: Session of the database the scenario is in.
        scenario: The scenario to run.
        directory: An existing, empty directory.

    Raises:
        ValueError: When the scenario cannot be run. The message says what is wrong with it.
    """
    if scenario.tribs_version != 6:
        raise ValueError(
            f'Scenario "{scenario.name}" was made for tRIBS {scenario.tribs_version} and cannot be run with tRIBS 6. '
            'Make a new scenario, or upload the model in the tRIBS 6 format.'
        )
    directory = Path(directory)
    original_input_file = scenario.input_file
    try:
        check_required_cards(scenario)
        update_run_period(session, scenario)
        update_location(session, scenario)
        update_run_cards(scenario)
        write_model(scenario, directory)
        check_description_files(scenario.input_file, directory)
    except Exception:
        scenario.input_file = original_input_file
        raise
    session.commit()


def _is_set(value):
    """True for a card that has a value: a path, for a file card."""
    return bool(getattr(value, 'path', value))


def read_cards(input_file):
    """The cards tRIBS reads with the options of the input file, each with the option that asks for it."""
    return [
        (card, f'{option} = {int(value)}') for (option, value), cards in REQUIRED_CARDS.items()
        if getattr(input_file.run_options, option) == value for card in cards
    ]


def check_required_cards(scenario):
    """Raise a ValueError that names every card the scenario's options need and that has no value."""
    input_file = scenario.input_file
    missing = [
        f'{card} (needed for {option})' for card, option in read_cards(input_file)
        if not _is_set(input_file.get_value(card))
    ]
    if missing:
        raise ValueError(f'Scenario "{scenario.name}" cannot be run. It has no value for: {", ".join(missing)}.')


def update_run_period(session, scenario):
    """Check STARTDATE and RUNTIME against the scenario's rain and weather station data, and change them only where the
    data does not cover them (see ``resolve_run_period``)."""
    input_file = scenario.input_file
    startdate, runtime = input_file.get_value('STARTDATE'), input_file.get_value('RUNTIME')
    cards = station_cards(input_file)
    if not cards:
        if startdate is None:
            raise ValueError(f'Scenario "{scenario.name}" has no STARTDATE, and no station data to take it from.')
        return

    data_start, data_end = station_data_period(session, scenario, cards)
    print(f'Station data: {data_start:{DATE_FORMAT}} to {data_end:{DATE_FORMAT}}')
    period = resolve_run_period(startdate, runtime, data_start, data_end)
    for note in period.notes:
        print(f'WARNING: {note}')
    if (period.startdate, period.runtime) != (startdate, runtime):
        input_file.set_value('STARTDATE', period.startdate)
        input_file.set_value('RUNTIME', period.runtime)
        scenario.input_file = input_file


def update_location(session, scenario):
    """Fill the cards tRIBS takes the position of the sun from (UTCOFFSET, CENTROIDLAT, CENTROIDLONG) where they are
    not set: the center of the mesh, and its UTC offset at STARTDATE."""
    input_file = scenario.input_file
    unset = [c for c in ('UTCOFFSET', 'CENTROIDLAT', 'CENTROIDLONG') if input_file.get_value(c) is None]
    if not unset or input_file.run_options.OPTEVAPOTRANS == OptEvapTrans.inactive:
        return

    longitude, latitude = mesh_center(session, scenario)
    values = {'CENTROIDLAT': round(latitude, 4), 'CENTROIDLONG': round(longitude, 4)}
    if 'UTCOFFSET' in unset:
        values['UTCOFFSET'] = get_gmt_offset(latitude, longitude, when=input_file.get_value('STARTDATE'))
    for card in unset:
        input_file.set_value(card, values[card])
        print(f'{card} is not set. Using {values[card]}, from the location of the mesh.')
    scenario.input_file = input_file


def mesh_center(session, scenario):
    """The (longitude, latitude) of the center of the extent of the mesh the scenario runs on."""
    from tribs_adapter.resources import Dataset

    is_points = scenario.input_file.run_options.OPTMESHINPUT == OptMeshInput.points
    card = 'POINTFILENAME' if is_points else 'INPUTDATAFILE'
    # The nodes start after the number of points, or after the time and the number of nodes
    extension, header_lines = ('.points', 1) if is_points else ('.nodes', 2)
    value = scenario.input_file.get_value(card)
    dataset = session.query(Dataset).get(value.resource_id) if getattr(value, 'resource_id', None) else None
    client = dataset.file_collection_client if dataset else None
    files = [f for f in client.files if f.endswith(extension)] if client else []
    if not files:
        raise ValueError(f'The {card} dataset of scenario "{scenario.name}" has no {extension} file.')
    srid = scenario.srid or dataset.srid
    if not srid:
        raise ValueError(
            f'Scenario "{scenario.name}" has no SRID, so UTCOFFSET, CENTROIDLAT and CENTROIDLONG cannot be found from '
            'its mesh. Set them in Model Control.'
        )
    xy = np.loadtxt(os.path.join(client.path, files[0]), skiprows=header_lines, usecols=(0, 1), ndmin=2)
    x, y = (xy.min(axis=0) + xy.max(axis=0)) / 2
    longitude, latitude, _ = reproject(np.array([[x, y, 0.0]]), int(srid))[0]
    return float(longitude), float(latitude)


def update_run_cards(scenario):
    """Set the scenario to run in parallel and to write its output where the realization is made from."""
    input_file = scenario.input_file
    input_file.set_value('PARALLELMODE', OptParallelMode.parallel)
    input_file.set_value('OUTFILENAME', FileDatabasePathCollection(path=f'{OUTPUT_DIR}/{safe_str(scenario.name)}'))
    scenario.input_file = input_file


def write_model(scenario, directory):
    """Write the scenario's input file, as tRIBS.in, and its datasets to the directory."""
    scenario.export(directory)
    (directory / OUTPUT_DIR).mkdir(parents=True, exist_ok=True)

    # The run's own input file. tRIBS partitions the mesh over the processes it is started with when GRAPHFILE is
    # blank; a file would have to be for exactly that number. The scenario keeps the one it has.
    exported = directory / (scenario.input_file.file_name or RUN_INPUT_FILE)
    exported.unlink()
    run_input_file = scenario.input_file.set_value('GRAPHFILE', FileDatabasePath())
    run_input_file.to_input_file(directory / RUN_INPUT_FILE)


def check_description_files(input_file, directory):
    """Raise an InputFileError when a station or grid description file the run reads is not a tRIBS 6 file, or names
    data files that are not there or not tRIBS 6 files."""
    for card, _ in read_cards(input_file):
        path = directory / getattr(input_file.get_value(card), 'path', '')
        if path.suffix not in (SDF, GDF):
            continue
        if not path.is_file():
            raise InputFileError(f'The {card} file "{path.name}" is not in the files of the scenario.')
        missing = missing_data_files(path, directory)
        if missing:
            raise InputFileError(f'The {card} file "{path.name}" names files that are missing: {", ".join(missing)}.')
        if path.suffix == SDF:
            old = [s.data_file for s in read_stations(path) if not is_tribs_6_file(directory / s.data_file)]
            if old:
                raise InputFileError(
                    f'The {card} data is in the tRIBS 5 format and must be converted: {", ".join(old)}.'
                )
