"""The coordinate system Prepare Met writes its station coordinates in."""
from pyproj import CRS, Transformer
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform

GEOGRAPHIC_EPSG = 4326  # The watershed drawn or imported on the map is in WGS 84 longitude and latitude


def station_epsg(entered) -> int:
    """The EPSG code for the station coordinates, from the coordinate system chosen on the form.

    NLDAS stations come in longitude and latitude. tRIBS weights stations by distance to the mesh nodes, so the
    station coordinates must be in the coordinate system of the mesh.

    Args:
        entered: The EPSG code chosen on the form, as text or a number.

    Raises:
        ValueError: When no coordinate system was chosen, or the one chosen is not a known, projected one.
    """
    if entered in (None, '', 0, '0'):
        raise ValueError('Choose the station coordinate system: the coordinate system of the tRIBS mesh.')
    try:
        entered = int(entered)
    except (TypeError, ValueError):
        raise ValueError(f'EPSG code {entered!r} is not a number.') from None

    try:
        crs = CRS.from_epsg(entered)
    except Exception as e:
        raise ValueError(f'EPSG:{entered} is not a known coordinate system.') from e
    if not crs.is_projected:
        raise ValueError(
            f'EPSG:{entered} ({crs.name}) is not a projected coordinate system. Choose the coordinate system of '
            f'the tRIBS mesh.'
        )
    return entered


def project_watershed(watershed: BaseGeometry, epsg: int) -> BaseGeometry:
    """The watershed, from WGS 84 longitude and latitude, in the given coordinate system."""
    transformer = Transformer.from_crs(GEOGRAPHIC_EPSG, epsg, always_xy=True)
    return transform(transformer.transform, watershed)
