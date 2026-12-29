import param
import pytest
from django import forms

from tribs_adapter.workflows import spatial_reference_field
from tribs_adapter.workflows.prepare_met_forcings.nldas_timestep_options import NldasTimestepOptions
from tribs_adapter.workflows.spatial_reference_field import (
    SpatialReference, SpatialReferenceSelect, register, spatial_reference_form_field, spatial_reference_label,
    spatial_reference_query_url
)


class _Options(param.Parameterized):
    crs = SpatialReference(label='Coordinate system', doc='Why this is asked.', default='')


@pytest.mark.parametrize(
    'code, expected', [
        pytest.param('32612', 'WGS 84 / UTM zone 12N (32612)', id='known code as text'),
        pytest.param(26912, 'NAD83 / UTM zone 12N (26912)', id='known code as a number'),
        pytest.param('999999', 'EPSG:999999', id='unknown code'),
        pytest.param('utm', 'EPSG:utm', id='not a number'),
    ]
)
def test_spatial_reference_label(code, expected):
    assert spatial_reference_label(code) == expected


def test_select_renders_the_chosen_crs_and_the_search_url():
    widget = SpatialReferenceSelect(query_url='/apps/tribs/rest/spatial-reference/query/', select2_js='/s2.js')
    widget.is_required = True

    html = widget.render('param-form-crs', '32612', attrs={'id': 'id_crs'})

    assert '<select name="param-form-crs" id="id_crs" class="form-select spatial-reference-select" required>' in html
    assert '<option value="32612" selected>WGS 84 / UTM zone 12N (32612)</option>' in html
    assert '"url": "/apps/tribs/rest/spatial-reference/query/"' in html
    assert '"js": "/s2.js"' in html


def test_select_with_nothing_chosen_has_no_option():
    html = SpatialReferenceSelect().render('crs', '', attrs={'id': 'id_crs'})

    assert '<option' not in html
    assert 'required' not in html.split('<script>')[0]


def test_select_is_disabled_on_a_read_only_form():
    html = SpatialReferenceSelect().render('crs', '32612', attrs={'id': 'id_crs', 'disabled': True, 'title': 'Help'})

    assert ' disabled title="Help">' in html


def test_select_escapes_the_value_and_keeps_the_script_closed():
    widget = SpatialReferenceSelect(query_url='</script><b>')

    html = widget.render('crs', '"><b>', attrs={'id': 'id_crs'})

    assert '"><b>' not in html.split('<script>')[0]
    assert html.count('</script>') == 1


def test_form_field_shows_the_reason_and_the_saved_value(monkeypatch):
    monkeypatch.setattr(spatial_reference_field, 'select2_urls', lambda: ('/s2.js', '/s2.css'))
    monkeypatch.setattr(spatial_reference_field, 'spatial_reference_query_url', lambda request=None: '/query/')
    options = _Options(crs='32612')

    field = spatial_reference_form_field(options, options.param.crs, 'crs')

    assert isinstance(field, forms.CharField)
    assert field.required
    assert field.initial == '32612'
    assert field.help_text == 'Why this is asked.'
    assert field.widget.query_url == '/query/'
    assert (field.widget.select2_js, field.widget.select2_css) == ('/s2.js', '/s2.css')


def test_register_adds_the_field_to_the_widget_map():
    widget_map = {}

    assert register(widget_map) is True
    assert widget_map[SpatialReference] is spatial_reference_form_field


def test_query_url_is_empty_when_the_endpoint_cannot_be_found(monkeypatch):
    def no_match(name):
        raise spatial_reference_field.NoReverseMatch(name)

    monkeypatch.setattr(spatial_reference_field, 'reverse', no_match)

    assert spatial_reference_query_url() == ''


def test_query_url_uses_the_namespace_of_the_request(monkeypatch):
    class _Match:
        namespace = 'apps:tribs'

    class _Request:
        resolver_match = _Match()

    monkeypatch.setattr(spatial_reference_field, 'reverse', lambda name: f'/url-of/{name}')

    assert spatial_reference_query_url(_Request()) == '/url-of/apps:tribs:atcore_query_spatial_reference'


def test_prepare_met_asks_for_the_station_coordinate_system():
    options = NldasTimestepOptions()

    station_crs = options.param.station_crs
    assert isinstance(station_crs, SpatialReference)
    assert station_crs.default == ''
    assert 'longitude and latitude' in station_crs.doc
    assert 'station_epsg' not in options.param
