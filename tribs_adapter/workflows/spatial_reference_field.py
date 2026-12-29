"""
A coordinate system field for workflow forms: a searchable select, like the one in the project's upload dialogs.

A workflow form is a ``param.Parameterized`` class that atcore turns into a Django form, one widget per param type
(``tethysext.atcore.forms.widgets.param_widgets.widget_map``). Importing this module adds the ``SpatialReference``
type to that map. The select searches the app's spatial reference endpoint (atcore's
``atcore_query_spatial_reference``) by name or EPSG code and holds the EPSG code chosen, as text.
"""
import json
import logging

import param
from django import forms
from django.core.exceptions import ImproperlyConfigured
from django.urls import NoReverseMatch, reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from pyproj import CRS

log = logging.getLogger(f'tethys.{__name__}')

QUERY_URL_NAME = 'atcore_query_spatial_reference'
DEFAULT_APP_NAMESPACE = 'tribs'

# Starts the select once the page's jQuery is there, loading select2 first when the page does not have it.
_SCRIPT = """
<script>
(function () {
  var options = %s;
  function start() {
    var $select = window.jQuery(document.getElementById(options.id));
    $select.select2({
      ajax: {
        url: options.url,
        delay: 500,
        data: function (params) { return {q: params.term}; },
        processResults: function (data) { return {results: data.results}; }
      },
      minimumInputLength: 2,
      placeholder: options.placeholder,
      allowClear: true,
      width: '100%%',
      dropdownParent: $select.parent()
    });
  }
  function load() {
    if (window.jQuery.fn.select2) { start(); return; }
    var css = document.createElement('link');
    css.rel = 'stylesheet';
    css.href = options.css;
    document.head.appendChild(css);
    var js = document.createElement('script');
    js.src = options.js;
    js.onload = start;
    document.head.appendChild(js);
  }
  if (document.readyState === 'complete') { load(); } else { window.addEventListener('load', load); }
})();
</script>
"""


class SpatialReference(param.String):
    """A coordinate system, chosen with the searchable select. Its value is the EPSG code as text, '' when not set."""


def spatial_reference_label(code) -> str:
    """The text shown for a chosen coordinate system: its name and code, or only the code when it is not known."""
    try:
        return f'{CRS.from_epsg(int(code)).name} ({int(code)})'
    except Exception:  # pyproj raises CRSError; a code that is not a number raises ValueError or TypeError
        return f'EPSG:{code}'


class SpatialReferenceSelect(forms.Widget):
    """A select that searches the spatial reference endpoint and holds the EPSG code chosen."""
    def __init__(self, query_url='', select2_js='', select2_css='', placeholder='Search by name or EPSG code',
                 attrs=None):
        """
        Args:
            query_url: The URL of the spatial reference query endpoint.
            select2_js: The URL of the select2 script, loaded when the page does not have select2.
            select2_css: The URL of the select2 stylesheet.
            placeholder: The text shown when nothing is chosen.
            attrs: HTML attributes for the select.
        """
        super().__init__(attrs)
        self.query_url = query_url
        self.select2_js = select2_js
        self.select2_css = select2_css
        self.placeholder = placeholder

    def render(self, name, value, attrs=None, renderer=None):
        attrs = self.build_attrs(self.attrs, attrs)
        select_id = attrs.get('id') or f'id_{name}'
        disabled = bool(attrs.get('disabled'))
        option = ''
        if value not in (None, ''):
            option = format_html('<option value="{}" selected>{}</option>', value, spatial_reference_label(value))
        select = format_html(
            '<select name="{}" id="{}" class="form-select spatial-reference-select"{}{}{}>{}</select>',
            name,
            select_id,
            mark_safe(' required') if self.is_required else '',
            mark_safe(' disabled') if disabled else '',
            format_html(' title="{}"', attrs['title']) if attrs.get('title') else '',
            option,
        )
        options = {
            'id': select_id,
            'url': self.query_url,
            'js': self.select2_js,
            'css': self.select2_css,
            'placeholder': self.placeholder,
        }
        # "</" cannot end the script early: json.dumps leaves "/" alone, so it is escaped here
        script = _SCRIPT % json.dumps(options).replace('</', '<\\/')
        return mark_safe(select + script)


def spatial_reference_query_url(request=None) -> str:
    """The URL of the app's spatial reference query endpoint, '' when it cannot be found."""
    namespaces = []
    resolver_match = getattr(request, 'resolver_match', None)
    if resolver_match is not None and resolver_match.namespace:
        namespaces.append(resolver_match.namespace)
    namespaces.append(DEFAULT_APP_NAMESPACE)
    for namespace in namespaces:
        try:
            return reverse(f'{namespace}:{QUERY_URL_NAME}')
        except NoReverseMatch:
            continue
    log.warning('The spatial reference query endpoint was not found; the coordinate system search will not work.')
    return ''


def select2_urls() -> tuple[str, str]:
    """The URLs of the select2 script and stylesheet the portal serves."""
    from tethys_portal.dependencies import vendor_static_dependencies
    select2 = vendor_static_dependencies['select2']
    return select2.js_url, select2.css_url


def spatial_reference_form_field(parameterized_obj, p, name) -> forms.CharField:
    """The Django form field for a ``SpatialReference`` parameter (see ``widget_map``)."""
    select2_js, select2_css = select2_urls()
    widget = SpatialReferenceSelect(
        query_url=spatial_reference_query_url(getattr(parameterized_obj, '_request', None)),
        select2_js=select2_js,
        select2_css=select2_css,
    )
    return forms.CharField(
        initial=parameterized_obj.param.inspect_value(name) or p.default,
        required=not p.allow_None,
        help_text=p.doc or '',
        widget=widget,
    )


def register(widget_map: dict | None = None) -> bool:
    """Add the ``SpatialReference`` type to atcore's map of param types to form fields.

    Args:
        widget_map: The map to add it to. Defaults to atcore's own.

    Returns:
        False when atcore's map cannot be loaded because Django is not set up, as in a script that only reads
        this module's types. No form is built there, so nothing is missing.
    """
    if widget_map is None:
        try:
            from tethysext.atcore.forms.widgets.param_widgets import widget_map
        except ImproperlyConfigured:
            log.debug('Django is not set up: the SpatialReference form field is not registered.')
            return False
    widget_map[SpatialReference] = spatial_reference_form_field
    return True


register()
