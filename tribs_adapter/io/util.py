import os
import re
from datetime import datetime
from pathlib import Path

IN_CARD_PATTERN = "^(?![#]+)(?P<card>[A-Z0-9]+):?.*$"
IN_CARD_PROG = re.compile(IN_CARD_PATTERN)


def datetime_from_str(s: str | datetime) -> datetime | str:
    """Parse a tRIBS or ISO 8601 date string into a datetime without a time zone.

    tRIBS dates have no time zone: STARTDATE is compared with the times in the rain and weather files as written.
    A time zone on the value, such as the Z a browser adds, is dropped and the time kept as given.
    """
    if isinstance(s, datetime):
        return s.replace(tzinfo=None)
    if not isinstance(s, str):
        return s

    c = s.count("/")
    if c == 0:
        try:
            return datetime.fromisoformat(s.strip()).replace(tzinfo=None)
        except ValueError:
            return s
    elif c == 1:
        return s
    elif c == 2:
        return datetime.strptime(s, "%m/%d/%Y")
    elif c == 3:
        return datetime.strptime(s, "%m/%d/%Y/%H")
    else:
        return datetime.strptime(s, "%m/%d/%Y/%H/%M")


def parse_in_file(path: Path | str) -> dict[str, str]:
    """Parse .in file into flat dictionary."""
    with open(path, 'r') as f:
        lines = f.readlines()

    d = dict()
    for i, line in enumerate(lines):
        m = IN_CARD_PROG.match(line)
        if not m:
            continue
        card = m.group('card')
        value = lines[i + 1].strip()
        if value:
            d.update({card: value})

    return d


def check_files_and_folders_for_filetype(path, filetype):
    """Check through files and folders and search for the first file with the given filetype.

    Args:
        path (str): The selected path to begin the search
        filetype (str): the extension or suffix of the filetype

    Return:
        file (str): The full path to the found file or None if not found

    """
    file = None
    for filename in os.listdir(path):
        full_filename = os.path.join(path, filename)
        if os.path.isdir(full_filename):
            result = check_files_and_folders_for_filetype(full_filename, filetype)
            if result is not None:
                return result
        elif os.path.isfile(full_filename):
            if Path(filename).suffix == filetype:
                file = full_filename
                return file


def relink_station_data_files(sdf_path: Path | str, folder: str, model_root: Path | str | None = None) -> int:
    """Point the rows of a station file (.sdf) at their data files (.mdf) in the folder the model keeps them in.

    tRIBS opens each station's data file by the path its row gives, relative to the folder the model runs in. A
    station file written elsewhere can name its data files by a path that only existed there.

    Args:
        sdf_path: The station file to rewrite in place.
        folder: The model folder holding the data files, relative to the model root, e.g. "Rain" or "Weather".
        model_root: When given, a row is left alone if its path already leads to a file under this folder, and is
            only changed if the data file is in ``folder``. When not given, every row is changed.

    Returns:
        The number of rows changed.
    """
    sdf_path = Path(sdf_path)
    with sdf_path.open() as f:
        lines = f.readlines()

    changed = 0
    for i, line in enumerate(lines[1:], start=1):  # The first line holds the counts
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        station_id, data_path, rest = parts
        # A path from another system may use either separator
        relinked = f'{folder}/{re.split(r"[\\/]", data_path)[-1]}'
        if relinked == data_path:
            continue
        if model_root is not None:
            root = Path(model_root)
            # An absolute path is another system's, even if a file happens to be there on this one
            is_absolute = data_path.startswith(('/', '\\')) or re.match(r'[A-Za-z]:', data_path) is not None
            resolves = not is_absolute and (root / data_path).is_file()
            if resolves or not (root / relinked).is_file():
                continue
        lines[i] = f'{station_id} {relinked} {rest}'
        changed += 1

    if changed:
        with sdf_path.open('w') as f:
            f.writelines(lines)
    return changed


def relink_station_files(model_root: Path | str) -> int:
    """Point every station file (.sdf) under a model folder at its data files (.mdf), where a row needs it.

    Each station file is checked against the folder it is in (see ``relink_station_data_files``): a row that
    already leads to a file is left alone, and a row is only changed when its data file is beside the station file.
    A station file in the model folder itself is left alone.

    Returns:
        The number of rows changed.
    """
    model_root = Path(model_root)
    changed = 0
    for sdf_path in sorted(model_root.rglob('*.sdf')):
        folder = sdf_path.parent.relative_to(model_root).as_posix()
        if folder == '.':
            continue
        changed += relink_station_data_files(sdf_path, folder, model_root=model_root)
    return changed
