"""
********************************************************************************
* Name: read_write_soil_file.py
* Author: EJones
* Created On: April 23, 2024
* Copyright: (c) Aquaveo 2024
********************************************************************************
"""
import os
import math
from pathlib import Path
from pytRIBS.classes import Soil
import pandas as pd
from tribs_adapter.resources.dataset import Dataset


SOIL_TABLE_FILE = 'soils.sdt'
SOIL_TABLE_COLUMNS = 12  # ID Ks thetaS thetaR m PsiB f As Au n ks Cs: what tRIBS reads
GRID_VALUE = '9999.99'  # In the .sdt, "take this parameter from its grid"
TEXTURES_ATTRIBUTE = 'soil_textures'  # Workflow attribute: texture class name by soil class ID

# Column of the Enter Texture Parameters table -> .sdt parameter and the value shown when Rosetta3 gave none. tRIBS
# has no grid for the anisotropy ratios and the heat terms, and 0 for them removes lateral flow (As, Au) and breaks
# the soil heat terms (ks, Cs). The values are those of the Cedar Flats CF01 reference model. Porosity (n) has a
# grid, so it stays 9999.99.
TEXTURE_PARAMETERS = {
    'Saturated Anisotropy Ratio (As)': ('As', 300.0),
    'Unsaturated Anisotropy Ratio (Au)': ('Au', 900.0),
    'Porosity (n)': ('n', float(GRID_VALUE)),
    'Volumetric Heat Conductivity (ks) (J/msK)': ('ks', 0.7),
    'Soil Heat Capacity (Cs) (J/m^3K)': ('Cs', 1400000.0),
}
TEXTURE_COLUMN = 'Soil Texture Class'


def _header(file_path):
    """The number of soil classes and of columns the first line of a soil table declares."""
    with open(file_path) as f:
        header = f.readline().split()
    try:
        num_types, num_params = int(header[0]), int(header[1])
    except (IndexError, ValueError):
        raise ValueError(f'Soil table "{Path(file_path).name}" does not start with a class and a column count.')
    if num_params not in (SOIL_TABLE_COLUMNS, SOIL_TABLE_COLUMNS + 1):
        raise ValueError(f'Soil table "{Path(file_path).name}" has {num_params} columns; expected 12.')
    return num_types, num_params


def read_soil_table(file_path, textures=None):
    """
    Read a soil table (.sdt), with or without a texture class name as a 13th column.

    Args:
        file_path: Path to the .sdt file.
        textures (dict): texture class name by soil class ID, for a table without the texture column.

    Raises:
        ValueError: If the table does not have 12 or 13 columns, or not the rows its first line declares.

    Returns:
        list[dict]: one dict per soil class, with the .sdt parameters as text and its "Texture".
    """
    num_types, num_params = _header(file_path)
    has_textures = num_params > SOIL_TABLE_COLUMNS
    rows = Soil().read_soil_table(textures=has_textures, file_path=str(file_path))
    # pytRIBS leaves out a row it cannot read; writing the table back would then lose that class
    if rows is None or len(rows) != num_types:
        raise ValueError(
            f'Soil table "{Path(file_path).name}" declares {num_types} classes but {len(rows or [])} rows could be '
            f'read.'
        )
    if not has_textures:
        textures = textures or {}
        for row in rows:
            row['Texture'] = textures.get(str(row['ID']), f'class {row["ID"]}')
    return rows


def stored_or_file_textures(file_path, stored=None):
    """
    The texture class name of each soil class: the stored ones, or those of a table that still has them.

    Args:
        file_path: Path to the .sdt file.
        stored (dict): texture class name by soil class ID, as Run Rosetta3 keeps it on the workflow.

    Raises:
        ValueError: If there are no stored names and the table has no texture column to take them from.

    Returns:
        dict: texture class name by soil class ID.
    """
    if stored:
        return stored
    if _header(file_path)[1] <= SOIL_TABLE_COLUMNS:
        raise ValueError(
            f'The texture class names of soil table "{Path(file_path).name}" are not known. Run the "Run Rosetta3" '
            f'step again.'
        )
    return textures_by_id(read_soil_table(file_path))


def write_soil_table(rows, file_path):
    """Write a soil table (.sdt) with the 12 columns tRIBS reads, without the texture class names."""
    Soil().write_soil_table(rows, str(file_path), textures=False)


def textures_by_id(rows):
    """The texture class name of each soil class, by ID as text (the form a workflow attribute keeps)."""
    return {str(row['ID']): row['Texture'] for row in rows}


def texture_parameter_rows(rows):
    """
    The rows of the Enter Texture Parameters table for the classes of a soil table.

    A parameter Rosetta3 left "undefined" gets its default; any other value, 9999.99 included, is kept.
    """
    table_rows = []
    for row in rows:
        table_row = {TEXTURE_COLUMN: row['Texture']}
        for column, (parameter, default) in TEXTURE_PARAMETERS.items():
            table_row[column] = default if row[parameter] == 'undefined' else float(row[parameter])
        table_rows.append(table_row)
    return table_rows


def update_soil_table(file_path, table, textures=None):
    """
    Write the values of the Enter Texture Parameters table into a soil table (.sdt).

    Args:
        file_path: Path to the .sdt file, rewritten in place with 12 columns.
        table (dict): column name -> list of values, one per texture class, as the table step saves it.
        textures (dict): texture class name by soil class ID, for a table without the texture column.

    Raises:
        ValueError: If a soil class has no row in the table, or a value is not a finite number. The file is then
            left as it was.

    Returns:
        list[str]: a warning for each value of 0 that tRIBS would run with.
    """
    rows = read_soil_table(file_path, textures)
    warnings = []
    for row in rows:
        if row['Texture'] not in table[TEXTURE_COLUMN]:
            raise ValueError(
                f'Soil class {row["ID"]} has texture class "{row["Texture"]}", which is not in the table of texture '
                f'parameters ({", ".join(map(str, table[TEXTURE_COLUMN]))}).'
            )
        idx = table[TEXTURE_COLUMN].index(row['Texture'])
        for column, (parameter, _) in TEXTURE_PARAMETERS.items():
            try:
                value = float(table[column][idx])
            except (TypeError, ValueError):
                value = math.nan
            if not math.isfinite(value):
                raise ValueError(
                    f'{column} of texture class "{row["Texture"]}" is not a number: {table[column][idx]!r}.'
                )
            if value == 0 and parameter != 'n':
                warnings.append(f'{column} of texture class "{row["Texture"]}" is 0.')
            row[parameter] = value
    write_soil_table(rows, file_path)
    return warnings


def read_soil_data_to_df(request, session, resource, work_step, *args, **kwargs):
    """
    Read the soil data from the file and return as a pandas DataFrame.
    """
    soil_table_dataset_id = work_step.workflow.get_attribute('soil_table_dataset_id')
    if soil_table_dataset_id is None:
        return None

    dataset = session.query(Dataset).get(soil_table_dataset_id)
    file_path = os.path.join(dataset.file_collection_client.path, SOIL_TABLE_FILE)
    rows = read_soil_table(file_path, work_step.workflow.get_attribute(TEXTURES_ATTRIBUTE))
    return pd.DataFrame(data=texture_parameter_rows(rows))
