import datetime
import json

import pytest

from tribs_adapter.io import options
from tribs_adapter.io.input_file import FileDatabasePath, tRIBSInput
from tribs_adapter.io.util import parse_in_file

BENCHMARKS = ['salas_snow', 'cf01']

# Cards of the tRIBS 5.x input file that tRIBS 6 no longer has
REMOVED_CARDS = [
    'ETISTEP', 'VELOCITYCOEF', 'VELOCITYRATIO', 'MINSNTEMP', 'SNLIQFRAC', 'CONVERTDATA', 'INPUTTIME',
    'ARCINFOFILENAME', 'HYDROMETCONVERT', 'HYDROMETBASENAME', 'GAUGECONVERT', 'GAUGEBASENAME', 'OUTHYDROFILENAME',
    'OUTHYDROEXTENSION', 'RIBSHYDOUTPUT', 'OPTINTERHYDRO', 'OPTHEADER', 'FORECASTMODE', 'FORECASTFILE',
    'FORECASTTIME', 'FORECASTLEADTIME', 'FORECASTLENGTH', 'CLIMATOLOGY', 'STOCHASTICMODE', 'PMEAN', 'STDUR', 'ISTDUR',
    'SEED', 'PERIOD', 'MAXPMEAN', 'MAXSTDURMN', 'MAXISTDURMN', 'WEATHERTABLENAME', 'OPTVIZ', 'OUTVIZFILENAME',
]


@pytest.fixture
def v6_dir(input_files_dir):
    return input_files_dir / 'v6'


def _written_cards(tribs_input, tmp_path):
    """Card -> value text of the file the model writes."""
    return parse_in_file(tribs_input.to_input_file(tmp_path / 'written.in'))


@pytest.mark.parametrize('name', BENCHMARKS)
def test_from_input_file_reads_a_benchmark_control_file(name, v6_dir):
    expected = json.loads((v6_dir / f'{name}.json').read_text())

    tribs_input = tRIBSInput.from_input_file(v6_dir / f'{name}.in')

    assert json.loads(tribs_input.model_dump_json()) == expected


@pytest.mark.parametrize('name', BENCHMARKS)
def test_to_input_file_writes_a_benchmark_control_file(name, v6_dir, tmp_path):
    tribs_input = tRIBSInput(**json.loads((v6_dir / f'{name}.json').read_text()))

    written = tribs_input.to_input_file(tmp_path / f'{name}.in')

    assert written.read_text() == (v6_dir / f'{name}__written.in').read_text()


@pytest.mark.parametrize('name', BENCHMARKS)
def test_a_written_file_reads_back_as_the_same_model(name, v6_dir, tmp_path):
    tribs_input = tRIBSInput.from_input_file(v6_dir / f'{name}.in')

    read_back = tRIBSInput.from_input_file(tribs_input.to_input_file(tmp_path / f'{name}.in'))

    assert read_back.model_dump() == tribs_input.model_dump()
    assert [card for card, _ in read_back.files()] == [card for card, _ in tribs_input.files()]


def test_from_input_file_reads_the_cards_tribs_6_added(v6_dir):
    tribs_input = tRIBSInput.from_input_file(v6_dir / 'cf01.in')

    meteorological = tribs_input.run_parameters.meteorological_variables
    assert (meteorological.UTCOFFSET, meteorological.CENTROIDLAT, meteorological.CENTROIDLONG) == (-7, 34.633, -111.563)
    assert tribs_input.files_and_pathnames.module_data.SNOWFILENAME.path == 'Input/snow.spf'
    assert tribs_input.run_parameters.time_variables.STARTDATE == datetime.datetime(2020, 1, 1, 0, 0)


def test_from_input_file_reads_the_meteorological_parameters(v6_dir):
    tribs_input = tRIBSInput.from_input_file(v6_dir / 'salas_snow.in')

    assert tribs_input.run_parameters.meteorological_variables.TLINKE == 2.5


def test_a_card_with_the_word_none_is_not_set(v6_dir):
    tribs_input = tRIBSInput.from_input_file(v6_dir / 'salas_snow.in')  # DEMFILE, GAUGESTATIONS, RESTARTINTRVL: None

    assert tribs_input.files_and_pathnames.resampling_grids.DEMFILE.path == ''
    assert tribs_input.modes.restart.RESTARTINTRVL is None
    assert 'DEMFILE' not in [card for card, _ in tribs_input.files()]
    assert 'GAUGESTATIONS' not in [card for card, _ in tribs_input.files()]


def test_from_flat_dict_ignores_the_cards_tribs_6_removed():
    flat = {card: '1' for card in REMOVED_CARDS}
    flat['RUNTIME'] = '12'

    tribs_input = tRIBSInput.from_flat_dict(flat, 'model.in')

    assert tribs_input.run_parameters.time_variables.RUNTIME == 12
    assert set(REMOVED_CARDS).isdisjoint(json.dumps(tribs_input.model_dump(mode='json')).replace('"', ' ').split())


def test_to_input_file_writes_no_removed_card(tmp_path):
    written = _written_cards(tRIBSInput(), tmp_path)

    assert set(REMOVED_CARDS).isdisjoint(written)


def test_to_input_file_never_writes_the_word_none(tmp_path):
    text = tRIBSInput().to_input_file(tmp_path / 'default.in').read_text()

    values = [line.strip() for line in text.splitlines() if not line.startswith('#')]
    assert 'None' not in values


@pytest.mark.parametrize('card', ['SNOWFILENAME', 'RSPARAMFILE', 'DYNVARFILE'])
def test_a_module_file_card_is_left_out_until_it_has_a_file(card, tmp_path):
    tribs_input = tRIBSInput()
    assert card not in _written_cards(tribs_input, tmp_path)

    tribs_input.set_value(card, FileDatabasePath(path=f'Input/{card.lower()}.txt'))

    assert _written_cards(tribs_input, tmp_path)[card] == f'Input/{card.lower()}.txt'


@pytest.mark.parametrize('card,value', [
    ('UTCOFFSET', -7.0), ('CENTROIDLAT', 34.6), ('CENTROIDLONG', -111.5), ('NUMPARTITIONS', 3),
])
def test_an_optional_number_card_is_left_out_until_it_has_a_value(card, value, tmp_path):
    tribs_input = tRIBSInput()
    assert card not in _written_cards(tribs_input, tmp_path)

    tribs_input.set_value(card, value)

    assert _written_cards(tribs_input, tmp_path)[card] == str(value)


def test_an_empty_file_card_is_written_with_a_blank_value(tmp_path):
    text = tRIBSInput().to_input_file(tmp_path / 'default.in').read_text()

    lines = text.splitlines()
    graphfile = next(i for i, line in enumerate(lines) if line.startswith('GRAPHFILE:'))
    assert lines[graphfile + 1] == ''


def test_to_input_file_writes_the_start_date_with_minutes(tmp_path):
    tribs_input = tRIBSInput()
    tribs_input.set_value('STARTDATE', datetime.datetime(2020, 3, 4, 5, 30))

    assert _written_cards(tribs_input, tmp_path)['STARTDATE'] == '03/04/2020/05/30'


def test_channel_width_is_written_before_the_cards_that_start_with_its_name(tmp_path):
    # tRIBS finds a card by the start of the line, so CHANNELWIDTH must come before CHANNELWIDTHCOEFF and the like
    text = tRIBSInput().to_input_file(tmp_path / 'default.in').read_text()

    cards = [line.split(':')[0] for line in text.splitlines() if line[:1].isupper() and ':' in line]
    for card in cards:
        longer = [other for other in cards if other != card and other.startswith(card)]
        assert all(cards.index(card) < cards.index(other) for other in longer), card


def test_set_value_sets_a_card_the_input_file_did_not_have(v6_dir):
    tribs_input = tRIBSInput.from_flat_dict({'RUNTIME': '12'}, 'model.in')
    assert tribs_input.get_value('CENTROIDLAT') is None

    returned = tribs_input.set_value('CENTROIDLAT', 34.6)

    assert returned is tribs_input
    assert tribs_input.get_value('CENTROIDLAT') == 34.6


def test_set_value_makes_a_file_card_show_up_in_files():
    tribs_input = tRIBSInput()
    assert list(tribs_input.files()) == []

    tribs_input.set_value('POINTFILENAME', FileDatabasePath(path='Input/mesh.points'))

    assert [(card, value.path) for card, value in tribs_input.files()] == [('POINTFILENAME', 'Input/mesh.points')]


def test_set_value_of_a_card_tribs_6_does_not_have_is_an_error():
    with pytest.raises(KeyError, match='OUTHYDROFILENAME'):
        tRIBSInput().set_value('OUTHYDROFILENAME', 'Output/hyd/model')


def test_get_value_gives_the_default_for_a_card_that_was_not_given():
    tribs_input = tRIBSInput.from_flat_dict({'RUNTIME': '12'}, 'model.in')

    assert tribs_input.get_value('RUNTIME') == 12
    assert tribs_input.get_value('TIMESTEP', 'not given') == 'not given'
    assert tribs_input.get_value('OUTHYDROFILENAME', 'no such card') == 'no such card'


def test_setting_a_value_on_one_model_leaves_another_untouched():
    first, second = tRIBSInput(), tRIBSInput()

    first.set_value('UTCOFFSET', -7.0)

    assert second.run_parameters.meteorological_variables.UTCOFFSET is None


def test_copy_update_changes_the_given_cards_and_keeps_the_rest(v6_dir):
    tribs_input = tRIBSInput.from_input_file(v6_dir / 'salas_snow.in')

    updated = tribs_input.copy_update({'run_parameters': {'time_variables': {'RUNTIME': 48}}})

    assert updated.run_parameters.time_variables.RUNTIME == 48
    assert updated.run_parameters.time_variables.TIMESTEP == tribs_input.run_parameters.time_variables.TIMESTEP
    assert updated.files_and_pathnames.mesh_generation.POINTFILENAME.path == 'Input/salas.points'
    assert tribs_input.run_parameters.time_variables.RUNTIME == 240


def test_the_defaults_are_valid_tribs_6_option_values():
    run_options = tRIBSInput().run_options

    assert run_options.RAINSOURCE == options.OptRainSource.rainGauges == 2
    assert run_options.OPTINTERCEPT == options.OptIntercept.canopyWaterBalance == 1


@pytest.mark.parametrize('card,valid', [
    ('OPTMESHINPUT', [1, 2]), ('RAINSOURCE', [1, 2]), ('OPTEVAPOTRANS', [0, 1, 2]), ('OPTINTERCEPT', [0, 1]),
    ('OPTLANDUSE', [0, 1, 2]), ('OPTPERCOLATION', [0, 1, 2]), ('PARALLELMODE', [0, 1, 2]), ('GRAPHOPTION', [0, 1, 2]),
])
def test_an_option_card_takes_the_tribs_6_values_and_no_other(card, valid):
    for value in valid:
        assert tRIBSInput.from_flat_dict({card: str(value)}, 'model.in').get_value(card) == value
    with pytest.raises(ValueError):
        tRIBSInput.from_flat_dict({card: str(max(valid) + 1)}, 'model.in')
