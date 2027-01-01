import pytest

from tribs_adapter.workflows.run_simulation.input_check import MissingInputFile, missing_input_files, read_cards

# The files tRIBS opens whatever the options are
ALWAYS = ('SOILTABLENAME', 'SOILMAPNAME', 'LANDTABLENAME', 'LANDMAPNAME', 'GWATERFILE')


def _write_model(folder, cards, files=()):
    """A model folder: a control file with the given cards, and the given files (empty) beside it."""
    for file in files:
        (folder / file).parent.mkdir(parents=True, exist_ok=True)
        (folder / file).write_text('')
    text = ''.join(f'{card}:    A comment\n{value}\n\n' for card, value in cards.items())
    control_file = folder / 'tRIBS.in'
    control_file.write_text(text)
    return control_file


def _complete_cards(**changes):
    cards = {card: f'Input/{card.lower()}.dat' for card in ALWAYS}
    cards.update(changes)
    return cards


def _files_of(cards):
    return [value for value in cards.values() if '/' in value]


def test_read_cards_takes_the_line_after_the_card(tmp_path):
    control_file = tmp_path / 'tRIBS.in'
    control_file.write_text(
        'STARTDATE:    Starting time (MM/DD/YYYY/HH/MM)\n06/01/2004/00/00\n\n'
        '  GWATERFILE:   Ground water file\n  Input/gw.asc  \n'
    )

    assert read_cards(control_file) == {'STARTDATE': '06/01/2004/00/00', 'GWATERFILE': 'Input/gw.asc'}


@pytest.mark.parametrize('text', [
    'GWATERFILE:   Ground water file\n\nOPTBEDROCK:   Bedrock option\n0\n',
    'GWATERFILE:   Ground water file\nOPTBEDROCK:   Bedrock option\n0\n',
    'OPTBEDROCK:   Bedrock option\n0\nGWATERFILE:   Ground water file',
])
def test_read_cards_card_without_a_value_is_empty(tmp_path, text):
    control_file = tmp_path / 'tRIBS.in'
    control_file.write_text(text)

    assert read_cards(control_file) == {'GWATERFILE': '', 'OPTBEDROCK': '0'}


def test_read_cards_first_of_a_repeated_card_counts(tmp_path):
    control_file = tmp_path / 'tRIBS.in'
    control_file.write_text('GWATERFILE:\nInput/first.asc\nGWATERFILE:\nInput/second.asc\n')

    assert read_cards(control_file) == {'GWATERFILE': 'Input/first.asc'}


def test_missing_input_files_none_when_every_file_is_there(tmp_path):
    cards = _complete_cards()
    control_file = _write_model(tmp_path, cards, files=_files_of(cards))

    assert missing_input_files(control_file) == []


def test_missing_input_files_card_without_a_value(tmp_path):
    cards = _complete_cards(GWATERFILE='')
    control_file = _write_model(tmp_path, cards, files=_files_of(cards))

    missing = missing_input_files(control_file)

    assert missing == [MissingInputFile(card='GWATERFILE', path='')]
    assert str(missing[0]) == 'GWATERFILE has no file name'


def test_missing_input_files_file_that_is_not_there(tmp_path):
    cards = _complete_cards()
    files = [file for file in _files_of(cards) if file != cards['SOILMAPNAME']]
    control_file = _write_model(tmp_path, cards, files=files)

    missing = missing_input_files(control_file)

    assert missing == [MissingInputFile(card='SOILMAPNAME', path='Input/soilmapname.dat')]
    assert str(missing[0]) == 'SOILMAPNAME: Input/soilmapname.dat not found'


def test_missing_input_files_card_left_out_of_the_control_file(tmp_path):
    cards = _complete_cards()
    del cards['LANDTABLENAME']
    control_file = _write_model(tmp_path, cards, files=_files_of(cards))

    assert missing_input_files(control_file) == [MissingInputFile(card='LANDTABLENAME', path='')]


def test_missing_input_files_a_folder_is_not_a_file(tmp_path):
    cards = _complete_cards(GWATERFILE='Input')
    control_file = _write_model(tmp_path, cards, files=_files_of(cards))

    assert missing_input_files(control_file) == [MissingInputFile(card='GWATERFILE', path='Input')]


def test_missing_input_files_keeps_the_order_tribs_checks_in(tmp_path):
    control_file = _write_model(tmp_path, {'OPTMESHINPUT': '2'})

    assert [m.card for m in missing_input_files(control_file)] == ['POINTFILENAME', *ALWAYS]


@pytest.mark.parametrize(
    'card,option_card,opens,skips', [
        ('POINTFILENAME', 'OPTMESHINPUT', ['2', '8'], ['1', '3', '9']),
        ('RESPOLYGONID', 'OPTRESERVOIR', ['1'], ['0']),
        ('RESDATA', 'OPTRESERVOIR', ['1'], ['0']),
        ('SCGRID', 'OPTSOILTYPE', ['1'], ['0']),
        ('DEMFILE', 'OPTRADSHELT', ['1', '2', '3'], ['0']),
        ('GAUGESTATIONS', 'RAINSOURCE', ['3'], ['1', '2']),
        ('BEDROCKFILE', 'OPTBEDROCK', ['1'], ['0']),
        ('HYDROMETCONVERT', 'CONVERTDATA', ['1'], ['0', '2']),
        ('GAUGECONVERT', 'CONVERTDATA', ['2'], ['0', '1']),
        ('HYDROMETSTATIONS', 'METDATAOPTION', ['1'], ['0', '2']),
        ('HYDROMETGRID', 'METDATAOPTION', ['2'], ['0', '1']),
        ('LUGRID', 'OPTLANDUSE', ['1'], ['0']),
        ('WEATHERTABLENAME', 'STOCHASTICMODE', ['6'], ['0', '5']),
    ]
)
def test_missing_input_files_checks_a_file_only_for_the_options_that_use_it(
    tmp_path, card, option_card, opens, skips
):
    for value in opens + skips:
        folder = tmp_path / value
        folder.mkdir()
        cards = _complete_cards(**{option_card: value, card: 'Input/not_there.dat'})
        control_file = _write_model(folder, cards, files=[cards[c] for c in ALWAYS])

        # Another card of the same option (RESDATA beside RESPOLYGONID) is reported too: look at this one only
        found = [missing for missing in missing_input_files(control_file) if missing.card == card]

        expected = [MissingInputFile(card=card, path='Input/not_there.dat')] if value in opens else []
        assert found == expected, f'{option_card} = {value}'


@pytest.mark.parametrize('option', [None, 'yes', ''])
def test_missing_input_files_option_missing_or_unreadable_skips_its_files(tmp_path, option):
    cards = _complete_cards(BEDROCKFILE='Input/not_there.dat')
    if option is not None:
        cards['OPTBEDROCK'] = option
    control_file = _write_model(tmp_path, cards, files=[cards[c] for c in ALWAYS])

    assert missing_input_files(control_file) == []
