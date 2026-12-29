import pytest

from tribs_adapter.workflows.prepare_soil_parameters.read_write_soil_file import (
    read_soil_table, texture_parameter_rows, textures_by_id, update_soil_table, write_soil_table
)

# What Run Rosetta3 gets from pytRIBS for the one class of the Cedar Flats CF1 watershed
ROSETTA_ROW = '9999.99    9999.99    9999.99    9999.99    9999.99    9999.99    undefined    undefined    9999.99' \
    '    undefined    undefined'
SDT_FORMS = {
    '12 columns': (f'1 12\n1   {ROSETTA_ROW}\n', {'1': 'loam'}),
    '13 columns, from before the texture column was dropped': (f'1 13\n1   {ROSETTA_ROW} loam\n', None),
}
TABLE = {
    'Soil Texture Class': ['loam'],
    'Saturated Anisotropy Ratio (As)': [300.0],
    'Unsaturated Anisotropy Ratio (Au)': [900.0],
    'Porosity (n)': [9999.99],
    'Volumetric Heat Conductivity (ks) (J/msK)': [0.7],
    'Soil Heat Capacity (Cs) (J/m^3K)': [1400000.0],
}


@pytest.fixture(params=list(SDT_FORMS), ids=list(SDT_FORMS))
def soil_table(request, tmp_path):
    """Path to a soils.sdt as Run Rosetta3 writes it, and the texture names kept apart from it (if any)."""
    text, textures = SDT_FORMS[request.param]
    path = tmp_path / 'soils.sdt'
    path.write_text(text)
    return path, textures


def test_read_soil_table(soil_table):
    path, textures = soil_table

    rows = read_soil_table(path, textures)

    assert len(rows) == 1
    assert rows[0]['ID'] == '1'
    assert rows[0]['Texture'] == 'loam'
    assert rows[0]['As'] == 'undefined'
    assert rows[0]['n'] == '9999.99'


def test_read_soil_table_without_texture_names(tmp_path):
    path = tmp_path / 'soils.sdt'
    path.write_text(f'1 12\n1   {ROSETTA_ROW}\n')

    assert read_soil_table(path)[0]['Texture'] == 'class 1'


def test_read_soil_table_wrong_column_count(tmp_path):
    path = tmp_path / 'soils.sdt'
    path.write_text('1 5\n1 2 3 4 5\n')

    with pytest.raises(ValueError, match='has 5 columns; expected 12'):
        read_soil_table(path)


def test_write_soil_table_has_twelve_columns(tmp_path):
    rows = [{
        'ID': 1, 'Ks': 9999.99, 'thetaS': 9999.99, 'thetaR': 9999.99, 'm': 9999.99, 'PsiB': 9999.99, 'f': 9999.99,
        'As': 'undefined', 'Au': 'undefined', 'n': 9999.99, 'ks': 'undefined', 'Cs': 'undefined', 'Texture': 'loam',
    }]
    path = tmp_path / 'soils.sdt'

    write_soil_table(rows, path)

    lines = path.read_text().splitlines()
    assert lines[0] == '1 12'
    assert len(lines[1].split()) == 12
    assert 'loam' not in lines[1]
    assert textures_by_id(rows) == {'1': 'loam'}


def test_texture_parameter_rows_defaults(soil_table):
    """Rosetta3 leaves As, Au, ks and Cs undefined: the table shows values tRIBS can run with, not zeros."""
    path, textures = soil_table

    table_rows = texture_parameter_rows(read_soil_table(path, textures))

    assert table_rows == [{
        'Soil Texture Class': 'loam',
        'Saturated Anisotropy Ratio (As)': 300.0,
        'Unsaturated Anisotropy Ratio (Au)': 900.0,
        'Porosity (n)': 9999.99,  # taken from the porosity grid
        'Volumetric Heat Conductivity (ks) (J/msK)': 0.7,
        'Soil Heat Capacity (Cs) (J/m^3K)': 1400000.0,
    }]


def test_texture_parameter_rows_keeps_values(tmp_path):
    path = tmp_path / 'soils.sdt'
    path.write_text('1 12\n1 9999.99 9999.99 9999.99 9999.99 9999.99 9999.99 150.0 450.0 0.45 0.5 1200000.0\n')

    table_row = texture_parameter_rows(read_soil_table(path, {'1': 'loam'}))[0]

    assert [table_row[column] for column in list(TABLE)[1:]] == [150.0, 450.0, 0.45, 0.5, 1200000.0]


def test_update_soil_table(soil_table):
    path, textures = soil_table

    warnings = update_soil_table(path, TABLE, textures)

    assert warnings == []
    lines = path.read_text().splitlines()
    assert lines[0] == '1 12'
    # ID Ks thetaS thetaR m PsiB f As Au n ks Cs, as in the CF01 reference soils.sdt
    assert [float(value) for value in lines[1].split()] == [
        1, 9999.99, 9999.99, 9999.99, 9999.99, 9999.99, 9999.99, 300, 900, 9999.99, 0.7, 1400000
    ]


def test_update_soil_table_twice(soil_table):
    """The job can be run again on the table it wrote."""
    path, textures = soil_table
    update_soil_table(path, TABLE, textures)
    first = path.read_text()

    update_soil_table(path, TABLE, textures or {'1': 'loam'})

    assert path.read_text() == first


def test_update_soil_table_warns_on_zero(soil_table):
    path, textures = soil_table
    table = {**TABLE, 'Saturated Anisotropy Ratio (As)': [0.0], 'Porosity (n)': [0.0]}

    warnings = update_soil_table(path, table, textures)

    assert warnings == ['Saturated Anisotropy Ratio (As) of texture class "loam" is 0.']


@pytest.mark.parametrize('value', ['undefined', '', None])
def test_update_soil_table_rejects_a_value_that_is_not_a_number(soil_table, value):
    path, textures = soil_table
    before = path.read_text()
    table = {**TABLE, 'Soil Heat Capacity (Cs) (J/m^3K)': [value]}

    with pytest.raises(ValueError, match=r'Soil Heat Capacity \(Cs\) \(J/m\^3K\) of texture class "loam"'):
        update_soil_table(path, table, textures)

    assert path.read_text() == before
