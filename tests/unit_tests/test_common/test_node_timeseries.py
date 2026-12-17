"""Tests for the readers of node, outlet and basin time series files (tribs_adapter/common/node_timeseries.py)."""
from pathlib import Path

import pandas as pd
import pytest

from tribs_adapter.common import node_timeseries as nts

FILES = Path(__file__).resolve().parent.parent.parent / 'files'

NUMBERED_PIXEL = (
    '1-NodeID  2-Time,hr  3-Nwt,mm  4-QpOut,mm/h  5-SoilMoist,d/l\n'
    '    1656      0001.00 375.2 0.5 0.80\n'
    '    1656      0002.00 376.2 0.0 0.81\n'
)
# Current tRIBS: no column numbers, units after underscores
PLAIN_PIXEL = (
    'NodeID Time_hr Nwt_mm QpOut_mm_h SoilMoist_[] \n'
    '    1656      0001.00 375.2 0.5 0.80\n'
    '    1656      0002.00 376.2 0.0 0.81\n'
)
QOUT = '1-Time,hr\t 2-Qstrm,m3/s\t3-Hlev,m\n0.0625\t0.5\t0.1\n0.1250\t0.7\t0.2\n'
MRF = 'Time\tSrf\tFState\t\nhr\tm3/s\t[]\t\n1.0\t0.25\t0\n2.0\t0.50\t1\n'


def _write(path, text):
    path.write_text(text)
    return str(path)


def test_parse_header_of_a_numbered_header():
    assert nts.parse_header(NUMBERED_PIXEL.splitlines()[0]) == [
        'NodeID', 'Time_hr', 'Nwt_mm', 'QpOut_mm-h', 'SoilMoist_d-l'
    ]


def test_parse_header_of_a_plain_header_gives_the_same_layer_names():
    assert nts.parse_header(PLAIN_PIXEL.splitlines()[0]) == [
        'NodeID', 'Time_hr', 'Nwt_mm', 'QpOut_mm-h', 'SoilMoist_[]'
    ]


def test_parse_header_of_a_tab_separated_qout_header():
    assert nts.parse_header(QOUT.splitlines()[0]) == ['Time_hr', 'Qstrm_m3-s', 'Hlev_m']


@pytest.mark.parametrize('text', [NUMBERED_PIXEL, PLAIN_PIXEL], ids=['numbered', 'plain'])
def test_read_node_file_reads_both_header_styles(tmp_path, text):
    frame = nts.read_node_file(_write(tmp_path / 'salas1656.pixel', text))

    assert frame['Time_hr'].tolist() == [1.0, 2.0]
    assert frame['Nwt_mm'].tolist() == [375.2, 376.2]
    assert frame['QpOut_mm-h'].tolist() == [0.5, 0.0]
    assert frame['NodeID'].tolist() == [1656.0, 1656.0]


def test_read_node_file_keeps_the_first_row_of_a_qout_file(tmp_path):
    """A qout file has no units row: its first data row is line two."""
    frame = nts.read_node_file(_write(tmp_path / 'salas_Outlet.qout', QOUT))

    assert frame['Time_hr'].tolist() == [0.0625, 0.125]
    assert frame['Qstrm_m3-s'].tolist() == [0.5, 0.7]


def test_node_file_variables_leaves_out_the_node_and_the_time(tmp_path):
    assert nts.node_file_variables(_write(tmp_path / 'a.pixel', PLAIN_PIXEL)) == [
        'Nwt_mm', 'QpOut_mm-h', 'SoilMoist_[]'
    ]
    assert nts.node_file_variables(_write(tmp_path / 'a_Outlet.qout', QOUT)) == ['Qstrm_m3-s', 'Hlev_m']


@pytest.mark.parametrize('text, message', [
    ('', 'Could not find the Time_hr column in the header of bad.pixel'),
    ('some text that is not a header\n1 2 3\n', 'Could not find the Time_hr column in the header of bad.pixel'),
    ('NodeID Time_hr Nwt_mm\n', 'bad.pixel has no data rows'),
    ('NodeID Time_hr Nwt_mm\n1 1.0\n', 'Line 2 of bad.pixel has 2 values for 3 columns'),
    ('NodeID Time_hr Nwt_mm\n1 1.0 2.0\n1 2.0 abc\n', 'Line 3 of bad.pixel holds a value that is not a number'),
    ('NodeID Time_hr Nwt_mm Nwt_mm\n1 1.0 2.0 3.0\n', 'The header of bad.pixel names a column twice'),
], ids=['empty', 'no time column', 'no rows', 'short row', 'not a number', 'duplicate column'])
def test_read_node_file_names_the_file_it_cannot_read(tmp_path, text, message):
    with pytest.raises(ValueError, match=message):
        nts.read_node_file(_write(tmp_path / 'bad.pixel', text))


def test_read_node_file_skips_blank_lines(tmp_path):
    frame = nts.read_node_file(_write(tmp_path / 'a.pixel', PLAIN_PIXEL + '\n\n'))

    assert len(frame) == 2


def test_read_basin_file_reads_the_units_row(tmp_path):
    frame, units = nts.read_basin_file(_write(tmp_path / 'salas0240_00.mrf', MRF))

    assert frame['Time'].tolist() == [1.0, 2.0]
    assert frame['Srf'].tolist() == [0.25, 0.5]
    assert units == {'Time': 'hr', 'Srf': 'm3/s', 'FState': None}


@pytest.mark.parametrize('text, message', [
    ('Srf\tMAP\nm3/s\tmm/hr\n1\t2\n', 'Could not find the Time column in the header of bad.mrf'),
    ('Time\tSrf\nhr\tm3/s\n', 'bad.mrf has no data rows'),
    ('Time\tSrf\nhr\tm3/s\n1.0\n', 'Line 3 of bad.mrf has 1 values for 2 columns'),
], ids=['no time column', 'no rows', 'short row'])
def test_read_basin_file_names_the_file_it_cannot_read(tmp_path, text, message):
    with pytest.raises(ValueError, match=message):
        nts.read_basin_file(_write(tmp_path / 'bad.mrf', text))


def test_pixel_files_by_node_uses_the_node_in_the_file_not_the_file_name(tmp_path):
    """salas1656.pixel also ends in 56: the file of node 56 is the one whose rows say 56."""
    node_1656 = _write(tmp_path / 'salas1656.pixel', PLAIN_PIXEL)
    node_56 = _write(tmp_path / 'salas56.pixel', PLAIN_PIXEL.replace('    1656 ', '      56 '))

    by_node, skipped = nts.pixel_files_by_node([node_1656, node_56])

    assert by_node == {1656: node_1656, 56: node_56}
    assert skipped == []


def test_pixel_file_node_reads_only_the_top_of_the_file(tmp_path):
    """Finding a node's file must not parse every file: a broken row further down is not even looked at."""
    path = _write(tmp_path / 'salas1656.pixel', PLAIN_PIXEL + 'this row is not data\n')

    assert nts.pixel_file_node(path) == 1656


@pytest.mark.parametrize('text, message', [
    ('NodeID Time_hr Nwt_mm\n', 'bad.pixel has no data rows'),
    ('NodeID Time_hr Nwt_mm\nabc 1.0 2.0\n', 'Could not read the node ID in the first data row of bad.pixel'),
], ids=['no rows', 'not a number'])
def test_pixel_file_node_names_the_file_it_cannot_read(tmp_path, text, message):
    with pytest.raises(ValueError, match=message):
        nts.pixel_file_node(_write(tmp_path / 'bad.pixel', text))


def test_pixel_files_by_node_skips_a_file_it_cannot_read_and_says_why(tmp_path, caplog):
    """One bad file among good ones costs only its own node: the others are still found."""
    good = _write(tmp_path / 'salas1656.pixel', PLAIN_PIXEL)
    _write(tmp_path / 'salas_Outlet.pixel', QOUT)  # no NodeID column
    _write(tmp_path / 'salas7.pixel', 'NodeID Time_hr Nwt_mm\n')  # no rows

    by_node, skipped = nts.pixel_files_by_node(sorted(str(p) for p in tmp_path.iterdir()))

    assert by_node == {1656: good}
    assert skipped == [
        'salas7.pixel has no data rows.',
        'Could not find the NodeID column in the header of salas_Outlet.pixel.',
    ]
    assert 'Skipped salas7.pixel' in caplog.text


def test_qout_files_by_point_skips_a_file_whose_name_gives_no_node(caplog):
    files = ['/out/hyd/salas_Outlet.qout', '/out/hyd/salas_final.qout', '/out/hyd/salas_7.qout']

    by_point, skipped = nts.qout_files_by_point(files)

    assert by_point == {'Outlet': '/out/hyd/salas_Outlet.qout', '7': '/out/hyd/salas_7.qout'}
    assert skipped == ['Could not tell the node of salas_final.qout: its name does not end in _Outlet or _<node ID>.']
    assert 'Skipped salas_final.qout' in caplog.text


def test_qout_files_by_point_takes_the_point_from_the_name():
    files = ['/out/hyd/salas_Outlet.qout', '/out/hyd/salas_1148.qout', '/out/hyd/small_basin_0.qout']

    assert nts.qout_files_by_point(files) == ({
        'Outlet': '/out/hyd/salas_Outlet.qout', '1148': '/out/hyd/salas_1148.qout', '0': '/out/hyd/small_basin_0.qout'
    }, [])


@pytest.mark.parametrize('relative_path, rows, columns', [
    ('datasets/voronoi/salas0.pixel', None, 49),
    ('czml_converters/simple_files/simple.pixel', 3, 7),
])
def test_read_node_file_reads_the_pixel_fixtures(relative_path, rows, columns):
    frame = nts.read_node_file(FILES / relative_path)

    assert frame.shape[1] == columns and (rows is None or len(frame) == rows)
    assert frame['Time_hr'].is_monotonic_increasing


def test_qout_files_by_point_uses_the_first_file_by_name_for_a_point_named_twice(caplog):
    """Output of two runs in one folder: the same file is used every time, and the other one is logged."""
    files = ['/out/hyd/smallbasin_Outlet.qout', '/out/hyd/examplebasin_Outlet.qout', '/out/hyd/smallbasin_7.qout']

    by_point, _ = nts.qout_files_by_point(files)

    assert by_point == {'Outlet': '/out/hyd/examplebasin_Outlet.qout', '7': '/out/hyd/smallbasin_7.qout'}
    assert 'smallbasin_Outlet.qout is for the same point as examplebasin_Outlet.qout' in caplog.text


@pytest.mark.parametrize('name', ['salas.qout', 'salas_final.qout'])
def test_qout_point_names_a_file_whose_name_gives_no_node(name):
    with pytest.raises(ValueError, match=f'Could not tell the node of {name}'):
        nts.qout_point(f'/out/hyd/{name}')


def test_read_basin_file_pairs_units_by_position(tmp_path):
    """A blank unit cell does not move the units after it onto the wrong column."""
    text = 'Time\tSrf\tFState\tMAP\t\nhr\tm3/s\t\tmm/hr\t\n1.0\t0.25\t0\t2.5\n'

    _, units = nts.read_basin_file(_write(tmp_path / 'salas0240_00.mrf', text))

    assert units == {'Time': 'hr', 'Srf': 'm3/s', 'FState': None, 'MAP': 'mm/hr'}


def test_pixel_files_by_node_uses_the_first_file_by_name_for_a_node_named_twice(tmp_path, caplog):
    first = _write(tmp_path / 'examplebasin1656.pixel', PLAIN_PIXEL)
    second = _write(tmp_path / 'smallbasin1656.pixel', PLAIN_PIXEL)

    assert nts.pixel_files_by_node([second, first]) == ({1656: first}, [])
    assert 'smallbasin1656.pixel is for the same node as examplebasin1656.pixel' in caplog.text


# --- read_basin_series: the rows of the run -------------------------------------------------------------------------

def _basin_text(rows):
    return 'Time\tSrf\tMSM\t\nhr\tm3/s\t[]\t\n' + ''.join(f'{t}\t{srf}\t{msm}\n' for t, srf, msm in rows)


def test_basin_run_hours_reads_the_run_length_from_the_file_name():
    assert nts.basin_run_hours('/files/hyd/salas0240_00.mrf') == 240
    assert nts.basin_run_hours('cedar_flats0012_30.rft') == 12.5
    assert nts.basin_run_hours('basin.mrf') is None


def test_basin_run_hours_reads_a_run_longer_than_9999_hours():
    # tRIBS writes five digits of hours for a run of 10,000 hours or more
    assert nts.basin_run_hours('cedar_flats25248_00.mrf') == 25248
    assert nts.basin_run_hours('/files/hyd/salas10000_30.rft') == 10000.5


def test_read_basin_series_keeps_the_rows_of_a_run_longer_than_9999_hours(tmp_path):
    text = _basin_text([(9999.0, 0.2, 0.4), (10000.0, 0.1, 0.4), (10001.0, 0.05, 9999.99)])

    frame, _ = nts.read_basin_series(_write(tmp_path / 'basin10000_00.mrf', text))

    assert frame['Time'].tolist() == [9999.0, 10000.0]


def test_read_basin_series_takes_the_run_length_it_is_given_over_the_file_name(tmp_path):
    # A base name ending in a digit: the name reads as a 20,003 hour run, but the run (RUNTIME) was 3 hours
    text = _basin_text([(1.0, 0.2, 0.4), (2.0, 0.1, 0.4), (3.0, 0.05, 0.4), (4.0, 0.01, 9999.99)])
    path = _write(tmp_path / 'basin20003_00.mrf', text)

    assert nts.read_basin_series(path)[0]['Time'].tolist() == [1.0, 2.0, 3.0, 4.0]
    assert nts.read_basin_series(path, run_hours=3)[0]['Time'].tolist() == [1.0, 2.0, 3.0]


def test_read_basin_series_leaves_out_the_rows_written_after_the_run(tmp_path):
    # as tRIBS ends a 3 hour run: a fading value and a filler value in the extra rows, not only zeros
    text = _basin_text([(1.0, 0.2, 0.4), (2.0, 0.1, 0.4), (3.0, 0.05, 0.4), (4.0, 0.01, 9999.99), (5.0, 0.0, 9999.99)])

    frame, units = nts.read_basin_series(_write(tmp_path / 'salas0003_00.mrf', text))

    assert frame['Time'].tolist() == [1.0, 2.0, 3.0]
    assert frame['MSM'].max() == 0.4
    assert units == {'Time': 'hr', 'Srf': 'm3/s', 'MSM': None}


def test_read_basin_series_drops_the_all_zero_tail_of_an_mrf_file_whatever_its_name(tmp_path):
    text = _basin_text([(1.0, 0.0, 0.4), (2.0, 0.0, 0.0), (3.0, 2.5, 0.0), (4.0, 0.0, 0.0), (5.0, 0.0, 0.0)])

    frame, _ = nts.read_basin_series(_write(tmp_path / 'basin.mrf', text))

    # the zero row at hour 2 is inside the run and stays
    assert frame['Time'].tolist() == [1.0, 2.0, 3.0]


def test_read_basin_series_keeps_the_zero_rows_of_an_rft_file_and_a_file_of_only_zeros(tmp_path):
    zeros_at_the_end = _basin_text([(1.0, 0.3, 0.0), (2.0, 0.0, 0.0)])
    only_zeros = _basin_text([(1.0, 0.0, 0.0), (2.0, 0.0, 0.0)])

    rft, _ = nts.read_basin_series(_write(tmp_path / 'salas0002_00.rft', zeros_at_the_end))
    mrf, _ = nts.read_basin_series(_write(tmp_path / 'salas0002_00.mrf', only_zeros))

    assert rft['Time'].tolist() == [1.0, 2.0]  # runoff types can all be zero in a dry spell
    assert mrf['Time'].tolist() == [1.0, 2.0]


def test_read_basin_series_names_a_file_with_no_rows_within_its_run(tmp_path):
    text = _basin_text([(5.0, 0.2, 0.4)])

    with pytest.raises(ValueError, match='salas0003_00.mrf has no rows within its run of 3.0 hours'):
        nts.read_basin_series(_write(tmp_path / 'salas0003_00.mrf', text))


WELL_FORMED = [
    ('a.pixel', 1, NUMBERED_PIXEL),
    ('a_Outlet.qout', 1, QOUT),
    ('a0002_00.mrf', 2, MRF),
    ('tabs0002_00.mrf', 2, 'Time\tSrf\t\nhr\tm3/s\t\n1.0\t0.25\t\n2.0\t0.50\t\n'),
    ('windows.pixel', 1, 'NodeID Time_hr\r\n7 1.0\r\n7 2.0\r\n'),
    ('blanks.pixel', 1, 'NodeID Time_hr\n\n7 1.0\n   \n7 2.0\n\n'),
    # The values of the third column are one unit in the last place off with the default converter of pandas
    # before 3.1
    ('digits.pixel', 1, 'NodeID Time_hr Nwt_mm\n7 0.30000000000000004 456.09496374389732\n'
     '7 1.7976931348623157e+308 66177372662379442e-3\n'),
]
WELL_FORMED_IDS = ['pixel', 'qout', 'mrf', 'trailing tabs', 'windows line ends', 'blank lines', 'all the digits']
NAN_AND_INF = ('nan.pixel', 1, 'NodeID Time_hr\n7 nan\n7 inf\n')


def _columns_of(text):
    """A name for each value of the last data row."""
    return [f'c{i}' for i in range(len(text.split()) and len(text.strip().splitlines()[-1].split()))]


@pytest.mark.parametrize('name, header_lines, text', WELL_FORMED + [NAN_AND_INF], ids=WELL_FORMED_IDS + ['nan and inf'])
def test_read_rows_reads_what_the_line_by_line_reader_reads(tmp_path, name, header_lines, text):
    """The fast read is a shortcut for the line by line reader: same rows, same values, same types."""
    path = _write(tmp_path / name, text)
    columns = _columns_of(text)

    frame = nts._read_rows(path, header_lines, columns)

    pd.testing.assert_frame_equal(frame, nts._read_rows_by_line(path, header_lines, columns), check_exact=True)


@pytest.mark.parametrize('name, header_lines, text', WELL_FORMED, ids=WELL_FORMED_IDS)
def test_read_rows_reads_a_well_formed_file_without_going_line_by_line(tmp_path, monkeypatch, name, header_lines, text):
    """What makes a long file quick to read: the layouts tRIBS writes must not end up in the line by line reader."""
    path = _write(tmp_path / name, text)

    def no_line_by_line(*args):
        raise AssertionError('read line by line')

    monkeypatch.setattr(nts, '_read_rows_by_line', no_line_by_line)

    assert len(nts._read_rows(path, header_lines, _columns_of(text))) == 2


@pytest.mark.parametrize('text, message', [
    ('NodeID Time_hr Nwt_mm\n1 1.0 2.0\n1 2.0\n', 'Line 3 of bad.pixel has 2 values for 3 columns'),
    ('NodeID Time_hr Nwt_mm\n1 1.0 2.0\n1 2.0 3.0 4.0\n', 'Line 3 of bad.pixel has 4 values for 3 columns'),
    ('NodeID Time_hr Nwt_mm\n1 1.0 2.0 3.0\n1 2.0 3.0 4.0\n', 'Line 2 of bad.pixel has 4 values for 3 columns'),
    ('NodeID Time_hr Nwt_mm\n1 1.0 "2.0"\n', 'Line 2 of bad.pixel holds a value that is not a number'),
    ('NodeID Time_hr Nwt_mm\n\n\n', 'bad.pixel has no data rows'),
], ids=['short later row', 'long later row', 'every row long', 'quoted value', 'only blank lines'])
def test_read_node_file_names_the_line_the_fast_read_gives_up_on(tmp_path, text, message):
    with pytest.raises(ValueError, match=message):
        nts.read_node_file(_write(tmp_path / 'bad.pixel', text))


def test_read_node_file_names_the_line_of_a_byte_that_is_not_utf_8(tmp_path):
    path = tmp_path / 'bad.pixel'
    path.write_bytes(b'NodeID Time_hr Nwt_mm\n1 1.0 2.0\n1 2.0 \xb03.0\n')

    with pytest.raises(ValueError, match='Line 3 of bad.pixel holds a value that is not a number'):
        nts.read_node_file(str(path))


def test_read_node_file_reads_a_header_with_a_byte_that_is_not_utf_8(tmp_path):
    path = tmp_path / 'a.pixel'
    path.write_bytes(b'NodeID Time_hr Tsoil_\xb0C\n1 1.0 2.5\n')

    frame = nts.read_node_file(str(path))

    assert frame.to_numpy().tolist() == [[1.0, 1.0, 2.5]]


def test_read_basin_file_counts_a_blank_units_line_as_the_units_line(tmp_path):
    frame, units = nts.read_basin_file(_write(tmp_path / 'a0002_00.mrf', 'Time\tSrf\n\n1.0\t0.25\n2.0\t0.50\n'))

    assert frame['Time'].tolist() == [1.0, 2.0]
    assert units == {'Time': None, 'Srf': None}
