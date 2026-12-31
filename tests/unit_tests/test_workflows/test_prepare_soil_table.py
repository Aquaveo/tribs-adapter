import pytest

from tribs_adapter.workflows.prepare_soil_parameters.read_write_soil_file import (
    read_soil_table, stored_or_file_textures, texture_parameter_rows, textures_by_id, update_soil_table,
    write_soil_table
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


TWO_CLASSES = f'2 12\n1   {ROSETTA_ROW}\n2   {ROSETTA_ROW}\n'
TWO_CLASS_TABLE = {
    'Soil Texture Class': ['sandy_loam', 'loam'],
    'Saturated Anisotropy Ratio (As)': [100.0, 300.0],
    'Unsaturated Anisotropy Ratio (Au)': [200.0, 900.0],
    'Porosity (n)': [9999.99, 0.4],
    'Volumetric Heat Conductivity (ks) (J/msK)': [0.5, 0.7],
    'Soil Heat Capacity (Cs) (J/m^3K)': [1200000.0, 1400000.0],
}


def test_update_soil_table_matches_each_class_to_its_texture_row(tmp_path):
    """The table lists textures in another order than the soil classes."""
    path = tmp_path / 'soils.sdt'
    path.write_text(TWO_CLASSES)
    textures = {'1': 'loam', '2': 'sandy_loam'}

    update_soil_table(path, TWO_CLASS_TABLE, textures)

    loam, sandy_loam = read_soil_table(path, textures)
    assert (loam['Texture'], float(loam['As']), float(loam['n'])) == ('loam', 300.0, 0.4)
    assert (sandy_loam['Texture'], float(sandy_loam['As']), float(sandy_loam['n'])) == ('sandy_loam', 100.0, 9999.99)


def test_update_soil_table_rejects_a_class_whose_texture_is_not_in_the_table(tmp_path):
    path = tmp_path / 'soils.sdt'
    path.write_text(TWO_CLASSES)

    with pytest.raises(ValueError, match='Soil class 2 has texture class "clay"'):
        update_soil_table(path, TWO_CLASS_TABLE, {'1': 'loam', '2': 'clay'})

    assert path.read_text() == TWO_CLASSES


@pytest.mark.parametrize('value', ['nan', 'inf', float('nan')])
def test_update_soil_table_rejects_a_value_that_is_not_finite(tmp_path, value):
    path = tmp_path / 'soils.sdt'
    path.write_text(SDT_FORMS['12 columns'][0])
    table = {**TABLE, 'Saturated Anisotropy Ratio (As)': [value]}

    with pytest.raises(ValueError, match='is not a number'):
        update_soil_table(path, table, {'1': 'loam'})

    assert path.read_text() == SDT_FORMS['12 columns'][0]


def test_read_soil_table_rejects_a_table_with_a_row_it_cannot_read(tmp_path):
    """pytRIBS skips a row with the wrong number of values; writing the table back would lose the class."""
    path = tmp_path / 'soils.sdt'
    path.write_text(f'2 12\n1   {ROSETTA_ROW}\n2   9999.99 9999.99\n')

    with pytest.raises(ValueError, match='declares 2 classes but 1 rows'):
        read_soil_table(path)


@pytest.mark.parametrize('text', ['', '1\n', 'soils 12\n'])
def test_read_soil_table_rejects_a_table_without_a_header(tmp_path, text):
    path = tmp_path / 'soils.sdt'
    path.write_text(text)

    with pytest.raises(ValueError, match='does not start with a class and a column count'):
        read_soil_table(path)


def test_stored_or_file_textures_prefers_the_stored_names(soil_table):
    path, _ = soil_table

    assert stored_or_file_textures(path, {'1': 'silt'}) == {'1': 'silt'}


def test_stored_or_file_textures_reads_a_table_that_still_has_the_names(tmp_path):
    path = tmp_path / 'soils.sdt'
    path.write_text(f'1 13\n1   {ROSETTA_ROW} loam\n')

    assert stored_or_file_textures(path, None) == {'1': 'loam'}


def test_stored_or_file_textures_does_not_invent_names(tmp_path):
    path = tmp_path / 'soils.sdt'
    path.write_text(SDT_FORMS['12 columns'][0])

    with pytest.raises(ValueError, match='Run the "Run Rosetta3" step again'):
        stored_or_file_textures(path, {})
