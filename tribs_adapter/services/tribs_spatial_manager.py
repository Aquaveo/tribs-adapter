"""
********************************************************************************
* Name: tribs_spatial_manager
* Author: glarsen
* Created On: December, 2023
* Copyright: (c) Aquaveo 2023
********************************************************************************
"""
import datetime
import glob
import json
import logging
import mimetypes
import numpy as np
import os
import rasterio
from rasterio import shutil as rio_shutil
import pandas as pd
from pyproj import Transformer
import re
import requests
import tempfile
import zipfile
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from tethysext.atcore.services.base_spatial_manager import reload_config
from tethysext.atcore.services.color_ramps import COLOR_RAMPS
from tethysext.atcore.services.resource_spatial_manager import ResourceSpatialManager

from tribs_adapter.common.dataset_types import DatasetTypes, CompoundDatasetTypes, \
    GltfOutputDatasetTypes, SdfDatasetTypes, WMSDatasetTypes, NoEnvStrDatasetTypes
from tribs_adapter.common.czml_converters import get_extents, get_nodes, generate_czml_for_sdf_station, \
    point_entity, polygon_entity, reproject, write_geometry_czml, write_value_layer
from tribs_adapter.common.node_timeseries import BASIN_TIME_COLUMN, NODE_ID_COLUMN, NODE_TIME_COLUMN, OUTLET, \
    pixel_files_by_node, qout_files_by_point, read_basin_series, read_node_file
from tribs_adapter.common.output_variables import (
    derived_terms, derived_variables, describe as describe_variable, kind_for_dataset_type, scale_range,
    split_unit_suffix, visible_variables
)
from tribs_adapter.io.tribs_mesh import tRIBSMeshViz, parse_output_file_name

log = logging.getLogger(__name__)

# Files beside a raster in a dataset's file collection that are never raster data: the collection's own metadata, a
# projection file, XML metadata (GDAL's statistics in .aux.xml, ArcGIS's .xml), GDAL's overviews (.ovr) and world
# files (.tfw, .tifw).
NON_RASTER_SUFFIXES = ('.json', '.prj', '.xml', '.ovr', '.tfw', '.tifw')


def is_raster_data_file(name):
    """Whether the file ``name`` (a name or a path) may be raster data: not metadata or a sidecar file."""
    return not name.lower().endswith(NON_RASTER_SUFFIXES)


def raster_data_files(names):
    """The names among ``names`` that are raster data, not metadata or sidecar files (see NON_RASTER_SUFFIXES)."""
    return sorted(name for name in names if is_raster_data_file(name))


class TribsSpatialManager(ResourceSpatialManager):
    """
    Managers GeoServer Layers for tRIBS Projects.
    """
    WORKSPACE = 'tribs'
    URI = 'http://portal.aquaveo.com/tribs'
    SLD_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'templates', 'sld_templates')
    # glTF files written by tRIBSMeshViz: binary (.glb, current) and JSON (.gltf, older datasets)
    GLTF_EXTENSIONS = (tRIBSMeshViz.GLB_EXTENSION, tRIBSMeshViz.GLTF_EXTENSION)
    S_RASTER = 'raster'  # built-in style in geoserver
    S_RASTER_CONT = 'raster_continuous'
    S_RASTER_DISC = 'raster_discrete'
    S_FEATURES_SHP = 'features_shapefile'
    S_FEATURES_SHP_LABELS = 'features_shapefile_labels'
    S_NDVI = 'ndvi'
    S_RASTER_RGB = 'raster_rgb'
    S_VT = 'vegetation_types'
    S_PP = 'parallel_partition'
    DATASET_TYPE_TO_STYLE = {
        DatasetTypes.RASTER_CONT_ASCII: S_RASTER_CONT,
        DatasetTypes.RASTER_CONT_GEOTIFF: S_RASTER_CONT,
        DatasetTypes.RASTER_CONT_ASCII_TIMESERIES: S_RASTER_CONT,
        DatasetTypes.RASTER_CONT_GEOTIFF_TIMESERIES: S_RASTER_CONT,
        DatasetTypes.RASTER_DISC_ASCII: S_RASTER_DISC,
        DatasetTypes.RASTER_DISC_GEOTIFF: S_RASTER_DISC,
        DatasetTypes.RASTER_DISC_ASCII_TIMESERIES: S_RASTER_DISC,
        DatasetTypes.RASTER_DISC_GEOTIFF_TIMESERIES: S_RASTER_DISC,
        DatasetTypes.RASTER_RGB_GEOTIFF: S_RASTER_RGB,
        DatasetTypes.TRIBS_METIS: S_PP
    }
    GDF_FILE_TO_STYLE = {
        'AL': S_RASTER_CONT,
        'TF': S_RASTER_CONT,
        'VH': S_RASTER_CONT,
        'SR': S_RASTER_DISC,
        'VF': S_RASTER_CONT,
        'CC': S_RASTER_CONT,
        'DC': S_RASTER_CONT,
        'DE': S_RASTER_CONT,
        'OT': S_RASTER_CONT,
        'LA': S_RASTER_CONT,
        'CS': S_RASTER_CONT,
        'IC': S_RASTER_CONT,
        'KS': S_RASTER_CONT,
        'TR': S_RASTER_CONT,
        'TS': S_RASTER_CONT,
        'PB': S_RASTER_CONT,
        'PI': S_RASTER_CONT,
        'FD': S_RASTER_CONT,
        'PO': S_RASTER_CONT,
        'As': S_RASTER_CONT,
        'Au': S_RASTER_CONT,
        'n': S_RASTER_CONT,
        'ks': S_RASTER_CONT,
        'Cs': S_RASTER_CONT
    }

    # Override parent class GEOSERVER_CLUSTER_PORTS attribute with local environment var
    @staticmethod
    def _parse_cluster_ports(value, default=(8081, 8082, 8083, 8084)):
        """Parse the GEOSERVER_CLUSTER_PORTS environment value (a JSON list of ints, e.g. "[8080]").

        Tolerates a single port ("8080"), ports given as digit strings (["8080"]) and an extra level of quoting
        ('"[8080]"') that some env loaders leave in place. Anything else (not JSON, an empty list, booleans, or values
        that are not ports in 1-65535) falls back to the default ports.
        """
        try:
            ports = json.loads(value)
            if isinstance(ports, str):  # e.g. '"[8080]"' -> '[8080]'
                ports = json.loads(ports)
            if isinstance(ports, int) and not isinstance(ports, bool):  # e.g. '8080' -> [8080]
                ports = [ports]
            if not isinstance(ports, list) or not ports:
                raise ValueError('expected a non-empty list of ports')
            ports = [int(p) if isinstance(p, str) and p.isdigit() else p for p in ports]  # e.g. ["8080"]
            # bool is a subclass of int: JSON true/false must not become ports 1/0
            if not all(isinstance(p, int) and not isinstance(p, bool) and 0 < p < 65536 for p in ports):
                raise ValueError('ports must be integers between 1 and 65535')
        except (json.JSONDecodeError, TypeError, ValueError):
            log.warning(f'Invalid GEOSERVER_CLUSTER_PORTS value {value!r}. Using default ports {list(default)}.')
            return list(default)
        return ports

    GEOSERVER_CLUSTER_PORTS = _parse_cluster_ports(os.environ.get("GEOSERVER_CLUSTER_PORTS"))
    log.debug(f"GEOSERVER_CLUSTER_PORTS set to {GEOSERVER_CLUSTER_PORTS}")

    def __init__(self, geoserver_engine, reload_ports=GEOSERVER_CLUSTER_PORTS):
        """
        Constructor

        Args:
            workspace(str): The workspace to use when creating layers and styles.
            geoserver_engine(tethys_dataset_services.GeoServerEngine): Tethys geoserver engine.
        """
        super().__init__(geoserver_engine)
        if reload_ports is not None:
            # Overriding the GEOSERVER_CLUSTER_PORTS attribute above
            # is not sufficient, so we set it on the instance too
            self.GEOSERVER_CLUSTER_PORTS = reload_ports

    def get_extent_for_project(self, project=None, buffer=None):

        default_extent = [-124.67, 25.84, -66.95, 49.38]  # Default for continental USA
        if project is None:
            return default_extent

        project_extent = project.get_attribute('project_extent')
        if project_extent is None:
            corners = [(default_extent[0], default_extent[1]), (default_extent[2], default_extent[3])]
        elif isinstance(project_extent, dict):
            corners = [(default_extent[0], default_extent[1]), (default_extent[2], default_extent[3])]
        else:
            corners = [(project_extent[0], project_extent[1]), (project_extent[2], project_extent[3])]
        # get min_x, min_y, max_x, max_y from corners
        min_x = min([corner[0] for corner in corners])
        min_y = min([corner[1] for corner in corners])
        max_x = max([corner[0] for corner in corners])
        max_y = max([corner[1] for corner in corners])

        if buffer is not None:
            x_dist = max_x - min_x
            y_dist = max_y - min_y
            x_buff = x_dist * buffer
            y_buff = y_dist * buffer

            min_x = min_x - x_buff
            min_y = min_y - y_buff
            max_x = max_x + x_buff
            max_y = max_y + y_buff

        return [min_x, min_y, max_x, max_y]

    def get_extent_for_dataset(self, dataset, buffer_factor=1.00001):
        # Process identifier
        workspace, datastore_name = 'tribs', self.get_unique_item_name(dataset)
        if dataset.dataset_type in [
            DatasetTypes.FEATURES_SHAPEFILE, DatasetTypes.TRIBS_OUT_PIXEL, DatasetTypes.TRIBS_METIS
        ]:
            response_location = 'featureType'
            url = (
                self.gs_engine.endpoint + 'workspaces/' + workspace + '/datastores/' + datastore_name +
                '/featuretypes/' + datastore_name + '.json'
            )
        else:
            response_location = 'coverage'
            url = (self.gs_engine.endpoint + 'workspaces/' + workspace + '/coverages/' + datastore_name + '.json')

        response = requests.get(url, auth=(self.gs_engine.username, self.gs_engine.password))

        if response.status_code != 200:
            msg = "Get Layer Extent Status Code {0}: {1}".format(response.status_code, response.text)
            exception = requests.RequestException(msg, response=response)
            log.error(exception)
            raise exception

        # Get the JSON
        json = response.json()

        # Default bounding box
        bbox = None
        extent = [-128.583984375, 22.1874049914, -64.423828125, 52.1065051908]

        # Extract bounding box
        if 'latLonBoundingBox' in json[response_location]:
            bbox = json[response_location]['latLonBoundingBox']

        if bbox is not None:
            # Buffer the extent outward proportionally to its size. Note: scaling the
            # coordinates themselves (e.g. minx / buffer_factor) shrinks the extent
            # instead of buffering it when coordinates are negative (west/south).
            buffer_x = (bbox['maxx'] - bbox['minx']) * (buffer_factor - 1)
            buffer_y = (bbox['maxy'] - bbox['miny']) * (buffer_factor - 1)

            # minx, miny, maxx, maxy
            extent = [
                bbox['minx'] - buffer_x, bbox['miny'] - buffer_y, bbox['maxx'] + buffer_x,
                bbox['maxy'] + buffer_y
            ]

        # order extent to be min_x min_y max_x max_y
        x1, y1, x2, y2 = extent
        extent = [min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)]
        return extent

    @reload_config()
    def create_all_layers(self, project, srid, session, reload_config=True):
        """
        High level method to create all GeoServer layers for a project.

        Args:
            project(gssha_adapter.resources.project.Project): Project instance.
            srid(int): EPSG Spatial Reference ID.
            reload_config(bool): Whether to reload the config after creating the layers.
        """
        # Loop through datasets in project
        for dataset in project.datasets:
            self.create_layer_for_dataset(dataset, srid, session, reload_config)

    @reload_config()
    def create_layer_for_dataset(self, dataset, srid, session, reload_config=True):
        """
        High level method to create all GeoServer layers for a dataset.

        Args:
            dataset(tribs_adapter.resources.dataset.Dataset): Dataset instance.
            srid(int): EPSG Spatial Reference ID.
            reload_config(bool): Whether to reload the config after creating the layers.
        """
        # Get file collection information and file
        viz = None
        fc = dataset.file_collection_client
        files = os.listdir(fc.path)

        s = f"{self.WORKSPACE}:{self.get_unique_item_name(dataset=None, variable=dataset.dataset_type.lower())}"

        if dataset.dataset_type in self.DATASET_TYPE_TO_STYLE:
            style_name = self.DATASET_TYPE_TO_STYLE[dataset.dataset_type]
            s = self.get_unique_item_name(dataset=None, variable=style_name, with_workspace=True)

        if dataset.dataset_type == DatasetTypes.FEATURES_SHAPEFILE:
            fs = [os.path.join(fc.path, f) for f in files if not f.endswith('.json')]
            self.create_feature_shapefile_layer(dataset, srid, fs, reload_config=False)

        elif dataset.dataset_type == DatasetTypes.RASTER_CONT_ASCII \
                or dataset.dataset_type == DatasetTypes.RASTER_DISC_ASCII:
            grids = raster_data_files(files)
            if len(grids) != 1:
                raise ValueError(
                    f'Expected one ASCII grid file in the dataset file collection, found {len(grids)}: '
                    f'{", ".join(grids) or "none"}.'
                )
            self.create_raster_ascii_layer(dataset, srid, os.path.join(fc.path, grids[0]), s, reload_config=False)
        elif dataset.dataset_type in [
            DatasetTypes.RASTER_CONT_GEOTIFF, DatasetTypes.RASTER_DISC_GEOTIFF, DatasetTypes.RASTER_RGB_GEOTIFF
        ]:
            f = None
            for _f in files:
                if _f.endswith('.json'):
                    continue
                if _f.endswith('.tif') or _f.endswith('.tiff'):
                    f = os.path.join(fc.path, _f)

            if f is None:
                raise ValueError('Could not find a geotiff (*.tif or *.tiff) file in the dataset file collection.')

            self.create_raster_geotiff_layer(dataset, srid, f, s, reload_config=False)

        elif dataset.dataset_type == DatasetTypes.RASTER_CONT_ASCII_TIMESERIES \
                or dataset.dataset_type == DatasetTypes.RASTER_DISC_ASCII_TIMESERIES:
            fs = [os.path.join(fc.path, f) for f in raster_data_files(files)]
            self.create_raster_timeseries_ascii_layer(dataset, srid, fs, s, reload_config=False)

        elif dataset.dataset_type == DatasetTypes.RASTER_CONT_GEOTIFF_TIMESERIES \
                or dataset.dataset_type == DatasetTypes.RASTER_DISC_GEOTIFF_TIMESERIES:
            fs = [os.path.join(fc.path, f) for f in raster_data_files(files)]
            self.create_raster_timeseries_geotiff_layer(dataset, srid, fs, s, reload_config=False)

        elif dataset.dataset_type == DatasetTypes.TRIBS_TIN:
            gltf_meta = self.create_tribs_tin_layer(dataset, mesh_epsg=srid)
            # Override viz with gltf viz
            viz = self._build_gltf_viz(dataset, gltf_meta)

        elif dataset.dataset_type == DatasetTypes.TRIBS_METIS:
            fs = [
                os.path.join(fc.path, f)
                for f in files if os.path.splitext(f)[-1] in ['.cpg', '.prj', '.shp', '.shx', '.dbf']
            ]
            self.create_feature_shapefile_layer(dataset, srid, fs, style=s, reload_config=False)

        elif dataset.dataset_type in GltfOutputDatasetTypes:
            # The output is drawn on the mesh of its realization (see ``output_mesh_dataset``)
            if not dataset.linked_realizations:
                raise ValueError(
                    f'Visualizing a {dataset.dataset_type} dataset requires a linked Realization '
                    f'(dataset {dataset.id}).'
                )
            linked_realization = dataset.linked_realizations[0]
            node_file_dataset = self.output_mesh_dataset(linked_realization, session)
            # The variable table (friendly labels, display units, priority tiers) for this kind of output file, if
            # the sheet covers it (integrated _i and time-dynamic _d output).
            variable_kind = kind_for_dataset_type(dataset.dataset_type)
            time_variables = linked_realization.input_file.run_parameters.time_variables
            # METSTEP (minutes) turns the depths tRIBS writes per meteorological time step into hourly rates
            met_step = time_variables.METSTEP
            met_step_hours = met_step / 60.0 if isinstance(met_step, (int, float)) and met_step > 0 else 1.0
            gltf_meta = self.create_tribs_tin_layer(
                node_file_dataset, mesh_epsg=srid, output_dataset=dataset, variable_kind=variable_kind,
                met_step_hours=met_step_hours,
            )
            # Time axis of the spatial output: STARTDATE anchors the hours parsed from the output file names, and
            # SPOPINTRVL (spatial output interval) is the fallback step when there is a single output file.
            start_date = time_variables.STARTDATE
            if not isinstance(start_date, datetime.datetime):
                log.warning(f'Could not parse STARTDATE ({start_date!r}) of realization {linked_realization.id}.')
                start_date = None
            # Override viz with gltf viz
            viz = self._build_gltf_viz(
                dataset, gltf_meta, start_date=start_date, fallback_step_hours=time_variables.SPOPINTRVL,
                variable_kind=variable_kind,
            )

        elif dataset.dataset_type in [
            DatasetTypes.TRIBS_OUT_PIXEL,
            DatasetTypes.TRIBS_OUT_MRF,
            DatasetTypes.TRIBS_OUT_RFT,
            DatasetTypes.TRIBS_SDF_HYDROMET_STATION,
            DatasetTypes.TRIBS_SDF_RAIN_GAUGE,
            DatasetTypes.TRIBS_OUT_QOUT,
        ]:
            meta = self.create_tribs_czml_layer(dataset, session, files, srid)
            geom_files = os.listdir(os.path.join(dataset.file_collection_client.path, 'czml'))
            viz_urls = [
                os.path.join(str(dataset.file_collection.file_database_id), str(dataset.file_collection.id), 'czml', f)
                for f in geom_files if f.endswith('.czml')
            ]
            legend_urls = [
                os.path.join(str(dataset.file_collection.file_database_id), str(dataset.file_collection.id), 'czml', f)
                for f in geom_files if f.endswith('.png')
            ]
            viz = {
                'type': 'czml',
                'url': viz_urls,
                'origin': meta.get('origin'),
                'extent': meta.get('extents'),
                'legend': legend_urls,
            }
            if meta.get('variables'):
                # A value layer's variables name their values file relative to the czml folder
                czml_url_dir = os.path.join(
                    str(dataset.file_collection.file_database_id), str(dataset.file_collection.id), 'czml'
                )
                viz['variables'] = [
                    dict(variable, values=os.path.join(czml_url_dir, variable['values']))
                    if variable.get('values') else variable for variable in meta['variables']
                ]
                if meta.get('warnings'):
                    # Node or outlet files left out of the layer: the app tells the user which and why
                    viz['warnings'] = meta['warnings']
                if meta.get('surface'):
                    # Basin output: the mesh surface the app draws in the basin's color
                    viz['surface'] = {
                        'url': os.path.join(czml_url_dir, meta['surface']['file']),
                        'origin': meta['surface']['origin'],
                    }

        elif dataset.dataset_type in CompoundDatasetTypes:
            layers, extent, env_strs = self.create_all_compound_layers(dataset, srid)
            viz = {
                'type': 'compound_wms',
                'layer': layers,
                'url': self.gs_engine.get_wms_endpoint(public=True),
                'extent': extent,
                'legend': [self.get_wms_layer_legend_url(layer) for layer in layers],
                'env_str': env_strs
            }

        # Set viz for WMS layers
        if dataset.dataset_type in WMSDatasetTypes:
            layer = f"{self.WORKSPACE}:{self.get_unique_item_name(dataset=dataset)}"
            viz = {
                'type': 'wms',
                'url': self.gs_engine.get_wms_endpoint(public=True),
                'layer': layer,
                'extent': self.get_extent_for_dataset(dataset),
                'legend': [self.get_wms_layer_legend_url(layer)],
            }
            if dataset.dataset_type not in NoEnvStrDatasetTypes:
                raster_paths = [os.path.join(fc.path, f) for f in raster_data_files(files)]
                _, [min_val, max_val, nodata_val] = TribsSpatialManager.get_data_for_files(raster_paths, dataset.srid)
                value_precision = max(
                    TribsSpatialManager.decimal_places(min_val), TribsSpatialManager.decimal_places(max_val), 0
                )
                value_precision = min(value_precision, 4)
                color_ramp_divisions = self.generate_custom_color_ramp_divisions(
                    min_val,
                    max_val,
                    no_data_value=nodata_val,
                    first_division=0,
                    num_divisions=11,
                    value_precision=value_precision
                )
                env_str = self.build_param_string(**color_ramp_divisions)
                viz['env_str'] = env_str

        # Add attribute to dataset for viz url
        if viz is not None:
            dataset.set_attribute('viz', viz)
            session.commit()

    @reload_config()
    def delete_all_layers(self, project, reload_config=True):
        """
        High level method to delete all GeoServer layers for a project.

        Args:
            project(gssha_adapter.resources.project.Project): Project instance.
            reload_config(bool): Whether to reload the config after deleting the layers.
        """
        for dataset in project.datasets:
            self.delete_layer_for_dataset(dataset, reload_config=reload_config)

    @reload_config()
    def delete_layer_for_dataset(self, dataset, reload_config=True):
        """
        High level method to delete all GeoServer layers for a dataset.

        Args:
            dataset(tribs_adapter.resources.dataset.Dataset): Dataset instance.
            reload_config(bool): Whether to reload the config after deleting the layers.
        """
        if dataset.dataset_type == DatasetTypes.FEATURES_SHAPEFILE:
            self.delete_feature_shapefile_layer(dataset, reload_config=False)
        elif dataset.dataset_type == DatasetTypes.RASTER_CONT_ASCII \
                or dataset.dataset_type == DatasetTypes.RASTER_DISC_ASCII:
            self.delete_raster_ascii_layer(dataset, reload_config=False)
        elif dataset.dataset_type == DatasetTypes.RASTER_CONT_GEOTIFF \
                or dataset.dataset_type == DatasetTypes.RASTER_DISC_GEOTIFF:
            self.delete_raster_geotiff_layer(dataset, reload_config=False)
        elif dataset.dataset_type == DatasetTypes.RASTER_CONT_ASCII_TIMESERIES \
                or dataset.dataset_type == DatasetTypes.RASTER_DISC_ASCII_TIMESERIES:
            self.delete_raster_timeseries_ascii_layer(dataset, reload_config=False)
        elif dataset.dataset_type == DatasetTypes.RASTER_CONT_GEOTIFF_TIMESERIES \
                or dataset.dataset_type == DatasetTypes.RASTER_DISC_GEOTIFF_TIMESERIES:
            self.delete_raster_timeseries_geotiff_layer(dataset, reload_config=False)
        elif dataset.dataset_type == DatasetTypes.TRIBS_TIN \
                or dataset.dataset_type in GltfOutputDatasetTypes:
            self.delete_tribs_tin_layer(dataset)
        elif dataset.dataset_type in CompoundDatasetTypes:
            self.delete_all_compound_layers(dataset)

    @reload_config()
    def create_all_styles(self, overwrite=False, reload_config=True):
        """
        High level method to create all GeoServer styles for a project.

        Args:
            overwrite(bool): Whether to overwrite existing styles.
            reload_config(bool): Whether to reload the config after creating the styles.
        """
        # Feature Shapefile Styles
        self.create_feature_shapefile_styles(overwrite=overwrite, reload_config=False)

        # Raster Styles
        self.create_raster_cont_styles(overwrite=overwrite, reload_config=False)
        self.create_raster_disc_styles(overwrite=overwrite, reload_config=False)
        self.create_ndvi_style(overwrite=overwrite, reload_config=False)
        self.create_raster_rgb_style(overwrite=overwrite, reload_config=False)
        self.create_vegetation_types_style(overwrite=overwrite, reload_config=False)
        self.create_parallel_partition_style(overwrite=overwrite, reload_config=False)

    @reload_config()
    def delete_all_styles(self, purge=True, reload_config=True):
        """
        High level method to delete all GeoServer styles for a project.
        """
        # Feature Shapefile Styles
        self.delete_feature_shapefile_styles(purge=purge, reload_config=False)

        # Delete Raster Styles
        self.delete_raster_cont_styles(purge=purge, reload_config=False)
        self.delete_raster_disc_styles(purge=purge, reload_config=False)
        self.delete_ndvi_style(purge=purge, reload_config=False)
        self.delete_raster_rgb_style(purge=purge, reload_config=False)
        self.delete_vegetation_types_style(purge=purge, reload_config=False)
        self.delete_parallel_partition_style(purge=purge, reload_config=False)

    @reload_config()
    def create_feature_shapefile_layer(self, dataset, srid, files, style=None, reload_config=True):
        """
        Create a GeoServer feature layer for a project.

        Args:
            dataset(tribs_adapter.resources.dataset.Dataset): Dataset instance containing the shapefile data.
            srid: EPSG Spatial Reference ID (SRID) of the dataset.
            files(list[str]): List of file paths that make up the shapefile (e.g., .shp, .dbf, .shx).
            style(str, optional): Name of the Geoserver layer style to apply to the layer. Defaults to None.
            reload_config(bool): Whether to reload the config after deleting the layers.
        """
        # Ensure required files given
        prj_path = None
        shp_path = None
        idx_path = None
        dbf_path = None
        for f in files:
            if f.endswith('.prj'):
                prj_path = f
            elif f.endswith('.shp'):
                shp_path = f
            elif f.endswith('.shx'):
                idx_path = f
            elif f.endswith('.dbf'):
                dbf_path = f

        if not shp_path or not idx_path or not dbf_path:
            raise ValueError(
                'Shapefile (.shp), index (.shx), and database (.dbf) files '
                'are required to create a Shapefile feature layer.'
            )

        coverage_name = self.get_unique_item_name(dataset=dataset)

        # Zip shape files and projection file together
        _, tmp_zip_path = tempfile.mkstemp(suffix='.zip')

        # If srid is provided, overwrite the prj file with the given srid
        if srid:
            if prj_path is None and shp_path is not None:
                prj_path = shp_path.replace('.shp', '.prj')
                files.append(prj_path)

            with open(prj_path, 'w') as prj_file:
                prj_file.write(self._get_projection_string(dataset.project, srid))

        with zipfile.ZipFile(tmp_zip_path, 'w') as tmp_zip_file:
            for f in files:
                tmp_zip_file.write(f, coverage_name + os.path.splitext(os.path.basename(f))[1])
        response = self.gs_engine.create_shapefile_resource(
            f'{self.WORKSPACE}:{coverage_name}', overwrite=True, shapefile_zip=tmp_zip_path, default_style=style
        )
        if not response['success']:
            raise Exception(response['error'])

    @reload_config()
    def delete_feature_shapefile_layer(self, dataset, reload_config=True):
        """
        Delete a GeoServer feature layer for a project.
        """
        layer_name = self.get_unique_item_name(dataset=dataset)
        self.gs_engine.delete_layer(layer_id=f'{self.WORKSPACE}:{layer_name}', datastore=layer_name, recurse=True)

    @reload_config()
    def create_raster_ascii_layer(
        self,
        dataset,
        srid,
        raster_map_file=None,
        default_style='',
        other_styles=None,
        reload_config=True,
        variable=''
    ):
        """
        Create a GeoServer raster layer for a project.
        """
        # Get Unique Name
        coverage_name = self.get_unique_item_name(dataset=dataset, variable=variable)

        # Get Projection String
        projection_string = self._get_projection_string(dataset.project, srid)

        # Get project file in temp
        _, tmp_prj_path = tempfile.mkstemp(suffix='.prj')
        with open(tmp_prj_path, 'w') as tmp_prj_file:
            tmp_prj_file.write(projection_string)

        # Zip raster file and projection file together
        _, tmp_zip_path = tempfile.mkstemp(suffix='.zip')

        with zipfile.ZipFile(tmp_zip_path, 'w') as tmp_zip_file:
            tmp_zip_file.write(tmp_prj_path, coverage_name + '.prj')
            tmp_zip_file.write(raster_map_file, coverage_name)

        # Create coverage layer
        self.gs_engine.create_coverage_layer(
            layer_id=f'{self.WORKSPACE}:{coverage_name}',
            coverage_type=self.gs_engine.CT_ARC_GRID,
            coverage_file=tmp_zip_path,
            default_style=default_style,
            other_styles=other_styles,
        )

    @reload_config()
    def delete_raster_ascii_layer(self, dataset, reload_config=True):
        """
        Delete a GeoServer raster layer for a project.
        """
        store_name = self.get_unique_item_name(dataset=dataset)
        self.gs_engine.delete_coverage_store(
            store_id=f'{self.WORKSPACE}:{store_name}',
            recurse=True,
        )

    @reload_config()
    def create_raster_geotiff_layer(
        self, dataset, srid, raster_map_file, default_style='', other_styles=None, reload_config=True, variable=''
    ):
        """
        Create a GeoServer raster layer for a project.
        """
        # Get Unique Name
        coverage_name = self.get_unique_item_name(dataset=dataset, variable=variable)

        # Get Projection String
        projection_string = self._get_projection_string(dataset.project, srid)

        # Get project file in temp
        _, tmp_prj_path = tempfile.mkstemp(suffix='.prj')
        with open(tmp_prj_path, 'w') as tmp_prj_file:
            tmp_prj_file.write(projection_string)

        # Zip raster file and projection file together
        _, tmp_zip_path = tempfile.mkstemp(suffix='.zip')

        with zipfile.ZipFile(tmp_zip_path, 'w') as tmp_zip_file:
            tmp_zip_file.write(tmp_prj_path, coverage_name + '.prj')
            tmp_zip_file.write(raster_map_file, coverage_name)

        # Create coverage layer
        self.gs_engine.create_coverage_layer(
            layer_id=f'{self.WORKSPACE}:{coverage_name}',
            coverage_type=self.gs_engine.CT_GEOTIFF,
            coverage_file=tmp_zip_path,
            default_style=default_style,
            other_styles=other_styles,
        )

    @reload_config()
    def delete_raster_geotiff_layer(self, dataset, reload_config=True):
        """
        Delete a GeoServer raster layer for a project.
        """
        store_name = self.get_unique_item_name(dataset=dataset)
        self.gs_engine.delete_coverage_store(
            store_id=f'{self.WORKSPACE}:{store_name}',
            recurse=True,
        )

    @reload_config()
    def create_raster_timeseries_ascii_layer(
        self,
        dataset,
        srid,
        raster_map_files=None,
        default_style='',
        other_styles=None,
        reload_config=True,
        variable=''
    ):
        """
        Create a GeoServer raster layer for a project.
        """
        tiff_files = []
        tempdir = tempfile.mkdtemp()
        for raster_map_file in raster_map_files:
            new_tiff_name = os.path.splitext(os.path.basename(raster_map_file))[0] + '.tiff'
            new_tiff_temp_path = os.path.join(tempdir, new_tiff_name)
            rio_shutil.copy(raster_map_file, new_tiff_temp_path, 'GTiff')
            tiff_files.append(new_tiff_temp_path)

        self.create_raster_timeseries_geotiff_layer(
            dataset, srid, tiff_files, default_style, other_styles, reload_config=False, variable=variable
        )

    @reload_config()
    def delete_raster_timeseries_ascii_layer(self, dataset, reload_config=True):
        """
        Delete a GeoServer raster layer for a project.
        """
        store_name = self.get_unique_item_name(dataset=dataset)
        self.gs_engine.delete_coverage_store(
            store_id=f'{self.WORKSPACE}:{store_name}',
            recurse=True,
        )

    @reload_config()
    def create_raster_timeseries_geotiff_layer(
        self,
        dataset,
        srid,
        raster_map_files=None,
        default_style='',
        other_styles=None,
        reload_config=True,
        variable=''
    ):
        """
        Create a GeoServer raster layer for a project.
        """
        # Get Unique Name
        coverage_name = self.get_unique_item_name(dataset=dataset, variable=variable)

        # Get Projection String
        projection_string = self._get_projection_string(dataset.project, srid)

        # Get project file in temp
        _, tmp_prj_path = tempfile.mkstemp(suffix='.prj')
        with open(tmp_prj_path, 'w') as tmp_prj_file:
            tmp_prj_file.write(projection_string)

        # Zip raster file and projection file together
        _, tmp_zip_path = tempfile.mkstemp(suffix='.zip')

        # Use name of the first file in tiff_files to find the correct regex pattern
        first_file_name = os.path.splitext(raster_map_files[0])[0] if raster_map_files else ''
        pattern_10_digits = re.compile(r'.*([0-9]{10})')
        pattern_8_digits = re.compile(r'.*([0-9]{8})')

        regex_pattern = ''
        if pattern_10_digits.match(first_file_name):
            regex_pattern = '.*([0-9]{10})'
        elif pattern_8_digits.match(first_file_name):
            regex_pattern = '.*([0-9]{8})'
        else:
            raise ValueError("Timeseries file does not conform to time series data pattern. (YYYYMMDDHH or YYYYMMDD)")

        _, regex_time_path = tempfile.mkstemp(suffix='.properties')
        with open(regex_time_path, 'w') as time_regex_file:
            time_regex_file.write(f'regex={regex_pattern},format=yyyyMMddHH')

        _, index_props_path = tempfile.mkstemp(suffix='.properties')
        with open(index_props_path, 'w') as index_props_file:
            index_props_file.write('Schema=*the_geom:Polygon,location:String,ingestion:java.util.Date\n')
            index_props_file.write('PropertyCollectors=TimestampFileNameExtractorSPI[timeregex]\n')
            index_props_file.write('TimeAttribute=ingestion\n')

        with zipfile.ZipFile(tmp_zip_path, 'w') as tmp_zip_file:
            tmp_zip_file.write(tmp_prj_path, coverage_name + '.prj')
            tmp_zip_file.write(regex_time_path, 'timeregex.properties')
            tmp_zip_file.write(index_props_path, 'indexer.properties')
            for raster_map_file in raster_map_files:
                raster_map_file_name = os.path.basename(raster_map_file)
                tmp_zip_file.write(raster_map_file, raster_map_file_name)

        # Create coverage layer
        tries = 0
        successful = False
        exc = None
        while not successful and tries < 3:
            try:
                self.gs_engine.create_coverage_layer(
                    layer_id=f'{self.WORKSPACE}:{coverage_name}',
                    coverage_type=self.gs_engine.CT_IMAGE_MOSAIC,
                    coverage_file=tmp_zip_path,
                    default_style=default_style,
                    other_styles=other_styles,
                )
                # Enable time dimension
                self.gs_engine.enable_time_dimension(coverage_id=f'{self.WORKSPACE}:{coverage_name}', )
                successful = True
            except requests.RequestException as e:
                tries += 1
                exc = e
        if not successful:
            raise exc

    @reload_config()
    def delete_raster_timeseries_geotiff_layer(self, dataset, reload_config=True):
        """
        Delete a GeoServer raster layer for a project.
        """
        store_name = self.get_unique_item_name(dataset=dataset)
        self.gs_engine.delete_coverage_store(
            store_id=f'{self.WORKSPACE}:{store_name}',
            recurse=True,
        )

    def create_tribs_tin_layer(
        self, dataset, mesh_epsg, output_dataset=None, output_variables=None, variable_kind=None, met_step_hours=1.0
    ):
        """
        Write the glTF visualization (Voronoi cells draped on the TIN) for a tRIBS mesh dataset.

        Args:
            dataset(tribs_adapter.resources.dataset.Dataset): Dataset instance.
            mesh_epsg(int): EPSG code for the mesh.
            output_dataset(tribs_adapter.resources.dataset.Dataset): Output dataset instance.
            output_variables(list): List of output variables to include in the GLTF. Defaults to every variable of
                the output files, or, with ``variable_kind``, to the variables the sheet offers (priority and
                secondary tiers; hidden and ignored variables are not rendered).
            variable_kind(str): Variable table of the output files (``output_variables.QOUT`` etc., see
                ``kind_for_dataset_type``). Labels the legends with friendly names and display units, and adds the
                table's derived variables (sums of columns, such as snow water equivalent) when the files have the
                columns they are made of; those columns are then not rendered by themselves (for any of the output
                files, which are expected to share one header).
            met_step_hours(float): Meteorological time step of the run (METSTEP) in hours, for derived variables that
                include a depth per time step.
        """
        # Get Path to dataset workspace
        collection_path = dataset.file_collection_client.path
        output_collection_path = None

        # Find the name of the mesh file
        mesh_file = None
        for f in os.listdir(collection_path):
            if f.endswith('.nodes'):
                mesh_file, _ = os.path.splitext(os.path.join(collection_path, f))
                break

        # Make sure there is a mesh file
        if mesh_file is None:
            raise ValueError('No mesh file found in dataset file collection.')

        # Create a temp location for the generated files
        mesh_file_name = os.path.basename(mesh_file)
        tempdir = tempfile.mkdtemp()
        gltf_path = os.path.join(tempdir, 'gltf')
        os.makedirs(gltf_path, exist_ok=True)
        gltf_out_path = os.path.join(gltf_path, f'{str(dataset.id)}-{mesh_file_name}')

        # Get output files if there is an output dataset
        if output_dataset is None:
            output_files = []
        else:
            output_collection_path = output_dataset.file_collection_client.path
            output_files = [
                os.path.join(output_collection_path, f) for f in os.listdir(output_collection_path)
                if self._is_tribs_variable_output_file(os.path.join(output_collection_path, f))
            ]
            output_files = self._files_to_visualize(output_files)

        # Find the tRIBS Voronoi polygon file (_voi) that goes with the mesh, if there is one. Output variables are
        # rendered on the Voronoi cells, which are computed from the TIN when no _voi file is available.
        voi_file = self._find_voi_file(mesh_file, output_collection_path)

        # Create the gltf
        tribs_mesh = tRIBSMeshViz(mesh_file, mesh_epsg=mesh_epsg, output_files=output_files, voi_file=voi_file)
        variable_labels = None
        if variable_kind is not None and output_files:
            columns = list(dict.fromkeys(c for f in output_files for c in tribs_mesh.data[f].keys()))
            for derived in derived_variables(variable_kind, columns):
                if tribs_mesh.add_derived_variable(derived.name, derived_terms(derived, met_step_hours)):
                    columns.append(derived.name)
            if output_variables is None:
                output_variables = visible_variables(variable_kind, columns)
            # Legends are drawn without a title: the app writes the dataset, variable and units around the scale.
            variable_labels = {}
            for variable in output_variables:
                info = describe_variable(variable_kind, variable)
                variable_labels[variable] = dict(factor=info['factor'])
        meta = tribs_mesh.to_gltf(
            gltf_out_path, to_epsg=mesh_epsg, output_variables=output_variables, generate_legend=True,
            variable_labels=variable_labels,
        )

        # If we have an output dataset, add the gltf to the output dataset
        dataset_to_add_to = dataset
        collection_path_to_add_to = collection_path
        if output_dataset is not None:
            dataset_to_add_to = output_dataset
            collection_path_to_add_to = output_collection_path

        # remove the gltf if it already exists
        if 'gltf' in os.listdir(collection_path_to_add_to):
            dataset_to_add_to.file_collection_client.delete_item('gltf')

        # Add the gltf to the dataset
        dataset_to_add_to.file_collection_client.add_item(gltf_path)
        return meta

    @staticmethod
    def _files_to_visualize(output_files):
        """The output files a layer is built from. Time-integrated (``_00i``) files hold values accumulated since the
        start of the run, so only the last one is shown (tRIBS also writes one at hour 0, before anything has
        accumulated); the layer then has a single time step, at the end of the run. Time-dynamic (``_00d``) files are
        all kept: each is one time step. The dataset keeps every file either way.
        """
        time_stamps = {f: parse_output_file_name(f) for f in output_files}
        integrated = [f for f in output_files if time_stamps[f] is not None and time_stamps[f]['kind'] == 'i']
        if len(integrated) != len(output_files) or not integrated:
            return output_files
        return [max(integrated, key=lambda f: time_stamps[f]['total_hours'])]

    @staticmethod
    def _is_tribs_variable_output_file(path):
        """Whether the given file is a tRIBS spatial variable output file (_00d/_00i) rather than a companion file."""
        if not os.path.isfile(path):
            return False
        name = os.path.basename(path)
        companions = ('.json', '.png', '_voi', '_area', '_reach', '_width') + TribsSpatialManager.GLTF_EXTENSIONS
        return not name.endswith(companions) and parse_output_file_name(name) is not None

    @staticmethod
    def _build_gltf_variables(files, url_dir, start_date=None, fallback_step_hours=None, variable_kind=None):
        """Group the glTF files written by ``tRIBSMeshViz.to_gltf`` into per-variable time series.

        Args:
            files(list): The ``files`` entries of the metadata returned by ``tRIBSMeshViz.to_gltf``.
            url_dir(str): Media-relative directory of the glTF files (``<file_database_id>/<file_collection_id>/gltf``).
            start_date(datetime.datetime): Simulation start (STARTDATE). The hours of each time step are added to it.
                When None, the ``time``, ``start`` and ``end`` fields are None and only ``hours`` is populated.
            fallback_step_hours(float): Time step (hours) to report when it cannot be derived from the files, i.e.
                when a variable has a single time step (SPOPINTRVL).
            variable_kind(str): Variable table of the output files (see ``output_variables.kind_for_dataset_type``);
                None when the sheet does not cover them.

        Returns:
            list: One entry per variable, in the order the variables were first written::

                {'name': 'AvSM', 'label': 'Mean surface soil moisture (top 10 cm)', 'units': '% saturation',
                 'tier': 'priority', 'description': '...', 'factor': 100,
                 'start': '2004-06-01T00:00:00Z', 'end': '2004-06-02T16:00:00Z', 'step_hours': 10,
                 'min': 10.0, 'max': 90.0,
                 'timesteps': [{'hours': 0, 'time': '2004-06-01T00:00:00Z', 'url': '<url_dir>/..._AvSM.glb',
                                'legend': '<url_dir>/..._AvSM_legend.png' or None}, ...]}

            ``name`` is the raw column name (the layer key). ``label``, ``units``, ``tier`` (``'priority'``,
            ``'secondary'`` or None) and ``description`` come from the variable table; a variable the table does not
            know keeps its name as the label, with no units, tier or description. ``min`` and ``max`` are the value
            range the variable's colors are scaled to over all of its time steps, in display units (file values times
            ``factor``; None for ``files`` entries written before the range was recorded). Time steps are sorted by
            hours. A static variable (bare mesh, ``hours`` None) has ``start``, ``end`` and ``step_hours`` None. The
            result is JSON serializable.
        """
        def to_url(path):
            return os.path.join(url_dir, os.path.basename(path)) if path else None

        def to_time(hours):
            if start_date is None or hours is None:
                return None
            return (start_date + datetime.timedelta(hours=hours)).strftime('%Y-%m-%dT%H:%M:%SZ')

        grouped = {}
        for entry in files:
            grouped.setdefault(entry['variable'], []).append(entry)

        variables = []
        for name, entries in grouped.items():
            entries = sorted(entries, key=lambda e: (e['hours'] is None, e['hours'] if e['hours'] is not None else 0))
            timesteps = [
                dict(hours=e['hours'], time=to_time(e['hours']), url=to_url(e['gltf']), legend=to_url(e['legend']))
                for e in entries
            ]
            hours = [t['hours'] for t in timesteps if t['hours'] is not None]
            diffs = [b - a for a, b in zip(hours, hours[1:]) if b - a > 0]
            if diffs:
                step_hours = min(diffs)
            elif hours and fallback_step_hours:
                step_hours = fallback_step_hours
            else:
                step_hours = None
            info = describe_variable(variable_kind, name)
            low, high = scale_range(entries[0].get('min'), entries[0].get('max'), info['factor'])
            variables.append(dict(
                name=name,
                label=info['label'],
                units=info['units'],
                tier=info['tier'],
                description=info['description'],
                factor=info['factor'],
                start=timesteps[0]['time'],
                end=timesteps[-1]['time'],
                step_hours=step_hours,
                min=low,
                max=high,
                timesteps=timesteps,
            ))
        return variables

    @classmethod
    def _build_gltf_viz(cls, dataset, gltf_meta, start_date=None, fallback_step_hours=None, variable_kind=None):
        """Build the ``viz`` attribute of a dataset visualized with glTF files.

        Args:
            dataset(tribs_adapter.resources.dataset.Dataset): Dataset that holds the ``gltf`` directory.
            gltf_meta(dict): Metadata returned by ``tRIBSMeshViz.to_gltf`` (via ``create_tribs_tin_layer``).
            start_date(datetime.datetime): See ``_build_gltf_variables``.
            fallback_step_hours(float): See ``_build_gltf_variables``.
            variable_kind(str): See ``_build_gltf_variables``.

        Returns:
            dict: ``{'type': 'gltf', 'url': [...], 'legend': [...], 'origin': [...], 'extent': [...],
            'variables': [...]}``. ``url`` and ``legend`` are the flat, sorted lists of every glTF and legend file
            (kept for backwards compatibility); ``variables`` is the structured per-variable time series.
        """
        url_dir = os.path.join(str(dataset.file_collection.file_database_id), str(dataset.file_collection.id), 'gltf')
        gltf_files = sorted(os.listdir(os.path.join(dataset.file_collection_client.path, 'gltf')))
        viz_urls = [os.path.join(url_dir, f) for f in gltf_files if f.endswith(cls.GLTF_EXTENSIONS)]
        legend_urls = [os.path.join(url_dir, f) for f in gltf_files if f.endswith('.png')]
        variables = cls._build_gltf_variables(
            gltf_meta.get('files', []), url_dir, start_date=start_date, fallback_step_hours=fallback_step_hours,
            variable_kind=variable_kind,
        )
        return {
            'type': 'gltf',
            'url': viz_urls,
            'origin': gltf_meta.get('origin'),
            'extent': gltf_meta.get('extents'),
            'legend': legend_urls,
            'variables': variables,
        }

    @staticmethod
    def output_mesh_dataset(realization, session):
        """The mesh to draw a realization's output on: the mesh tRIBS wrote with the output (its Output Mesh dataset).

        tRIBS renumbers the nodes of the mesh it reads, and the node IDs in its output are the new ones: they are rows
        of the mesh it writes with the output, not of the scenario mesh. A realization uploaded before the Output Mesh
        was kept falls back to the scenario mesh (INPUTDATAFILE), which is right only when that mesh is in tRIBS's
        order already.

        Args:
            realization(tribs_adapter.resources.Realization): The realization of the output.
            session(sqlalchemy.orm.Session): SQLAlchemy session.

        Returns:
            tribs_adapter.resources.Dataset: The dataset with the mesh files.

        Raises:
            ValueError: When the realization has neither an Output Mesh nor a scenario mesh.
        """
        from tribs_adapter.resources import Dataset
        output_meshes = [d for d in realization.linked_datasets if d.dataset_type == DatasetTypes.TRIBS_OUTPUT_MESH]
        if output_meshes:
            return output_meshes[0]
        log.warning(
            f'Realization {realization.id} has no Output Mesh dataset: drawing its output on the scenario mesh, '
            f'whose node order may not be the one of the output.'
        )
        input_mesh = realization.input_file.files_and_pathnames.mesh_generation.INPUTDATAFILE
        dataset = session.query(Dataset).get(str(input_mesh.resource_id)) if input_mesh.resource_id else None
        if dataset is None:
            raise ValueError(f'Realization {realization.id} has no mesh to draw its output on.')
        return dataset

    @staticmethod
    def _find_voi_file(mesh_file, output_collection_path=None):
        """Find the tRIBS Voronoi polygon file (_voi) for a mesh.

        Looks next to the mesh files first (``<mesh_file>_voi``), then for any ``*_voi`` file in the output dataset
        collection (tRIBS writes the _voi file with the spatial output files).

        Args:
            mesh_file(str): Basename path of the mesh files (path without extension).
            output_collection_path(str): Path of the output dataset file collection, if any.

        Returns:
            str: Path to the _voi file or None if none was found.
        """
        candidates = [f'{mesh_file}_voi']
        if output_collection_path is not None:
            candidates.extend(sorted(glob.glob(os.path.join(glob.escape(output_collection_path), '*_voi'))))
        for candidate in candidates:
            if os.path.isfile(candidate):
                log.info(f'Using Voronoi polygon file: {candidate}')
                return candidate
        log.info(f'No Voronoi polygon (_voi) file found for mesh {mesh_file}.')
        return None

    # Output shown as features the browser colors by value: node dynamic output and the outlet/interior hydrographs
    # as points, basin averaged output as the basin polygon.
    VALUE_LAYER_DATASET_TYPES = (
        DatasetTypes.TRIBS_OUT_PIXEL, DatasetTypes.TRIBS_OUT_QOUT, DatasetTypes.TRIBS_OUT_MRF,
        DatasetTypes.TRIBS_OUT_RFT,
    )

    @staticmethod
    def _dataset_files(dataset, files, extension):
        paths = sorted(os.path.join(dataset.file_collection_client.path, f) for f in files if f.endswith(extension))
        if not paths:
            raise ValueError(f'No {extension} file found in the file collection of dataset {dataset.id}.')
        return paths

    def _write_value_layer(self, dataset, files, node_file, srid, czml_path, start_date, variable_kind, run_hours=None):
        """Write the layer of a node, outlet or basin output dataset into ``czml_path``: one CZML document with its
        features (``<dataset id>.czml``) and one values file per variable (see ``write_value_layer``).

        Returns:
            tuple: ``(variables, warnings)``. ``variables`` says how each variable is presented and where its values
            are: ``[{'name': <layer name>, 'label', 'units', 'tier', 'description', 'factor', 'min', 'max', 'start',
            'end', 'step_hours', 'values'}]``. Labels, units and tiers come from the variable table for the file
            kinds the sheet covers (mrf, qout) and from the file headers otherwise (pixel, rft). Hidden and ignored
            variables are left out. ``warnings`` says why each node or outlet file that could not be read, or is for
            a node the mesh does not have, was left out of the layer (one message per file, naming it): one bad file
            must not cost the other points their output.

        Raises:
            ValueError: when no node or outlet file could be read.

        ``run_hours`` is the length of the run (RUNTIME), where basin output ends (see ``read_basin_series``).
        """
        dataset_id = str(dataset.id)
        entities, frames, warnings = [], {}, []

        def add_point(entity_id, node_id, path):
            """Add the point of a node or outlet file, or say why it is left out."""
            try:
                if not 0 <= node_id < len(nodes):
                    raise ValueError(f'{os.path.basename(path)} is for node {node_id}, which the mesh does not have.')
                frame = read_node_file(path)
            except ValueError as e:
                log.warning(f'Dataset {dataset_id}: skipped {os.path.basename(path)}: {e}')
                warnings.append(str(e))
                return
            entities.append(point_entity(entity_id, nodes[node_id][:2]))
            frames[entity_id] = frame

        if dataset.dataset_type == DatasetTypes.TRIBS_OUT_PIXEL:
            nodes, _, _, _, _ = get_nodes(node_file, srid)
            by_node, warnings = pixel_files_by_node(self._dataset_files(dataset, files, '.pixel'))
            for node_id, path in sorted(by_node.items()):
                add_point(f'point_{node_id} [{dataset_id}]', node_id, path)
            self._check_any_point_read(dataset, frames, warnings)
            time_column = NODE_TIME_COLUMN
            columns = [c for c in next(iter(frames.values())).columns if c not in (NODE_ID_COLUMN, time_column)]
            variables = []
            for column in columns:
                base, unit_token = split_unit_suffix(column)
                variables.append(dict(name=column, **describe_variable(variable_kind, base, unit_token=unit_token)))
        elif dataset.dataset_type == DatasetTypes.TRIBS_OUT_QOUT:
            nodes, _, _, _, boundary_codes = get_nodes(node_file, srid)
            if 2 not in boundary_codes:
                raise ValueError(f'The mesh of dataset {dataset.id} has no outlet node (boundary code 2).')
            outlet_node = boundary_codes.index(2)
            files_by_point, warnings = qout_files_by_point(self._dataset_files(dataset, files, '.qout'))
            for point, path in sorted(files_by_point.items()):
                node_id = outlet_node if point == OUTLET else int(point)
                if node_id == outlet_node and point != OUTLET and OUTLET in files_by_point:
                    # the outlet's interior-node file repeats <base>_Outlet.qout (and is left out even when that one
                    # cannot be read: the warning names it)
                    continue
                # The point is named as its file is, which is also how the plot asks for it
                add_point(f'point_{point} [{dataset_id}]', node_id, path)
            self._check_any_point_read(dataset, frames, warnings)
            time_column = NODE_TIME_COLUMN
            columns = [c for c in next(iter(frames.values())).columns if c != time_column]
            layer_by_base = {split_unit_suffix(column)[0]: column for column in columns}
            variables = []
            for base in visible_variables(variable_kind, layer_by_base.keys()):
                column = layer_by_base[base]
                info = describe_variable(variable_kind, base, unit_token=split_unit_suffix(column)[1])
                variables.append(dict(name=column, **info))
        else:
            extension = '.mrf' if dataset.dataset_type == DatasetTypes.TRIBS_OUT_MRF else '.rft'
            _, _, _, boundary_nodes, _ = get_nodes(node_file, srid)
            entity_id = f'polygon [{dataset_id}]'
            entities.append(polygon_entity(entity_id, boundary_nodes.flatten()))
            # without the rows tRIBS writes after the end of the run, which would end the animation on zeros
            basin_file = self._dataset_files(dataset, files, extension)[0]
            frame, file_units = read_basin_series(basin_file, run_hours=run_hours)
            frames[entity_id] = frame
            time_column = BASIN_TIME_COLUMN
            columns = [c for c in frame.columns if c != time_column]
            variables = [
                dict(name=column, **describe_variable(variable_kind, column, file_units=file_units.get(column)))
                for column in visible_variables(variable_kind, columns)
            ]

        if not variables:
            raise ValueError(f'The files of dataset {dataset.id} hold no variable to show.')
        write_geometry_czml(os.path.join(czml_path, f'{dataset_id}.czml'), dataset.name, entities)
        if not isinstance(start_date, datetime.datetime):
            log.warning(f'Could not parse STARTDATE ({start_date!r}) for dataset {dataset.id}: no time axis.')
        return write_value_layer(czml_path, frames, time_column, variables, start_date), warnings

    @staticmethod
    def _check_any_point_read(dataset, frames, warnings):
        if not frames:
            raise ValueError(f'None of the files of dataset {dataset.id} could be read: ' + ' '.join(warnings))

    # Basin output is drawn on the mesh surface (see ``_write_basin_surface``)
    SURFACE_DATASET_TYPES = (DatasetTypes.TRIBS_OUT_MRF,)
    SURFACE_FILE_BASENAME = 'surface'

    def _write_basin_surface(self, node_file, srid, czml_path):
        """Write the surface of the mesh as a glTF file into ``czml_path``, for basin output to be drawn on: the
        basin has one value, shown as one color over the terrain of the mesh instead of a flat outline.

        The mesh files (``.tri``, ``.z``, ``.edges``) are read from next to ``node_file``.

        Returns:
            dict: ``{'file': <name of the glTF file in czml_path>, 'origin': [lon, lat, z]}``, or None when the surface
            could not be written (the mesh files are not there or cannot be read); the layer then keeps its flat
            outline.
        """
        mesh_basename, _ = os.path.splitext(node_file)
        try:
            mesh = tRIBSMeshViz(mesh_basename, mesh_epsg=srid, voi_file=self._find_voi_file(mesh_basename))
            gltf_meta = mesh.to_gltf(os.path.join(czml_path, self.SURFACE_FILE_BASENAME))
        except Exception as e:
            # Best effort: the layer is complete without the surface, and a mesh the writer cannot read (files
            # missing, cut short or inconsistent) must not cost the basin its layer
            log.warning(
                f'Could not write the mesh surface for basin output from {mesh_basename}: {e}', exc_info=True
            )
            return None
        return {'file': os.path.basename(gltf_meta['files'][0]['gltf']), 'origin': gltf_meta['origin']}

    def create_tribs_czml_layer(self, dataset, session, files, srid):
        """
        Create a Pixel czml file for a dataset.

        Args:
            dataset(tribs_adapter.resources.dataset.Dataset): Dataset instance.
            session(sqlalchemy.orm.Session): SQLAlchemy session.
            files(list): List of files in the dataset file collection.
            srid(int): EPSG code for the mesh.
        """
        extent = None
        origin = None
        # How each layer of node, outlet and basin output is presented and where its values are: see
        # ``_write_value_layer``. Station (SDF) data has none: its layers are per-station CZML files.
        variable_kind = kind_for_dataset_type(dataset.dataset_type)
        variables_meta, warnings = [], []
        surface = None

        # Get Point File Dataset
        if dataset.dataset_type not in SdfDatasetTypes:
            link = dataset.linked_realizations[0]
            time_variables = link.input_file.run_parameters.time_variables
            start_date = time_variables.STARTDATE
            node_file_dataset = self.output_mesh_dataset(link, session)

            # Get *.points file from point file dataset
            node_file_fc = node_file_dataset.file_collection_client
            node_files = os.listdir(node_file_fc.path)
            node_file = [os.path.join(node_file_fc.path, f) for f in node_files if f.endswith('.nodes')][0]

        # Create a temp dir to write czml files to
        with tempfile.TemporaryDirectory() as tempdir:
            czml_path = os.path.join(tempdir, 'czml')
            os.makedirs(czml_path, exist_ok=True)

            if dataset.dataset_type in self.VALUE_LAYER_DATASET_TYPES:
                variables_meta, warnings = self._write_value_layer(
                    dataset, files, node_file, srid, czml_path, start_date, variable_kind,
                    run_hours=time_variables.RUNTIME,
                )
                if dataset.dataset_type in self.SURFACE_DATASET_TYPES:
                    surface = self._write_basin_surface(node_file, srid, czml_path)
            elif dataset.dataset_type in SdfDatasetTypes:
                # Get the sdf file
                sdf_files = [os.path.join(dataset.file_collection_client.path, f) for f in files if f.endswith('.sdf')]
                if len(sdf_files) == 0:
                    raise ValueError('No SDF file found in dataset file collection.')
                sdf_file = sdf_files[0]

                # Read the sdf file. First line has 2 fields, number of stations, and number of params
                stations = []
                with open(sdf_file, 'r') as f:
                    num_stations, num_params = f.readline().split()
                    num_stations = int(num_stations)
                    num_params = int(num_params)
                    for _ in range(num_stations):
                        # Station name, lat, lon, and elevation
                        station_params = f.readline().split()
                        if len(station_params) != num_params:
                            raise ValueError('Invalid SDF file format.')
                        mdf_file = os.path.basename(station_params[1])
                        lat = None
                        long = None
                        if len(station_params) == 10:
                            lat = station_params[3]
                            long = station_params[5]
                        else:
                            lat = station_params[2]
                            long = station_params[3]
                        stations.append((station_params[0], mdf_file, lat, long, station_params[-3]))
                if len(stations) != num_stations:
                    raise ValueError('Invalid SDF file format.')

                czml_path = os.path.join(tempdir, 'czml')
                nodes = []
                for station in stations:
                    station_file = os.path.join(dataset.file_collection_client.path, station[1])
                    df = None
                    with open(station_file, 'r') as f:
                        # Read the file into a df using the first line has headers
                        df = pd.read_csv(f, header=0, sep=r'\s+')
                    if df is None or df.empty:
                        raise ValueError('Could not read the station file.')

                    # Get the list of headers except the first four
                    variables = df.columns[4:]

                    # Get first item from dataframe
                    ts1 = df.iloc[0]
                    ts2 = df.iloc[1]

                    # Get Date from Y M D H from ts1 and ts2
                    ts1_dt = datetime.datetime(int(ts1['Y']), int(ts1['M']), int(ts1['D']), int(ts1['H']))
                    ts2_dt = datetime.datetime(int(ts2['Y']), int(ts2['M']), int(ts2['D']), int(ts2['H']))

                    # calculate interval between ts1 and ts2 in hours
                    interval = (ts2_dt - ts1_dt).seconds / 3600

                    start_date = ts1_dt
                    output_interval = interval

                    generate_czml_for_sdf_station(
                        start_date,
                        station[4],
                        output_interval,
                        czml_path,
                        lat=station[2],
                        long=station[3],
                        id=station[0],
                        station_file=station_file,
                        variables=variables,
                        data=df,
                        srid=srid
                    )

                    nodes.extend(reproject(np.array([n[:3] for n in [(station[3], station[2], 0.0)]]), srid))
                # calculate the center of a list of points
                origin = [sum([n[0] for n in nodes]) / len(nodes), sum([n[1] for n in nodes]) / len(nodes)]
                extent = get_extents(nodes, flat=True)

            else:
                raise ValueError(f"Dataset type {dataset.DatasetType} is not a supported czml dataset type.")

            # remove the czml if it already exists
            if 'czml' in os.listdir(dataset.file_collection_client.path):
                dataset.file_collection_client.delete_item('czml')
            dataset.file_collection_client.add_item(czml_path)

        if extent is None or origin is None:
            _, _extent, _origin, _, _ = get_nodes(node_file, srid, flatten_extents=True)

        if extent is None:
            extent = _extent

        if origin is None:
            origin = _origin

        meta = {
            'origin': origin,
            'extents': extent,
            'variables': variables_meta,
        }
        if surface is not None:
            meta['surface'] = surface
        if warnings:
            meta['warnings'] = warnings

        return meta

    def delete_tribs_tin_layer(self, dataset):
        """
        Delete a GeoServer raster layer for a project.

        Args:
            dataset(tribs_adapter.resources.dataset.Dataset): Dataset instance.
        """
        collection_path = dataset.file_collection_client.path
        if 'gltf' in os.listdir(collection_path):
            dataset.file_collection_client.delete_item('gltf')

    def create_all_compound_layers(self, dataset, srid):
        """
        Create all compound layers for a dataset.

        Args:
            dataset(tribs_adapter.resources.dataset.Dataset): Dataset instance.
            session(sqlalchemy.orm.Session): SQLAlchemy session.
        """
        # Generate different compound dataset layers
        env_strs = None
        if dataset.dataset_type == DatasetTypes.TRIBS_GRID_DATA:
            layers, extent, env_strs = self._create_layers_for_gdf_file_dataset(dataset, srid)
        elif dataset.dataset_type == DatasetTypes.SOILGRID_PHYSICAL_SOIL_DATA:
            layers, extent = self._create_layers_for_soil_grid(dataset, srid)
        else:
            raise ValueError(f"Dataset type {dataset.dataset_type} is not a supported compound dataset type.")
        return layers, extent, env_strs

    def _create_layers_for_soil_grid(self, dataset, srid):
        layers = []
        fc = dataset.file_collection_client
        for file in fc.files:
            if file.endswith('.tif'):  # TODO will the file always endswith tif?
                label = re.search(r"(.+cm)", file).group(1)
                coverage_name = self.get_unique_item_name(dataset=dataset, variable=label)
                layers.append(coverage_name)
                path = os.path.join(fc.path, file)
                self.create_raster_geotiff_layer(dataset, srid, path, default_style=self.S_RASTER, variable=label)

        extent = dataset.get_attribute("extent", None)
        if extent:
            extent = extent["extent"]
        else:
            files = [os.path.join(fc.path, file) for file in fc.files if not file.endswith('.json')]
            extent, _ = TribsSpatialManager.get_data_for_files(files, dataset.srid)

        return layers, extent

    def _create_layers_for_gdf_file_dataset(self, dataset, srid):
        fc = dataset.file_collection_client
        files = os.listdir(fc.path)
        gdf_files = [os.path.join(fc.path, f) for f in files if f.endswith('.gdf')]
        if len(gdf_files) == 0:
            raise ValueError('No GDF file found in dataset file collection.')
        gdf_file = gdf_files[0]
        param_count = 0
        params = []
        layers = []
        env_strs = {}
        with open(gdf_file, 'r') as f:
            # First line param count
            param_count = int(f.readline())
            # Second line lat, lon, gmt
            _ = f.readline()
            # rest of the lines are param, path, ext
            for _ in range(param_count):
                param, path, ext = f.readline().split()
                params.append((param, path, ext))

        # create ascii raster layer for each param
        all_files = []
        for param, rpath, ext in params:
            if rpath == 'NO_DATA':
                continue

            # glob files ending in ext
            if rpath.startswith("../"):
                rpath = rpath.split('/', 2)[2]
            raster_path = os.path.join(fc.path, rpath)
            files = glob.glob(f'{raster_path}*.{ext}')
            if len(files) == 0:
                # No layer is made for it, so its name is not listed either
                log.warning(f'Expected file for param "{param}", but it could not be found in dataset file collection.')
                continue
            layers.append(self.get_unique_item_name(dataset=dataset, variable=param))

            all_files.extend(files)

            is_tiff = mimetypes.guess_type(files[0])[0] == 'image/tiff'
            style = self.GDF_FILE_TO_STYLE.get(param, self.S_RASTER)
            if style != self.S_RASTER:
                style = f'{self.WORKSPACE}:{style}'
            if len(files) > 1:
                if is_tiff:
                    self.create_raster_timeseries_geotiff_layer(dataset, srid, files, variable=param)
                else:
                    self.create_raster_timeseries_ascii_layer(dataset, srid, files, default_style=style, variable=param)
            else:  # single file
                if is_tiff:
                    self.create_raster_geotiff_layer(dataset, srid, files[0], default_style=style, variable=param)
                else:
                    self.create_raster_ascii_layer(dataset, srid, files[0], default_style=style, variable=param)
            _, [min_val, max_val,
                nodata_val] = TribsSpatialManager.get_data_for_files([os.path.join(fc.path, f) for f in files],
                                                                     dataset.srid)
            value_precision = max(
                TribsSpatialManager.decimal_places(min_val), TribsSpatialManager.decimal_places(max_val), 0
            )
            value_precision = min(value_precision, 4)
            color_ramp_divisions = self.generate_custom_color_ramp_divisions(
                min_val,
                max_val,
                no_data_value=nodata_val,
                first_division=0,
                num_divisions=11 if style == f'{self.WORKSPACE}:{self.S_RASTER_CONT}' else 105,
                value_precision=value_precision
            )
            env_str = self.build_param_string(**color_ramp_divisions)
            env_strs[param] = env_str

        if not all_files:
            raise ValueError(f'None of the rasters {os.path.basename(gdf_file)} names is in the dataset files.')
        extent, _ = TribsSpatialManager.get_data_for_files(all_files, dataset.srid)
        return layers, extent, env_strs

    @staticmethod
    def get_data_for_files(files, srid):
        """Get the largest extent encompasses all specified files

        Args:
            files (List[str]): A list of file paths.
            srid (int): The srid associated with the files.

        Returns:
            Tuple[List[float], List[float]]:
                A tuple containing:
                - extent: [min_x, min_y, max_x, max_y]
                - stats: [data_min, data_max, no_data]
        """
        x_min, y_min, x_max, y_max = 180, 90, -180, -90  # extent for the dataset
        data_min, data_max = None, None
        transformer = Transformer.from_crs(f"EPSG:{srid}", 'EPSG:4326', always_xy=True)
        for file in files:
            if not is_raster_data_file(file):
                continue

            try:
                with rasterio.open(file) as raster:
                    bounds = raster.bounds
                    left, bottom = transformer.transform(bounds.left, bounds.bottom)
                    right, top = transformer.transform(bounds.right, bounds.top)
                    x_min = min(x_min, left)
                    x_max = max(x_max, right)
                    y_min = min(y_min, bottom)
                    y_max = max(y_max, top)
                    no_data = raster.nodata
                    for i in raster.indexes:
                        stats = raster.statistics(i)
                        if data_min is None:
                            data_min = stats.min
                        if data_max is None:
                            data_max = stats.max
                        data_min = min(data_min, stats.min)
                        data_max = max(data_max, stats.max)
            except rasterio.errors.RasterioIOError:
                log.warning(f'Could not read file {file}.')

        return [x_min, y_min, x_max, y_max], [data_min, data_max, no_data]

    def delete_all_compound_layers(self, dataset):
        """
        Delete all compound layers for a dataset.

        Args:
            dataset(tribs_adapter.resources.dataset.Dataset): Dataset instance.
        """
        viz = dataset.get_attribute('viz')
        layers = viz.get('layer', [])
        for layer in layers:
            self.gs_engine.delete_coverage_store(
                store_id=f'{self.WORKSPACE}:{layer}',
                recurse=True,
            )

    @reload_config()
    def create_feature_shapefile_styles(self, overwrite=False, reload_config=True):
        """
        Create GeoServer feature shapefile styles.
        Args:
            overwrite(bool): Overwrite style if already exists when True. Defaults to False.
            reload_config(bool): Reload the GeoServer node configuration and catalog before returning if True.
        """
        # Create Base Style
        self.gs_engine.create_style(
            style_id=self.get_unique_item_name(
                dataset=None, variable=DatasetTypes.FEATURES_SHAPEFILE.lower(), with_workspace=True
            ),
            sld_template=os.path.join(self.SLD_PATH,
                                      DatasetTypes.FEATURES_SHAPEFILE.lower() + '.sld'),
            sld_context={},
            overwrite=overwrite
        )

        # Create Labels Style
        context = {'is_label_style': True, 'label_property': 'area'}
        self.gs_engine.create_style(
            style_id=self.get_unique_item_name(
                dataset=None,
                variable=DatasetTypes.FEATURES_SHAPEFILE.lower(),
                suffix=self.LABELS_SUFFIX,
                with_workspace=True
            ),
            sld_template=os.path.join(self.SLD_PATH,
                                      DatasetTypes.FEATURES_SHAPEFILE.lower() + '.sld'),
            sld_context=context,
            overwrite=overwrite
        )

    @reload_config()
    def delete_feature_shapefile_styles(self, purge=True, reload_config=True):
        """
        Delete a GeoServer feature shapefile styles.
        """
        self.gs_engine.delete_style(
            style_id=self.get_unique_item_name(
                dataset=None, variable=DatasetTypes.FEATURES_SHAPEFILE.lower(), with_workspace=True
            ),
            purge=purge
        )

    @reload_config()
    def create_raster_cont_styles(self, overwrite=False, reload_config=True):
        """
        Create a GeoServer continuous raster styles.
        Args:
            overwrite(bool): Overwrite style if already exists when True. Defaults to False.
            reload_config(bool): Reload the GeoServer node configuration and catalog before returning if True.
        """
        # Create Base Style

        self.gs_engine.create_style(
            style_id=self.get_unique_item_name(dataset=None, variable=self.S_RASTER_CONT, with_workspace=True),
            sld_template=os.path.join(self.SLD_PATH, f'{self.S_RASTER_CONT}.sld'),
            sld_context={},
            overwrite=overwrite
        )

    @reload_config()
    def create_raster_disc_styles(self, overwrite=False, reload_config=True):
        """
        Create a GeoServer discrete raster styles.
        Args:
            overwrite(bool): Overwrite style if already exists when True. Defaults to False.
            reload_config(bool): Reload the GeoServer node configuration and catalog before returning if True.
        """
        # Create Base Style

        self.gs_engine.create_style(
            style_id=self.get_unique_item_name(dataset=None, variable=self.S_RASTER_DISC, with_workspace=True),
            sld_template=os.path.join(self.SLD_PATH, f'{self.S_RASTER_DISC}.sld'),
            sld_context={},
            overwrite=overwrite
        )

    @reload_config()
    def create_ndvi_style(self, overwrite=False, reload_config=True):
        """
        Create a Geoserver ndvi style

        Args:
            overwrite(bool): Overwrite style if already exists when True. Defaults to False.
            reload_config(bool): Reload the GeoServer node configuration and catalog before returning if True.
        """
        self.gs_engine.create_style(
            style_id=self.get_unique_item_name(dataset=None, variable=self.S_NDVI, with_workspace=True),
            sld_template=os.path.join(self.SLD_PATH, f'{self.S_NDVI}.sld'),
            sld_context={},
            overwrite=overwrite
        )

    @reload_config()
    def create_raster_rgb_style(self, overwrite=False, reload_config=True):
        """
        Create a Geoserver raster rgb style

        Args:
            overwrite(bool): Overwrite style if already exists when True. Defaults to False.
            reload_config(bool): Reload the GeoServer node configuration and catalog before returning if True.
        """
        self.gs_engine.create_style(
            style_id=self.get_unique_item_name(dataset=None, variable=self.S_RASTER_RGB, with_workspace=True),
            sld_template=os.path.join(self.SLD_PATH, f'{self.S_RASTER_RGB}.sld'),
            sld_context={},
            overwrite=overwrite
        )

    @reload_config()
    def create_vegetation_types_style(self, overwrite=False, reload_config=True):
        """
        Create a Geoserver vegetation types style

        Args:
            overwrite(bool): Overwrite style if already exists when True. Defaults to False.
            reload_config(bool): Reload the GeoServer node configuration and catalog before returning if True.
        """
        self.gs_engine.create_style(
            style_id=self.get_unique_item_name(dataset=None, variable=self.S_VT, with_workspace=True),
            sld_template=os.path.join(self.SLD_PATH, f'{self.S_VT}.sld'),
            sld_context={},
            overwrite=overwrite
        )

    @reload_config()
    def create_parallel_partition_style(self, overwrite=False, reload_config=True):
        self.gs_engine.create_style(
            style_id=self.get_unique_item_name(dataset=None, variable=self.S_PP, with_workspace=True),
            sld_template=os.path.join(self.SLD_PATH, f'{self.S_PP}.sld'),
            sld_context={},
            overwrite=overwrite
        )

    @reload_config()
    def delete_raster_cont_styles(self, purge=True, reload_config=True):
        """
        Delete a GeoServer ascii raster styles.
        Args:
            purge(bool): Force remove all resources associated with style.
            reload_config(bool): Reload the GeoServer node configuration and catalog before returning if True.
        """
        # Delete Base Style
        self.gs_engine.delete_style(
            style_id=self.get_unique_item_name(dataset=None, variable=self.S_RASTER_CONT, with_workspace=True),
            purge=purge
        )

    @reload_config()
    def delete_raster_disc_styles(self, purge=True, reload_config=True):
        """
        Delete a GeoServer ascii raster styles.

        Args:
            purge(bool): Force remove all resources associated with style.
            reload_config(bool): Reload the GeoServer node configuration and catalog before returning if True.
        """
        # Delete Base Style
        self.gs_engine.delete_style(
            style_id=self.get_unique_item_name(dataset=None, variable=self.S_RASTER_DISC, with_workspace=True),
            purge=purge
        )

    @reload_config()
    def delete_ndvi_style(self, purge=True, reload_config=True):
        """
        Delete the GeoServer ndvi style.
        Args:
            purge(bool): Force remove all resources associated with style.
            reload_config(bool): Reload the GeoServer node configuration and catalog before returning if True.
        """
        # Delete Base Style
        self.gs_engine.delete_style(
            style_id=self.get_unique_item_name(dataset=None, variable=self.S_NDVI, with_workspace=True), purge=purge
        )

    @reload_config()
    def delete_raster_rgb_style(self, purge=True, reload_config=True):
        """
        Delete the GeoServer raster rgb style.
        Args:
            purge(bool): Force remove all resources associated with style.
            reload_config(bool): Reload the GeoServer node configuration and catalog before returning if True.
        """
        # Delete Base Style
        self.gs_engine.delete_style(
            style_id=self.get_unique_item_name(dataset=None, variable=self.S_RASTER_RGB, with_workspace=True),
            purge=purge
        )

    @reload_config()
    def delete_vegetation_types_style(self, purge=True, reload_config=True):
        """
        Delete the GeoServer vegetation_types style.
        Args:
            purge(bool): Force remove all resources associated with style.
            reload_config(bool): Reload the GeoServer node configuration and catalog before returning if True.
        """
        # Delete Base Style
        self.gs_engine.delete_style(
            style_id=self.get_unique_item_name(dataset=None, variable=self.S_VT, with_workspace=True), purge=purge
        )

    @reload_config()
    def delete_parallel_partition_style(self, purge=True, reload_config=True):
        """
        Delete the GeoServer parallel_partition style.
        Args:
            purge(bool): Force remove all resources associated with style.
            reload_config(bool): Reload the GeoServer node configuration and catalog before returning if True.
        """
        # Delete Base Style
        self.gs_engine.delete_style(
            style_id=self.get_unique_item_name(dataset=None, variable=self.S_PP, with_workspace=True), purge=purge
        )

    def get_unique_item_name(self, dataset, variable='', suffix='', with_workspace=False) -> str:
        """
        Construct the unique name for the specified item

        Args:
            dataset(str): Dataset object.
            variable(str): Variable name.
            suffix(str): Suffix to append to the name.
            project(object): Project instance.
            scenario_id(str): Scenario ID.
            with_workspace(bool): Whether to include the workspace in the name.

        Returns:
            str: Unique name for the item.
        """
        # e.g.: <model_id>_<scenario_id>_<item_name>_<suffix>
        name_parts = []

        if dataset is not None:
            name_parts.append(str(dataset.id).replace('_', '-'))

        if variable:
            name_parts.append(variable)

        # e.g.: 88c1b4ce-7def-43fd-b19f-1fca8fea282d_model_boundary_legend
        if suffix:
            name_parts.append(suffix)

        name = '_'.join(name_parts)

        if with_workspace:
            return f'{self.WORKSPACE}:{name}'

        return name

    def _get_projection_string(self, resource, srid, proj_format=''):
        """
        Get the projection string as either wkt or proj4 format.

        Args:
            resource(Resource): a Resource instance (Project, Dataset, Scenario, Realization).
            srid(int): EPSG spatial reference identifier.
            proj_format(str): project string format (either SpatialManager.PRO_WKT or SpatialManager.PRO_PROJ4).

        Returns:
            str: projection string.
        """
        if not proj_format:
            proj_format = self.PRO_WKT

        if proj_format not in (self.PRO_WKT, self.PRO_PROJ4):
            raise ValueError(
                'Invalid projection format given: {}. Use either SpatialManager.PRO_WKT or '
                'SpatialManager.PRO_PROJ4.'.format(proj_format)
            )

        if srid not in self._projection_string or proj_format not in self._projection_string[srid]:
            db_engine = create_engine(Session.object_session(resource).get_bind().engine.url)
            try:
                if proj_format is self.PRO_WKT:
                    sql = "SELECT srtext AS proj_string FROM spatial_ref_sys WHERE srid = {}".format(srid)
                else:
                    sql = "SELECT proj4text AS proj_string FROM spatial_ref_sys WHERE srid = {}".format(srid)

                ret = db_engine.execute(sql)
                projection_string = ''

                for row in ret:
                    projection_string = row.proj_string
            finally:
                db_engine.dispose()

            if srid not in self._projection_string:
                self._projection_string[srid] = {}

            self._projection_string[srid].update({proj_format: projection_string})

        return self._projection_string[srid][proj_format]

    def get_wms_layer_legend_url(self, layer):
        return f'{self.gs_engine.get_wms_endpoint()}?REQUEST=GetLegendGraphic&VERSION' \
               f'=1.0.0&FORMAT=image/png&WIDTH=20&HEIGHT=20&LAYER={layer}'

    @staticmethod
    def decimal_places(num):
        return len(str(num).split('.')[-1].rstrip('0'))

    @staticmethod
    def generate_custom_color_ramp_divisions(
        min_value,
        max_value,
        num_divisions=10,
        value_precision=2,
        first_division=1,
        top_offset=0,
        bottom_offset=0,
        prefix='val',
        need_color=False,
        color_ramp="",
        color_prefix='color',
        no_data_value=None
    ):
        """
        Generate custom elevation divisions.

        Args:
            min_value(number): minimum value.
            max_value(number): maximum value.
            num_divisison(int): number of divisions.
            value_precision(int): level of precision for legend values.
            first_division(int): first division number (defaults to 1).
            top_offset(number): offset from top of color ramp (defaults to 0).
            bottom_offset(number): offset from bottom of color ramp (defaults to 0).
            prefix(str): name of division variable prefix (i.e.: 'val' for pattern 'val1').
            color_ramp(str): color ramp name in COLOR_RAMPS dict. Options are ['Blue', 'Blue and Red', 'Flower Field', 'Galaxy Berries', 'Heat Map', 'Olive Harmony', 'Mother Earth', 'Rainforest Frogs', 'Retro FLow', 'Sunset Fade']
            color_prefix(str): name of color variable prefix (i.e.: 'color' for pattern 'color1').
            no_data_value (str): set no data value for the color ramp. (defaults to None).
        Returns:
            dict<name, value>: custom divisions
        """  # noqa: E501
        divisions = {}

        # Equation of a Line
        max_div = first_division + num_divisions - 1
        min_div = first_division
        max_val = float(max_value - top_offset)
        min_val = float(min_value + bottom_offset)

        if min_val == max_val:
            max_val = max_val + 1

        y2_minus_y1 = max_val - min_val
        x2_minus_x1 = max_div - min_div
        m = y2_minus_y1 / x2_minus_x1
        b = max_val - (m * max_div)
        divisions['val_no_data'] = no_data_value
        for i in range(min_div, max_div + 1):
            value = round(m * i + b, value_precision)
            divisions[f'{prefix}{i}'] = f"{value}"

            if need_color:
                if color_ramp in COLOR_RAMPS.keys():
                    divisions[f'{color_prefix}{i}'] =\
                        f"{COLOR_RAMPS[color_ramp][(i - first_division) % len(COLOR_RAMPS[color_ramp])]}"
                else:
                    # use default color ramp
                    divisions[f'{color_prefix}{i}'] =\
                        f"{COLOR_RAMPS['Default'][(i - first_division) % len(COLOR_RAMPS['Default'])]}"
        if no_data_value is not None:
            # The raster styles put the no-data entry first in their color map, and GeoServer needs the entries in
            # increasing order: a no-data value at or above the data (e.g. 9999) overlaps the data range and fails
            # every tile. Such an entry goes one division below the data instead.
            lowest = float(divisions[f'{prefix}{min_div}'])
            if float(no_data_value) >= lowest:
                no_data_value = round(lowest - max(abs(m), 1), value_precision)
            divisions['val_no_data'] = no_data_value
        return divisions

    @staticmethod
    def build_param_string(**kwargs):
        """
        Build a VIEWPARAMS or ENV string with given kwargs (e.g.: 'foo:1;bar:baz')

        Args:
            **kwargs: key-value pairs of paramaters.

        Returns:
            str: parameter string.
        """
        if not kwargs:
            return ''

        joined_pairs = []
        for k, v in kwargs.items():
            joined_pairs.append(':'.join([k, str(v)]))

        param_string = ';'.join(joined_pairs)
        return param_string
