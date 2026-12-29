"""The coordinate system Prepare Met writes its station coordinates in."""
from pyproj import CRS, Transformer
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform

GEOGRAPHIC_EPSG = 4326  # The watershed drawn or imported on the map is in WGS 84 longitude and latitude


def utm_epsg(lon: float, lat: float) -> int:
    """The EPSG code of the WGS 84 UTM zone a point is in."""
    zone = min(int((lon + 180) // 6) + 1, 60)
    return (32600 if lat >= 0 else 32700) + zone


def station_epsg(watershed: BaseGeometry, entered_epsg: int | None = None) -> int:
    """The EPSG code for the station coordinates: the one entered, or the UTM zone of the watershed.

    Args:
        watershed: The watershed, in WGS 84 longitude and latitude.
        entered_epsg: The code entered on the form; 0 or None when left to the default.

    Raises:
        ValueError: When the code entered is not a projected coordinate system. tRIBS weights stations by distance
            to the mesh nodes, so the coordinates must be in the units of the mesh.
    """
    try:
        entered_epsg = int(entered_epsg or 0)
    except (TypeError, ValueError):
        raise ValueError(f'EPSG code {entered_epsg!r} is not a number.') from None
    if not entered_epsg:
        centroid = watershed.centroid
        return utm_epsg(centroid.x, centroid.y)

    try:
        crs = CRS.from_epsg(entered_epsg)
    except Exception as e:
        raise ValueError(f'EPSG:{entered_epsg} is not a known coordinate system.') from e
    if not crs.is_projected:
        raise ValueError(
            f'EPSG:{entered_epsg} ({crs.name}) is not a projected coordinate system. Enter the EPSG code of the '
            f'mesh, or 0 to use the UTM zone of the watershed.'
        )
    return entered_epsg


def project_watershed(watershed: BaseGeometry, epsg: int) -> BaseGeometry:
    """The watershed, from WGS 84 longitude and latitude, in the given coordinate system."""
    transformer = Transformer.from_crs(GEOGRAPHIC_EPSG, epsg, always_xy=True)
    return transform(transformer.transform, watershed)
