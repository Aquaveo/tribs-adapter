"""Station (.sdf), grid (.gdf) and station data (.mdf) files, which name or hold a model's weather, rain and grid data.

tRIBS 6 writes them comma separated with one header line. The tRIBS 5.x ones are whitespace separated and start with
counts. The readers here take both, because data stored before the tRIBS 6 upgrade is still drawn. ``read_rows`` and
``repoint_data_files`` are for tRIBS 6 files only.
"""
import glob
import re
from pathlib import Path
from typing import NamedTuple

import pandas as pd

# What a .gdf file has in place of a path for a variable without grids
NO_DATA = 'NO_DATA'
SDF, GDF = '.sdf', '.gdf'
# The fewest columns of a row of each file. SDF: ID,DataFile,Northing,Easting,Elevation; GDF: Variable,BasePath,
# FileExtension
_MIN_COLUMNS = {SDF: 2, GDF: 3}
# tRIBS 6 station data columns and the names tRIBS 5.x gives them, which the layers are named after
_TIME_COLUMNS = {'Year': 'Y', 'Month': 'M', 'Day': 'D', 'Hour': 'H'}
_VARIABLES = {'Rain': 'R'}


class InputFileError(ValueError):
    """A tRIBS input file, or a file it names, cannot be used. The message is written for the person who gave it."""


class Station(NamedTuple):
    """A rain gauge or weather station of a .sdf file. The coordinates are in the projection of the model."""
    id: str
    data_file: str
    northing: float
    easting: float


class GridVariable(NamedTuple):
    """A variable of a .gdf file: its grids are the files that start with ``base_path`` and end with ``extension``."""
    variable: str
    base_path: str
    extension: str


def is_tribs_6_file(path: Path | str) -> bool:
    """True when the first line of the file is comma separated, as in tRIBS 6."""
    with open(path, 'r') as f:
        return ',' in f.readline()


def read_rows(path: Path | str) -> list[list[str]]:
    """The rows of a tRIBS 6 .sdf or .gdf file, without its header.

    Raises:
        InputFileError: If a row does not have the columns of the tRIBS 6 file, as in a tRIBS 5 file.
    """
    path = Path(path)
    min_columns = _MIN_COLUMNS[path.suffix]
    rows = []
    for line_number, line in enumerate(path.read_text().splitlines()[1:], start=2):
        line = line.strip()
        if not line:
            continue
        columns = [column.strip() for column in line.split(',')]
        if len(columns) < min_columns:
            raise InputFileError(
                f'line {line_number} of "{path.name}" does not have the {min_columns} or more comma separated '
                f'values of a tRIBS 6 {path.suffix} file ("{line}"). A tRIBS 5 {path.suffix} file must '
                'be converted.'
            )
        rows.append(columns)
    return rows


def read_stations(path: Path | str) -> list[Station]:
    """The stations of a .sdf file, tRIBS 6 or 5.x.

    Raises:
        InputFileError: If the file does not have the stations and columns it should.
    """
    path = Path(path)
    if is_tribs_6_file(path):
        rows = read_rows(path)
        northing, easting = 2, 3
    else:
        lines = [line.split() for line in path.read_text().splitlines() if line.strip()]
        try:
            count, num_columns = (int(value) for value in lines[0])
        except (IndexError, ValueError):
            raise InputFileError(f'"{path.name}" is not a station file.') from None
        rows = lines[1:count + 1]
        if len(rows) != count or any(len(row) != num_columns for row in rows):
            raise InputFileError(f'"{path.name}" does not have {count} stations of {num_columns} values.')
        # Weather stations have geographic and projected coordinates (10 columns), rain gauges only projected ones
        northing, easting = (3, 5) if num_columns == 10 else (2, 3)
    try:
        return [Station(row[0], row[1], float(row[northing]), float(row[easting])) for row in rows]
    except (IndexError, ValueError):
        raise InputFileError(f'a station of "{path.name}" has no Northing and Easting.') from None


def read_grid_variables(path: Path | str) -> list[GridVariable]:
    """The variables of a .gdf file, tRIBS 6 or 5.x, that have grids."""
    path = Path(path)
    if is_tribs_6_file(path):
        rows = read_rows(path)
    else:
        lines = path.read_text().splitlines()
        # The number of variables, then the latitude, longitude and UTC offset, then the variables
        rows = [line.split() for line in lines[2:int(lines[0]) + 2]]
    return [GridVariable(*row[:3]) for row in rows if row[1] not in ('', NO_DATA)]


def read_station_data(path: Path | str) -> pd.DataFrame:
    """The data of a .mdf file, tRIBS 6 or 5.x, in columns Y, M, D, H and then the variables by their tRIBS 5.x names
    (PA, RH, ...; R for rain)."""
    if not is_tribs_6_file(path):
        return pd.read_csv(path, header=0, sep=r'\s+')
    return pd.read_csv(path, header=0, skipinitialspace=True).rename(columns=station_data_column)


def station_data_column(name: str) -> str:
    """The tRIBS 5.x name of a tRIBS 6 .mdf column, e.g. Y for Year, PA for PA_mb and R for Rain_mm/hr."""
    name = name.strip()
    variable = name.split('_')[0]
    return _TIME_COLUMNS.get(name) or _VARIABLES.get(variable, variable)


def find_data_files(directory: Path | str, data_path: str, extension: str | None = None) -> list[Path]:
    """The files in the directory that a row of a .sdf or .gdf file names.

    The path in the row is from the folder of the model, and the directory may be a folder in it (a dataset holds the
    files from its own folder down), so leading folders are dropped from the path until there are files.

    Args:
        directory: Where to look.
        data_path: The file of a station, or the base path of a grid variable.
        extension: The extension of a grid variable. None for a station.
    """
    parts = [part for part in Path(data_path).parts if part not in ('..', '/')]
    for start in range(len(parts)):
        path = Path(directory).joinpath(*parts[start:])
        if path.is_file():
            return [path]
        if extension is None:
            continue
        extension = extension.lstrip('.')
        # A grid that does not change, then the grids of a variable over time (VH0101202000.asc, ...)
        exact = Path(f'{path}.{extension}')
        found = [exact] if exact.is_file() else sorted(glob.glob(f'{glob.escape(str(path))}*.{glob.escape(extension)}'))
        if found:
            return [Path(file) for file in found]
    return []


def repoint_data_files(path: Path | str, model_root: Path | str):
    """Make the paths in a tRIBS 6 .sdf or .gdf file lead from the folder of the model to its data files.

    A path that already does is kept, and so is one whose files are not found.
    """
    path, model_root = Path(path), Path(model_root)
    header = path.read_text().splitlines()[0]
    lines = [header]
    for columns in read_rows(path):
        extension = columns[2] if path.suffix == GDF else None
        data_path = columns[1]
        if data_path not in ('', NO_DATA) and not _leads_to_files(model_root, data_path, extension):
            found = find_data_files(path.parent, data_path, extension)
            if found:
                columns[1] = str(found[0].parent.relative_to(model_root) / Path(data_path).name)
        lines.append(','.join(columns))
    path.write_text('\n'.join(lines) + '\n')


def _leads_to_files(model_root, data_path, extension):
    """True when the path, as it is, leads from the model's folder to files."""
    path = model_root / data_path
    if extension is None:
        return path.is_file()
    return bool(glob.glob(f'{glob.escape(str(path))}*.{glob.escape(extension.lstrip("."))}'))


def missing_data_files(path: Path | str, model_root: Path | str) -> list[str]:
    """The paths in a tRIBS 6 .sdf or .gdf file that do not lead to files from the folder of the model."""
    path = Path(path)
    return [
        row[1] for row in read_rows(path) if row[1] not in ('', NO_DATA)
        and not _leads_to_files(Path(model_root), row[1], row[2] if path.suffix == GDF else None)
    ]


def has_timestamp(name: str) -> bool:
    """True when a grid's file name, without extension, ends in the time it is for (MMDDYYYYHH)."""
    return re.search(r'\d{10}$', Path(name).stem) is not None
