import os
from types import SimpleNamespace

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import Polygon, box

from tribs_adapter.common.dataset_types import DatasetTypes
from tribs_adapter.workflows.prepare_land_cover.helpers import (
    LDT_COLUMNS, build_ldt_dataframe, describe_class_numbers, extract_valid_class_ids,
    get_input_file_path_from_dataset, renumber_land_use_classes, validate_raster_covers_geometry,
    write_numpy_array_to_asc_file, write_numpy_array_to_geotiff_file, write_numpy_array_to_raster_file
)


def fake_dataset(dataset_type, files, path='/data/collection'):
    return SimpleNamespace(
        dataset_type=dataset_type,
        file_collection_client=SimpleNamespace(path=path, files=files),
    )


# 10x10 raster with 1x1 pixels covering (0, 0) to (10, 10)
BOUNDS = (0.0, 0.0, 10.0, 10.0)
TRANSFORM = from_origin(0, 10, 1, 1)
NODATA = -9999


def test_extract_valid_class_ids():
    array = np.array([
        [3, 1, NODATA],
        [2, 1, 3],
    ])

    class_ids = extract_valid_class_ids(array, nodata=NODATA)

    assert class_ids.tolist() == [1, 2, 3]


def test_extract_valid_class_ids_no_nodata_value():
    array = np.array([
        [5, 5],
        [7, 6],
    ])

    class_ids = extract_valid_class_ids(array, nodata=None)

    assert class_ids.tolist() == [5, 6, 7]


def test_extract_valid_class_ids_all_nodata():
    array = np.full((3, 3), NODATA)

    with pytest.raises(ValueError, match='no valid data'):
        extract_valid_class_ids(array, nodata=NODATA)


@pytest.mark.parametrize('bad_value', [0, -5])
def test_extract_valid_class_ids_invalid_classes(bad_value):
    array = np.array([
        [1, 2],
        [bad_value, 3],
    ])

    with pytest.raises(ValueError, match='invalid classes'):
        extract_valid_class_ids(array, nodata=NODATA)
        print("This test should have raised a ValueError for invalid classes, but it did not.")


def test_validate_raster_covers_geometry():
    array = np.ones((10, 10))
    geom = box(2, 2, 8, 8)

    validate_raster_covers_geometry(array, BOUNDS, TRANSFORM, NODATA, geom)


def test_validate_raster_covers_geometry_empty_geometry():
    array = np.ones((10, 10))

    with pytest.raises(ValueError, match='no geometries'):
        validate_raster_covers_geometry(array, BOUNDS, TRANSFORM, NODATA, Polygon())


def test_validate_raster_covers_geometry_outside_extent():
    array = np.ones((10, 10))
    geom = box(5, 5, 12, 12)  # sticks out past the raster's right/top edge

    with pytest.raises(ValueError, match='does not cover'):
        validate_raster_covers_geometry(array, BOUNDS, TRANSFORM, NODATA, geom)


def test_validate_raster_covers_geometry_nodata_hole_inside():
    array = np.ones((10, 10))
    array[5, 5] = NODATA  # pixel center (5.5, 4.5) is inside the boundary
    geom = box(2, 2, 8, 8)

    with pytest.raises(ValueError, match='nodata gaps'):
        validate_raster_covers_geometry(array, BOUNDS, TRANSFORM, NODATA, geom)


def test_validate_raster_covers_geometry_nodata_hole_outside():
    array = np.ones((10, 10))
    array[0, 0] = NODATA  # pixel center (0.5, 9.5) is outside the boundary
    geom = box(2, 2, 8, 8)

    validate_raster_covers_geometry(array, BOUNDS, TRANSFORM, NODATA, geom)


def test_validate_raster_covers_geometry_no_nodata_value():
    array = np.full((10, 10), NODATA)  # not treated as holes when the raster has no nodata value
    geom = box(2, 2, 8, 8)

    validate_raster_covers_geometry(array, BOUNDS, TRANSFORM, None, geom)


# The LandFire classes of the Cedar Flats CF1 watershed
LANDFIRE_IDS = [7024, 7025, 7104, 7116, 7121, 7256]


def test_renumber_land_use_classes():
    array = np.array([
        [7024, 7025, NODATA],
        [7256, 7104, 7024],
    ], dtype='int32')

    renumbered = renumber_land_use_classes(array, LANDFIRE_IDS, nodata=NODATA)

    assert renumbered.tolist() == [
        [1, 2, NODATA],
        [6, 3, 1],
    ]
    assert renumbered.dtype == array.dtype
    assert array[0, 0] == 7024  # the input is not changed


def test_renumber_land_use_classes_follows_table_row_order():
    """A source id that is also a row number of another class is not renumbered twice."""
    array = np.array([[2, 1, 3]], dtype='int32')

    renumbered = renumber_land_use_classes(array, [3, 1, 2])

    assert renumbered.tolist() == [[3, 2, 1]]


def test_renumber_land_use_classes_nodata_equal_to_a_row_number():
    array = np.array([[0, 7024, 7025]], dtype='int32')

    renumbered = renumber_land_use_classes(array, [7024, 7025], nodata=0)

    assert renumbered.tolist() == [[0, 1, 2]]


def test_renumber_land_use_classes_nodata_is_a_class_number():
    array = np.array([[2, 7024, 7025]], dtype='int32')

    with pytest.raises(ValueError, match='nodata value 2 is also one of the class numbers 1 to 2'):
        renumber_land_use_classes(array, [7024, 7025], nodata=2)


def test_renumber_land_use_classes_class_without_row():
    array = np.array([[7024, 7999, 7025]], dtype='int32')

    with pytest.raises(ValueError, match=r'no row in the land use table: \[7999\]'):
        renumber_land_use_classes(array, [7024, 7025], nodata=NODATA)


def test_renumber_land_use_classes_duplicate_rows():
    with pytest.raises(ValueError, match='more than one row'):
        renumber_land_use_classes(np.array([[7024]], dtype='int32'), [7024, 7024])


def test_describe_class_numbers():
    assert describe_class_numbers([7024, 7025, 7104]) == '1 = 7024, 2 = 7025, 3 = 7104'


def test_build_ldt_dataframe():
    land_use_params = {
        'ID': [1, 2, 3],
        'Albedo (Al)': [0.1, 0.2, 0.3],
        'Leaf Area Index (LAI)': [1.0, 2.0, 3.0],
        'Not a real parameter': [9, 9, 9],
    }

    df = build_ldt_dataframe(land_use_params)

    assert list(df.columns) == LDT_COLUMNS
    assert len(df) == 3
    assert df['ID'].tolist() == [1, 2, 3]
    assert df['Al'].tolist() == [0.1, 0.2, 0.3]
    assert df['LAI'].tolist() == [1.0, 2.0, 3.0]


def test_build_ldt_dataframe_missing_params_filled_with_nodata():
    df = build_ldt_dataframe({'ID': [1, 2]})

    assert df['ID'].tolist() == [1, 2]
    unmapped = [col for col in LDT_COLUMNS if col != 'ID']
    for col in unmapped:
        assert (df[col] == -9999).all()


@pytest.mark.parametrize(
    'dataset_type,files,expected', [
        (DatasetTypes.RASTER_DISC_ASCII, ['dem.prj', 'dem.asc'], 'dem.asc'),
        (DatasetTypes.RASTER_DISC_GEOTIFF, ['lu.tif'], 'lu.tif'),
        (DatasetTypes.RASTER_DISC_GEOTIFF, ['lu.tiff'], 'lu.tiff'),
        (DatasetTypes.FEATURES_SHAPEFILE, ['wb.dbf', 'wb.prj', 'wb.shp', 'wb.shx'], 'wb.shp'),
    ]
)
def test_get_input_file_path_from_dataset(dataset_type, files, expected):
    dataset = fake_dataset(dataset_type, files)

    path = get_input_file_path_from_dataset(dataset)

    assert path == os.path.join('/data/collection', expected)


def test_get_input_file_path_from_dataset_skips_files_without_extension():
    dataset = fake_dataset(DatasetTypes.RASTER_DISC_ASCII, ['README', 'dem.asc'])

    path = get_input_file_path_from_dataset(dataset)

    assert path == os.path.join('/data/collection', 'dem.asc')


def test_get_input_file_path_from_dataset_unsupported_type():
    dataset = fake_dataset(DatasetTypes.TRIBS_POINTS, ['mesh.points'])

    with pytest.raises(ValueError, match='Unsupported dataset type'):
        get_input_file_path_from_dataset(dataset)


def test_get_input_file_path_from_dataset_no_matching_file():
    dataset = fake_dataset(DatasetTypes.FEATURES_SHAPEFILE, ['wb.dbf', 'wb.prj'])

    with pytest.raises(FileNotFoundError, match='No file with extensions'):
        get_input_file_path_from_dataset(dataset)


@pytest.mark.parametrize(
    'type,expected_driver', [
        ('asc', 'AAIGrid'),
        ('tif', 'GTiff'),
    ]
)
def test_write_numpy_array_to_raster_file_driver(tmp_path, type, expected_driver):
    path = str(tmp_path / f'raster.{type}')
    array = np.array([[1, 2], [3, 4]], dtype='int32')

    write_numpy_array_to_raster_file(
        type, path, array, crs='EPSG:32612', transform=from_origin(0, 2, 1, 1), precision=0
    )

    with rasterio.open(path) as src:
        assert src.driver == expected_driver


def test_write_numpy_array_to_asc_file(tmp_path):
    path = str(tmp_path / 'lu.asc')
    array = np.array([
        [1, 2],
        [3, NODATA],
    ], dtype='int32')
    transform = from_origin(0, 2, 1, 1)

    write_numpy_array_to_asc_file(path, array, crs='EPSG:32612', transform=transform, precision=0)

    with rasterio.open(path) as src:
        assert src.driver == 'AAIGrid'
        assert src.nodata == NODATA  # default nodata
        assert src.transform == transform
        assert src.crs.to_epsg() == 32612
        assert src.read(1).tolist() == array.tolist()


def test_write_numpy_array_to_geotiff_file(tmp_path):
    path = str(tmp_path / 'dem.tif')
    array = np.array([
        [1.5, 2.25],
        [3.0, -1.0],
    ], dtype='float32')
    transform = from_origin(100, 200, 10, 10)

    write_numpy_array_to_geotiff_file(path, array, crs='EPSG:4326', transform=transform, precision=2, nodata=-1.0)

    with rasterio.open(path) as src:
        assert src.driver == 'GTiff'
        assert src.nodata == -1.0  # custom nodata
        assert src.transform == transform
        assert src.crs.to_epsg() == 4326
        assert src.read(1).tolist() == array.tolist()
