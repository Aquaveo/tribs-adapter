"""Station (.sdf), grid (.gdf) and station data (.mdf) files, which name or hold a model's weather, rain and grid data.

tRIBS 6 writes them comma separated with one header line. The tRIBS 5.x ones are whitespace separated and start with
counts. The readers here take both, because data stored before the tRIBS 6 upgrade is still drawn. ``read_rows`` and
``repoint_data_files`` are for tRIBS 6 files only.
"""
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
# The time in the name of a grid: MMDDYYYYHH, or MMDDYYYYHHmm
_TIME = r'\d{10}(\d{2})?'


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


def grid_files(folder: Path | str, base_name: str, extension: str, with_time: bool | None = None) -> list[Path]:
    """The grids tRIBS opens for a base name: <base name>.<extension> for one that does not change, and
    <base name><MMDDYYYYHH or MMDDYYYYHHmm>.<extension> for a series.

    Args:
        folder: The folder the grids are in.
        base_name: The base name. Empty when the grids are named by their time only.
        extension: The extension, with or without its dot.
        with_time: True for only the series, False for only the grid that does not change, None for either.
    """
    time = {True: _TIME, False: '', None: f'({_TIME})?'}[with_time]
    name = re.compile(f'{re.escape(base_name)}{time}{re.escape("." + extension.lstrip("."))}')
    folder = Path(folder)
    return sorted(f for f in folder.iterdir() if name.fullmatch(f.name) and f.is_file()) if folder.is_dir() else []


def find_data_files(directory: Path | str, data_path: str, extension: str | None = None) -> list[Path]:
    """The files in the directory that a row of a .sdf or .gdf file names.

    The path in the row is from the folder of the model, and the directory may be a folder in it (a dataset holds the
    files from its own folder down), so leading folders are dropped from the path until there are files.

    Args:
        directory: Where to look.
        data_path: The file of a station, or the base path of a grid variable. A base path that ends in a slash is a
            folder of grids named by their time only.
        extension: The extension of a grid variable. None for a station.
    """
    *folders, name = data_path.split('/')
    folders = [folder for folder in folders if folder not in ('', '.', '..')]
    for start in range(len(folders) + 1):
        folder = Path(directory).joinpath(*folders[start:])
        if name and (folder / name).is_file():
            return [folder / name]
        found = grid_files(folder, name, extension) if extension else []
        if found:
            return found
    return []


def _leads_to_files(model_root, data_path, extension, with_time=None):
    """True when tRIBS finds the data files of a row, started in the folder of the model."""
    if extension is None:
        return (model_root / data_path).is_file()
    folder, _, name = data_path.rpartition('/')
    return bool(grid_files(model_root / folder, name, extension, with_time))


def repoint_data_files(path: Path | str, model_root: Path | str):
    """Make the paths in a tRIBS 6 .sdf or .gdf file lead from the folder of the model to its data files, and write
    the extensions of a .gdf file as tRIBS reads them, without a dot.

    A path that already leads to its files is kept, and so is one whose files are not found.
    """
    path, model_root = Path(path), Path(model_root)
    lines = [path.read_text().splitlines()[0]]
    for columns in read_rows(path):
        extension = None
        if path.suffix == GDF:
            extension = columns[2] = columns[2].lstrip('.')
        data_path = columns[1]
        if data_path not in ('', NO_DATA) and not _leads_to_files(model_root, data_path, extension):
            found = find_data_files(path.parent, data_path, extension)
            if found:
                folder = found[0].parent.relative_to(model_root)
                columns[1] = '/'.join([*folder.parts, data_path.rpartition('/')[2]])
        lines.append(','.join(columns))
    path.write_text('\n'.join(lines) + '\n')


def missing_data_files(path: Path | str, model_root: Path | str, with_time: bool | None = None) -> list[str]:
    """The paths in a tRIBS 6 .sdf or .gdf file at which tRIBS, started in the folder of the model, finds no files.

    Args:
        path: The .sdf or .gdf file.
        model_root: The folder of the model.
        with_time: Which grids of a .gdf file tRIBS reads (see ``grid_files``).
    """
    path = Path(path)
    return [
        row[1] for row in read_rows(path) if row[1] not in ('', NO_DATA)
        and not _leads_to_files(Path(model_root), row[1], row[2] if path.suffix == GDF else None, with_time)
    ]


def has_timestamp(name: str) -> bool:
    """True when a grid's file name, without extension, ends in the time it is for."""
    return re.search(f'{_TIME}$', Path(name).stem) is not None
