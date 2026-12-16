import argparse
import base64
import csv
import logging
import os
import re
from pathlib import Path

import numpy as np
import pygltflib
import shapely
from pyproj import Transformer, CRS
from PIL import Image
import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402

log = logging.getLogger(__name__)

# tRIBS spatial output file names: <basename>.<HHHH>_<MM><d|i>, where HHHH is the number of hours since the start
# of the simulation, MM the minutes, "d" marks time-dynamic output and "i" time-integrated output.
OUTPUT_FILE_RE = re.compile(r'^(?P<base>.+)\.(?P<hours>\d{4,})_(?P<minutes>\d{2})(?P<kind>[di])$')


def parse_output_file_name(path: Path | str) -> dict | None:
    """Parse the time stamp out of a tRIBS spatial output file name.

    Args:
        path: Path (or bare name) of a tRIBS spatial output file, e.g. ``/out/salas.0010_00d``.

    Returns:
        ``{'base': 'salas', 'hours': 10, 'minutes': 0, 'total_hours': 10, 'kind': 'd'}`` or None when the name is
        not a tRIBS spatial output file (e.g. ``salas_voi``, ``salas.glb``, ``..._legend.png``). ``total_hours`` is an
        int when the minutes are zero and a float otherwise.
    """
    match = OUTPUT_FILE_RE.match(os.path.basename(str(path)))
    if match is None:
        return None
    hours = int(match.group('hours'))
    minutes = int(match.group('minutes'))
    total_hours = hours if minutes == 0 else hours + minutes / 60
    return dict(
        base=match.group('base'), hours=hours, minutes=minutes, total_hours=total_hours, kind=match.group('kind')
    )


class tRIBSMeshViz:
    """tRIBS mesh visualization class for writing tRIBS mesh visualization files (glTF).

    The geometry written is the Voronoi cells (the tRIBS computational elements). Each cell is a separate fan of
    triangles with a single, uniform color so values are never interpolated between neighboring cells. With output
    files (``_00d``/``_00i``) a cell is colored by its value of the chosen variable; without them (a bare mesh) by the
    elevation of its node. Cell polygons are read from the tRIBS ``*_voi`` file when one is available and otherwise
    computed from the TIN (Voronoi vertices are the circumcenters of the triangles that surround each node, which is
    exactly how tRIBS derives them). The cells are draped on the TIN surface (``.nodes``/``.z``/``.tri``).
    """
    # Boundary codes of the nodes that tRIBS treats as active computational elements (interior and stream nodes).
    # Only these nodes have Voronoi cells and rows in the _00d/_00i output files.
    ACTIVE_BOUNDARY_CODES = ('0', '3')

    # Name of the column that holds the node ID in the _00d/_00i output files. tRIBS assigns node IDs from the
    # row order of the input .nodes file, so an ID is also the row index of the node in ``self.nodes``.
    ID_COLUMN = 'ID'

    # Columns of the _00d/_00i output files that identify a node rather than hold a simulated value. They are
    # skipped when all variables of a file are rendered (an explicit ``output_variables`` list can still name them).
    NON_VARIABLE_COLUMNS = (ID_COLUMN, 'BndCd')

    # Variable name used for the bare mesh (no output files), whose cells are colored by elevation.
    ELEVATION_VARIABLE = 'Elevation'

    # Tolerance (in mesh units, i.e. meters) used to match the node centers in a _voi file with the mesh nodes.
    VOI_CENTER_TOLERANCE = 1.0

    # File extensions of the two glTF flavors that can be written
    GLB_EXTENSION = '.glb'
    GLTF_EXTENSION = '.gltf'

    # A fan triangle with less (signed) area than this, in the units of the mesh squared, counts as reversed
    REVERSED_TRIANGLE_AREA = -1e-9

    # Color ramp (256x256 PNG) the cells are colored with when the caller does not give one
    DEFAULT_COLOR_RAMP_FILE = os.path.join(
        os.path.dirname(__file__), '..', 'templates', 'color_ramps', 'TopoAtlasShader.png'
    )

    def __init__(
        self,
        mesh_basename: Path | str,
        mesh_epsg: int | str,
        output_files: list[Path | str] = None,
        voi_file: Path | str = None,
        clip_cells_to_mesh: bool = True,
    ) -> None:
        """Initialize tRIBSMeshViz object.

        Args:
            mesh_basename: Basename path to mesh file (e.g.: /path/to/basename where /path/to is a dirctory
                containing basename.points, basename.tri, basename.z, and basename.edges).
            mesh_epsg: EPSG code of the coordinate system used by the mesh file (e.g. 26912).
            output_files: List of output files (_00d/_00i) to read and visualize.
            voi_file: Path to the tRIBS ``*_voi`` Voronoi polygon file. Defaults to ``<mesh_basename>_voi`` if that
                file exists. When no file is available the Voronoi cells are computed from the TIN.
            clip_cells_to_mesh: Clip the Voronoi cells to the footprint of the TIN (default True). Cells at the
                mesh boundary can extend far outside the mesh because their vertices are circumcenters of flat
                boundary triangles; clipping removes those spikes from the rendering only, the mesh and _voi files
                are never modified. Set False to render the cells exactly as tRIBS defines them.
        """
        if output_files is None:
            output_files = []
        self.mesh_basename = Path(mesh_basename) if isinstance(mesh_basename, str) else mesh_basename
        self.mesh_epsg = int(mesh_epsg) if isinstance(mesh_epsg, str) else mesh_epsg
        nodes, self.triangles, self.boundary_types = self._read_mesh_arrays(self.mesh_basename)
        # The x-y of the nodes in full precision, for the cell geometry: float32 (``self.nodes``) is only good to
        # about 0.1 m at UTM magnitudes, enough to move a node across the edge of its own Voronoi cell.
        self.node_xy = nodes[:, :2].copy()
        self.nodes = nodes.astype(np.float32)
        # Fix issue with nodes falling outside the raster bounds and having z values approaching negative infinity,
        # when generating gltf later.
        self.nodes = self._reassign_bad_z_values(self.nodes) if (self.nodes[:, 2] < -1e8).any() else self.nodes
        self.output_files = output_files
        self._data = None  # Lazily loaded by the ``data`` property
        self._cell_values_cache = {}  # (output file, variable) -> cell values, see ``_cell_values``
        self.clip_cells_to_mesh = clip_cells_to_mesh
        self.voi_file = self._resolve_voi_file(voi_file)
        self._voronoi = None  # Lazily loaded by the ``voronoi`` property
        self._voronoi_geometry = None  # Lazily built by ``_build_voronoi_geometry``
        self._mesh_domain = None  # Lazily built by ``mesh_domain``

    @property
    def data(self) -> dict:
        """Get data arrays."""
        if self._data is None:
            self._data = {}
            log.debug("Data is being loaded.")
            self._parse_output_data()
        return self._data

    # ------------------------------------------------------------------------------------------------------------------
    # Voronoi cells
    # ------------------------------------------------------------------------------------------------------------------
    @property
    def voronoi(self) -> dict:
        """Voronoi cells of the active mesh nodes.

        Returns:
            Dictionary with ``ids`` (int array of node IDs, one per cell) and ``polygons`` (list of (k, 2) float
            arrays with the x-y vertices of each cell in counter-clockwise order, first vertex not repeated).
        """
        if self._voronoi is None:
            if self.voi_file is not None:
                log.info(f"Reading Voronoi cells from: {self.voi_file}")
                ids, centers, polygons = self.read_voi_file(self.voi_file)
                ids, polygons = self._validate_voi_cells(ids, centers, polygons)
            else:
                log.warning(
                    f"No _voi file found for mesh {self.mesh_basename}. Computing Voronoi cells from the TIN instead."
                )
                ids, polygons = self.compute_voronoi_from_tin()
            if self.clip_cells_to_mesh:
                ids, polygons = self._clip_cells_to_mesh(ids, polygons)
            self._voronoi = {'ids': ids, 'polygons': polygons}
            log.info(f"Loaded {len(ids)} Voronoi cells.")
        return self._voronoi

    @property
    def mesh_domain(self) -> shapely.Geometry:
        """Footprint of the TIN (union of its triangles) as a shapely polygon or multipolygon."""
        if self._mesh_domain is None:
            xy = self.node_xy
            corners = xy[self.triangles]
            signed_area = 0.5 * (
                (corners[:, 1, 0] - corners[:, 0, 0]) * (corners[:, 2, 1] - corners[:, 0, 1])
                - (corners[:, 2, 0] - corners[:, 0, 0]) * (corners[:, 1, 1] - corners[:, 0, 1])
            )
            triangles = shapely.polygons(corners[np.abs(signed_area) > 1e-9])
            try:
                # Fast exact union for a set of polygons that only share edges (a triangulation)
                domain = shapely.coverage_union_all(triangles)
            except shapely.errors.GEOSException:
                domain = shapely.union_all(triangles)
            self._mesh_domain = shapely.make_valid(domain)
        return self._mesh_domain

    def _clip_cells_to_mesh(self, ids: np.ndarray, polygons: list[np.ndarray]) -> tuple[np.ndarray, list[np.ndarray]]:
        """Clip Voronoi cells to the footprint of the TIN.

        Enabled by default (``clip_cells_to_mesh``). Voronoi vertices are triangle circumcenters, and the
        circumcenter of a very flat triangle at the mesh boundary can lie far outside the mesh (hundreds of meters
        for a 10 m cell). tRIBS itself clips such cells when it computes their areas but writes the raw vertices to
        the _voi file, so without clipping such cells show up as long spikes beyond the basin in the rendering.

        Cells entirely inside the mesh are returned unchanged. Cells that reach outside are intersected with the
        mesh footprint; if that leaves several pieces the one containing the cell's node is kept. Cells that vanish
        are dropped.
        """
        domain = self.mesh_domain
        shapely.prepare(domain)
        cells = np.array([shapely.Polygon(ring) for ring in polygons], dtype=object)
        inside = shapely.contains(domain, cells)
        if inside.all():
            return ids, polygons

        nodes_xy = self.node_xy
        kept_ids, kept_polygons, clipped, dropped = [], [], 0, 0
        for node_index, ring, cell, is_inside in zip(ids, polygons, cells, inside):
            if is_inside:
                kept_ids.append(node_index)
                kept_polygons.append(ring)
                continue
            piece = shapely.make_valid(cell).intersection(domain)
            parts = [g for g in getattr(piece, 'geoms', [piece]) if isinstance(g, shapely.Polygon) and not g.is_empty]
            if len(parts) > 1:
                node_point = shapely.Point(nodes_xy[node_index])
                containing = [g for g in parts if g.covers(node_point)]
                parts = containing if containing else [max(parts, key=lambda g: g.area)]
            new_ring = self._clean_ring(np.asarray(parts[0].exterior.coords)[:-1]) if parts else None
            if new_ring is None:
                dropped += 1
                continue
            clipped += 1
            kept_ids.append(node_index)
            kept_polygons.append(new_ring)

        log.info(
            f"Clipped {clipped} Voronoi cells to the mesh footprint"
            + (f" and dropped {dropped} cells that lie outside of it" if dropped else "") + "."
        )
        return np.array(kept_ids, dtype=np.int64), kept_polygons

    def _resolve_voi_file(self, voi_file: Path | str = None) -> Path | None:
        """Determine which _voi file to use, if any."""
        if voi_file is not None:
            voi_path = Path(voi_file)
            if not voi_path.exists():
                raise FileNotFoundError(f"voi file does not exist: {voi_path}")
            return voi_path
        default_voi_path = Path(f"{str(self.mesh_basename)}_voi")
        if default_voi_path.exists():
            return default_voi_path
        return None

    @staticmethod
    def read_voi_file(voi_path: Path | str) -> tuple[np.ndarray, np.ndarray, list[np.ndarray]]:
        """Parse a tRIBS ``*_voi`` Voronoi polygon file.

        The file is written by tRIBS (``tCOutput::WriteNodeData``) once at the start of a run and contains, for every
        active (non-boundary) node::

            <node id>,<node x>,<node y>
            <vertex x>,<vertex y>      (one line per Voronoi vertex, counter-clockwise, first vertex not repeated)
            ...
            END

        The file is terminated with an additional ``END`` line.

        Args:
            voi_path: Path to the _voi file.

        Returns:
            Node IDs (C,), node centers (C, 2), and list of C polygon vertex arrays (k, 2).
        """
        ids, centers, polygons = [], [], []
        current_id = None
        current_center = None
        current_vertices = []

        with open(voi_path, 'r') as voi_file:
            for line_number, line in enumerate(voi_file, start=1):
                line = line.strip()
                if not line:
                    continue
                if line == 'END':
                    if current_id is None:
                        # Two ENDs in a row: end of file
                        break
                    ids.append(current_id)
                    centers.append(current_center)
                    polygons.append(np.array(current_vertices, dtype=np.float64).reshape(-1, 2))
                    current_id, current_center, current_vertices = None, None, []
                    continue

                parts = line.split(',')
                if len(parts) == 3:
                    current_id = int(float(parts[0]))
                    current_center = (float(parts[1]), float(parts[2]))
                elif len(parts) == 2:
                    if current_id is None:
                        raise ValueError(f"{voi_path}:{line_number}: vertex found before a polygon header line.")
                    current_vertices.append((float(parts[0]), float(parts[1])))
                else:
                    raise ValueError(f"{voi_path}:{line_number}: unexpected line: {line!r}")

        if current_id is not None:
            # File ended without a trailing END: keep the last polygon anyway
            ids.append(current_id)
            centers.append(current_center)
            polygons.append(np.array(current_vertices, dtype=np.float64).reshape(-1, 2))

        return np.array(ids, dtype=np.int64), np.array(centers, dtype=np.float64).reshape(-1, 2), polygons

    def _validate_voi_cells(
        self, ids: np.ndarray, centers: np.ndarray, polygons: list[np.ndarray]
    ) -> tuple[np.ndarray, list[np.ndarray]]:
        """Check that the cells of a _voi file belong to this mesh and drop degenerate cells."""
        if len(ids) == 0:
            raise ValueError(f"No Voronoi cells found in {self.voi_file}.")

        if ids.min() < 0 or ids.max() >= len(self.nodes):
            raise ValueError(
                f"Voronoi file {self.voi_file} references node IDs outside of the mesh "
                f"(IDs {ids.min()}-{ids.max()}, mesh has {len(self.nodes)} nodes)."
            )

        # tRIBS node IDs are the row indices of the .nodes file, so the cell centers must coincide with the nodes.
        center_errors = np.hypot(centers[:, 0] - self.node_xy[ids, 0], centers[:, 1] - self.node_xy[ids, 1])
        mismatched = int((center_errors > self.VOI_CENTER_TOLERANCE).sum())
        if mismatched:
            raise ValueError(
                f"Voronoi file {self.voi_file} does not match mesh {self.mesh_basename}: {mismatched} of {len(ids)} "
                f"cell centers are more than {self.VOI_CENTER_TOLERANCE} m from the node with the same ID."
            )

        valid_ids, valid_polygons = [], []
        for cell_id, polygon in zip(ids, polygons):
            polygon = self._clean_ring(polygon)
            if polygon is None:
                log.warning(f"Skipping degenerate Voronoi cell for node {cell_id} (fewer than 3 distinct vertices).")
                continue
            valid_ids.append(cell_id)
            valid_polygons.append(polygon)

        return np.array(valid_ids, dtype=np.int64), valid_polygons

    def _active_node_indices(self) -> np.ndarray:
        """Indices of the active (interior and stream) nodes, i.e. the nodes that have Voronoi cells."""
        return np.array(
            [i for i, code in enumerate(self.boundary_types) if code in self.ACTIVE_BOUNDARY_CODES], dtype=np.int64
        )

    @staticmethod
    def _circumcenters(triangle_points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Compute the circumcenters of triangles.

        Args:
            triangle_points: (m, 3, 2) array of triangle vertex coordinates.

        Returns:
            (m, 2) array of circumcenters and (m,) boolean mask of the non-degenerate triangles.
        """
        a, b, c = triangle_points[:, 0], triangle_points[:, 1], triangle_points[:, 2]
        d = 2.0 * (a[:, 0] * (b[:, 1] - c[:, 1]) + b[:, 0] * (c[:, 1] - a[:, 1]) + c[:, 0] * (a[:, 1] - b[:, 1]))
        valid = np.abs(d) > 1e-12
        d_safe = np.where(valid, d, 1.0)
        a2 = (a ** 2).sum(axis=1)
        b2 = (b ** 2).sum(axis=1)
        c2 = (c ** 2).sum(axis=1)
        ux = (a2 * (b[:, 1] - c[:, 1]) + b2 * (c[:, 1] - a[:, 1]) + c2 * (a[:, 1] - b[:, 1])) / d_safe
        uy = (a2 * (c[:, 0] - b[:, 0]) + b2 * (a[:, 0] - c[:, 0]) + c2 * (b[:, 0] - a[:, 0])) / d_safe
        centers = np.column_stack((ux, uy))
        centers[~valid] = np.nan
        return centers, valid

    def _node_triangles(self) -> list[list[int]]:
        """List of the indices of the triangles incident to each node."""
        node_triangles = [[] for _ in range(len(self.nodes))]
        for triangle_index, triangle in enumerate(self.triangles):
            for vertex in triangle:
                node_triangles[int(vertex)].append(triangle_index)
        return node_triangles

    @staticmethod
    def _clean_ring(ring: np.ndarray, tolerance: float = 1e-6) -> np.ndarray | None:
        """Remove consecutive duplicate vertices from a ring and make it counter-clockwise.

        Returns:
            Cleaned (k, 2) ring or None if fewer than 3 distinct vertices remain.
        """
        ring = np.asarray(ring, dtype=np.float64).reshape(-1, 2)
        if len(ring) == 0:
            return None
        distinct = np.hypot(*(ring - np.roll(ring, 1, axis=0)).T) > tolerance
        ring = ring[distinct]
        if len(ring) < 3:
            return None
        signed_area = 0.5 * np.sum(ring[:, 0] * np.roll(ring[:, 1], -1) - np.roll(ring[:, 0], -1) * ring[:, 1])
        if signed_area < 0:
            ring = ring[::-1]
        return ring

    def compute_voronoi_from_tin(self) -> tuple[np.ndarray, list[np.ndarray]]:
        """Compute the Voronoi cell of every active node from the TIN.

        The vertices of the Voronoi cell of a node are the circumcenters of the triangles that share that node,
        ordered counter-clockwise around the node. This mirrors how tRIBS builds the cells that it writes to the
        ``*_voi`` file (tRIBS additionally repairs a small number of cells with degenerate triangles).

        Returns:
            Node IDs (C,) and list of C polygon vertex arrays (k, 2).
        """
        xy = self.node_xy
        centers, valid = self._circumcenters(xy[self.triangles])
        node_triangles = self._node_triangles()

        ids, polygons, skipped = [], [], []
        for node_index in self._active_node_indices():
            incident = [t for t in node_triangles[node_index] if valid[t]]
            vertices = centers[incident]
            angles = np.arctan2(vertices[:, 1] - xy[node_index, 1], vertices[:, 0] - xy[node_index, 0])
            ring = self._clean_ring(vertices[np.argsort(angles)]) if len(incident) >= 3 else None
            if ring is None:
                skipped.append(int(node_index))
                continue
            ids.append(node_index)
            polygons.append(ring)

        if skipped:
            # Typically active nodes sitting on the hull of the TIN or next to zero-area triangles
            listed = f"{skipped[:20]}{'...' if len(skipped) > 20 else ''}"
            log.warning(
                f"Skipped {len(skipped)} of {len(skipped) + len(ids)} active nodes without a well-defined Voronoi "
                f"cell (fewer than 3 distinct circumcenters). Node IDs: {listed}"
            )

        return np.array(ids, dtype=np.int64), polygons

    def _build_voronoi_geometry(self) -> dict:
        """Triangulate the Voronoi cells into a renderable surface.

        Every cell becomes a triangle fan around its node. Vertices are NOT shared between cells so that each cell
        can carry a single, uniform color. Cell vertices are placed on the TIN surface (elevation interpolated inside
        the TIN triangle that contains the vertex), and vertices shared by neighboring cells get exactly the same
        elevation, so the surface stays continuous across cell boundaries. The cell center gets the node elevation.

        A fan only covers its cell exactly when the node sees every edge from the inside. Where it does not (a node
        on or just outside the edge of its cell, or a clipped cell with a degenerate ring) a fan triangle would be
        reversed and overlap the neighboring cells, so the cell polygon is triangulated on its own instead (see
        ``_triangulate_ring``). The center vertex of such a cell is still stored, so every cell has ``k + 1``
        vertices, but no triangle uses it.

        Returns:
            Dictionary with ``positions`` (V, 3) float64 array in mesh coordinates, ``triangles`` (F, 3) uint32 array,
            and ``vertex_cell`` (V,) array with the index (into ``self.voronoi['ids']``) of the cell of each vertex.
        """
        if self._voronoi_geometry is not None:
            return self._voronoi_geometry

        separator()
        log.debug("Building Voronoi cell geometry...")
        nodes = np.column_stack((self.node_xy, self.nodes[:, 2].astype(np.float64)))
        cell_ids = self.voronoi['ids']
        polygons = self.voronoi['polygons']
        if len(polygons) == 0:
            raise ValueError(
                f"The mesh {self.mesh_basename} has no Voronoi cells to render: none of its nodes is an active "
                f"(interior or stream) node with a well-defined cell."
            )

        # Elevation of every ring vertex from the TIN surface (computed once for all cells so shared vertices match)
        ring_points = np.concatenate(polygons, axis=0)
        ring_nodes = np.repeat(cell_ids, [len(p) for p in polygons])
        ring_elevations = self._tin_surface_elevations(ring_points, ring_nodes)

        positions, faces, vertex_cell = [], [], []
        vertex_offset = 0
        ring_offset = 0
        without_fan = 0
        not_exact = 0
        for cell_index, (node_index, ring) in enumerate(zip(cell_ids, polygons)):
            node = nodes[node_index]
            k = len(ring)
            ring_z = ring_elevations[ring_offset:ring_offset + k]
            ring_offset += k

            positions.append(node[None, :])
            positions.append(np.column_stack((ring, ring_z)))
            center = vertex_offset
            first = vertex_offset + 1
            j = np.arange(k)
            ring_triangles = self._triangulate_ring(ring) if self._fan_is_reversed(node[:2], ring) else None
            if ring_triangles is not None:
                without_fan += 1
                faces.append(first + ring_triangles)
            else:
                not_exact += self._fan_is_reversed(node[:2], ring)
                faces.append(np.column_stack((np.full(k, center), first + j, first + (j + 1) % k)))
            vertex_cell.append(np.full(k + 1, cell_index))
            vertex_offset += k + 1

        self._voronoi_geometry = {
            'positions': np.concatenate(positions, axis=0),
            'triangles': np.concatenate(faces, axis=0).astype(np.uint32),
            'vertex_cell': np.concatenate(vertex_cell, axis=0),
        }
        log.debug(
            f"Voronoi geometry: {len(cell_ids)} cells, {len(self._voronoi_geometry['positions'])} vertices, "
            f"{len(self._voronoi_geometry['triangles'])} triangles."
        )
        if not_exact:
            log.warning(
                f"{not_exact} of {len(cell_ids)} Voronoi cells could not be triangulated exactly (zero-area or "
                f"self-intersecting cell polygon). They are drawn as a fan around their node, which may overlap the "
                f"neighboring cells."
            )
        if without_fan:
            log.info(
                f"Triangulated {without_fan} of {len(cell_ids)} Voronoi cells without their node: the node does not "
                f"see every edge of the cell from the inside."
            )
        return self._voronoi_geometry

    @classmethod
    def _fan_is_reversed(cls, center: np.ndarray, ring: np.ndarray) -> bool:
        """True if a triangle fan around ``center`` has a triangle wound against the ``ring`` (k, 2).

        A reversed triangle lies (partly) outside of the ring or over another triangle of the fan, so the fan does not
        cover the ring exactly.
        """
        ahead = np.roll(ring, -1, axis=0)
        areas = 0.5 * (
            (ring[:, 0] - center[0]) * (ahead[:, 1] - center[1]) - (ring[:, 1] - center[1]) * (ahead[:, 0] - center[0])
        )
        if areas.sum() < 0:  # Clockwise ring
            areas = -areas
        return bool((areas < cls.REVERSED_TRIANGLE_AREA).any())

    @staticmethod
    def _triangulate_ring(ring: np.ndarray) -> np.ndarray | None:
        """Triangulate a polygon using only its own vertices.

        Args:
            ring: (k, 2) vertices of the polygon, first vertex not repeated.

        Returns:
            (T, 3) array of indices into ``ring``, wound like the ring, or None if the polygon cannot be triangulated
            exactly (a zero-area or self-intersecting ring).
        """
        index_of = {(x, y): i for i, (x, y) in enumerate(ring.tolist())}
        try:
            triangles = shapely.constrained_delaunay_triangles(shapely.Polygon(ring))
        except shapely.errors.GEOSException:
            return None
        corners = shapely.get_coordinates(shapely.get_parts(triangles)).reshape(-1, 4, 2)[:, :3]
        vertices = [tuple(xy) for triangle in corners.tolist() for xy in triangle]
        if len(vertices) == 0 or any(xy not in index_of for xy in vertices):
            return None
        indices = np.array([index_of[xy] for xy in vertices], dtype=np.int64).reshape(-1, 3)

        def signed_areas(points):
            return 0.5 * (
                (points[:, 1, 0] - points[:, 0, 0]) * (points[:, 2, 1] - points[:, 0, 1])
                - (points[:, 2, 0] - points[:, 0, 0]) * (points[:, 1, 1] - points[:, 0, 1])
            )

        local = ring - ring[0]  # The shoelace formula loses its precision at UTM magnitudes
        ahead = np.roll(local, -1, axis=0)
        ring_area = 0.5 * np.sum(local[:, 0] * ahead[:, 1] - ahead[:, 0] * local[:, 1])
        if not np.isclose(np.abs(signed_areas(corners)).sum(), abs(ring_area), rtol=1e-6, atol=1e-6):
            return None  # The triangles do not tile the ring
        ring_is_ccw = ring_area >= 0
        flip = (signed_areas(corners) >= 0) != ring_is_ccw
        indices[flip] = indices[flip][:, ::-1]
        return indices

    def _tin_surface_elevations(self, points: np.ndarray, seed_nodes: np.ndarray) -> np.ndarray:
        """Elevation of x-y points on the TIN surface.

        Each point is located in the TIN triangle that contains it and its elevation is interpolated linearly
        (barycentric weights) from the triangle's nodes. The search is limited to the triangles around the given
        seed node of each point (the node of the Voronoi cell the point belongs to), first its immediate triangles,
        then their neighbors. A point that lies in none of them (outside the TIN, or a repaired Voronoi vertex) is
        projected onto the nearest candidate triangle so its elevation stays within the range of the surrounding
        nodes instead of being extrapolated. Points with identical coordinates get identical elevations.

        Args:
            points: (M, 2) x-y coordinates.
            seed_nodes: (M,) index of a mesh node close to each point.

        Returns:
            (M,) elevations.
        """
        nodes = np.column_stack((self.node_xy, self.nodes[:, 2].astype(np.float64)))
        triangles = self.triangles.astype(np.int64)
        node_triangles = self._node_triangles()

        # Collapse identical points so neighboring cells share vertex elevations exactly
        unique_points, inverse = np.unique(np.round(points, 4), axis=0, return_inverse=True)
        inverse = inverse.ravel()
        sharing_nodes = [set() for _ in range(len(unique_points))]
        for unique_index, node_index in zip(inverse, seed_nodes):
            sharing_nodes[unique_index].add(int(node_index))

        def one_ring(node_set):
            return {t for n in node_set for t in node_triangles[n]}

        def two_ring(node_set):
            ring = one_ring(node_set)
            return ring | one_ring({int(m) for t in ring for m in triangles[t]})

        def locate(point_indices, candidates_for):
            """Best (least outside) candidate triangle for each point: returns (point index, triangle, weights)."""
            pair_points, pair_triangles = [], []
            for u in point_indices:
                candidates = candidates_for(sharing_nodes[u])
                pair_points.extend([u] * len(candidates))
                pair_triangles.extend(candidates)
            if not pair_points:
                return np.array([], dtype=np.int64), np.array([], dtype=np.int64), np.empty((0, 3))
            pair_points = np.array(pair_points, dtype=np.int64)
            pair_triangles = np.array(pair_triangles, dtype=np.int64)
            p = unique_points[pair_points]
            a, b, c = (nodes[triangles[pair_triangles, i], :2] for i in range(3))
            det = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
            valid = np.abs(det) > 1e-12
            det = np.where(valid, det, 1.0)
            w1 = ((b[:, 0] - p[:, 0]) * (c[:, 1] - p[:, 1]) - (c[:, 0] - p[:, 0]) * (b[:, 1] - p[:, 1])) / det
            w2 = ((c[:, 0] - p[:, 0]) * (a[:, 1] - p[:, 1]) - (a[:, 0] - p[:, 0]) * (c[:, 1] - p[:, 1])) / det
            weights = np.column_stack((w1, w2, 1.0 - w1 - w2))
            outside = np.where(valid, -weights.min(axis=1), np.inf)  # <= 0 when the point is inside the triangle
            order = np.lexsort((outside, pair_points))
            first = np.r_[True, pair_points[order][1:] != pair_points[order][:-1]]
            best = order[first]
            best = best[np.isfinite(outside[best])]
            return pair_points[best], pair_triangles[best], weights[best]

        elevations = np.full(len(unique_points), np.nan)
        contained = np.zeros(len(unique_points), dtype=bool)

        def assign(point_indices, tri_indices, weights, only_contained):
            inside = weights.min(axis=1) >= -1e-9
            keep = inside if only_contained else np.ones(len(point_indices), dtype=bool)
            w = np.clip(weights[keep], 0.0, 1.0)  # Projection onto the triangle for points outside of it
            w /= w.sum(axis=1, keepdims=True)
            elevations[point_indices[keep]] = (nodes[triangles[tri_indices[keep]], 2] * w).sum(axis=1)
            contained[point_indices[keep][inside[keep]]] = True

        all_points = np.arange(len(unique_points))
        assign(*locate(all_points, one_ring), only_contained=True)
        remaining = all_points[~contained]
        if len(remaining):
            assign(*locate(remaining, two_ring), only_contained=False)
        missing = np.isnan(elevations)
        if missing.any():
            # No usable triangle around the point at all: fall back to the elevation of the cell's node
            for u in np.flatnonzero(missing):
                elevations[u] = nodes[next(iter(sharing_nodes[u])), 2]
        log.debug(
            f"TIN surface elevations: {len(unique_points)} unique points, {int((~contained).sum())} outside of the "
            f"TIN projected onto the nearest triangle."
        )
        return elevations[inverse]

    def _compute_vertex_normals(self, positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
        """Compute area-weighted vertex normals for an arbitrary triangle mesh in the given coordinate frame."""
        tris = positions[triangles]
        face_normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]).astype(np.float32)
        normals = np.zeros(positions.shape, dtype=np.float32)
        for corner in range(3):
            np.add.at(normals, triangles[:, corner], face_normals)
        return self._normalize_v3(normals)

    def _cell_elevations(self) -> list:
        """Elevation of the node of every Voronoi cell (the value used to color the bare mesh)."""
        return [float(z) for z in self.nodes[self.voronoi['ids'], 2]]

    def _output_file_variables(self, output_file: Path | str, output_variables: list = None) -> list:
        """Variables to visualize from an output file: the given ones, or every non-ID column of the file."""
        if output_variables is not None:
            return list(output_variables)
        return [v for v in self.data[output_file].keys() if v not in self.NON_VARIABLE_COLUMNS]

    def _variable_value_ranges(self, output_variables: list = None) -> dict:
        """Minimum and maximum of each output variable over the Voronoi cells of every output file.

        Returns:
            ``{variable: (min, max)}``. Variables without a single value (or missing from every file) are left out.
        """
        ranges = {}
        for output_file in self.output_files:
            for variable in self._output_file_variables(output_file, output_variables):
                cell_values = self._cell_values(output_file, variable)
                if cell_values is None:
                    continue
                values = np.array([v for v in cell_values if v is not None], dtype=np.float64)
                if len(values) == 0:
                    continue
                low, high = float(values.min()), float(values.max())
                if variable in ranges:
                    low, high = min(low, ranges[variable][0]), max(high, ranges[variable][1])
                ranges[variable] = (low, high)
        return ranges

    def add_derived_variable(self, name: str, terms: list) -> bool:
        """Add a variable computed from other columns: the sum of ``value * factor`` over ``terms``.

        Args:
            name: Name of the new variable. An output file that already has a column of that name keeps it.
            terms: ``[(column, factor), ...]``.

        Returns:
            Whether any output file got the variable. Only files that hold every column of ``terms`` do.
        """
        added = False
        for output_file in self.output_files:
            file_data = self.data[output_file]
            if name in file_data or not terms or any(column not in file_data for column, _ in terms):
                continue
            file_data[name] = sum(np.asarray(file_data[column], dtype=np.float64) * factor for column, factor in terms)
            self._cell_values_cache.pop((str(output_file), name), None)  # a lookup made before the column existed
            added = True
        return added

    def _output_files_in_time_order(self) -> list:
        """The output files sorted by the time stamp in their names; files without one come last, in the order given."""
        def time_order(indexed_file):
            index, output_file = indexed_file
            time_stamp = parse_output_file_name(output_file)
            return (time_stamp is None, time_stamp['total_hours'] if time_stamp else 0, index)

        return [output_file for _, output_file in sorted(enumerate(self.output_files), key=time_order)]

    def _unchanging_variables(self, output_variables: list = None) -> set:
        """The variables that do not change over the run: every cell keeps its value from one output file to the
        next, in every output file that holds the variable (land-use parameters such as ``VegFraction``, unless
        dynamic land use is on). Writing such a variable for every time step would repeat the same glTF file once
        per step. Variables in a single output file are left out: there is nothing to save.
        """
        first_values, file_count, changing = {}, {}, set()
        for output_file in self.output_files:
            for variable in self._output_file_variables(output_file, output_variables):
                cell_values = self._cell_values(output_file, variable)
                if cell_values is None or variable in changing:
                    continue
                file_count[variable] = file_count.get(variable, 0) + 1
                if variable not in first_values:
                    first_values[variable] = cell_values
                elif cell_values != first_values[variable]:
                    changing.add(variable)
        return {variable for variable in first_values if variable not in changing and file_count[variable] > 1}

    def _cell_values(self, output_file: Path | str, output_variable: str) -> list | None:
        """Look up the value of an output variable for every Voronoi cell, joined by node ID.

        Returns:
            List with one value (or None when the cell has no value) per cell in ``self.voronoi['ids']``, or None if
            the variable is not present in the output file.

        The result is cached per (output file, variable): the value range pass and the glTF pass of ``to_gltf``
        both need it, and the join (with its warnings about unknown IDs) should happen once.
        """
        cache_key = (str(output_file), output_variable)
        if cache_key in self._cell_values_cache:
            return self._cell_values_cache[cache_key]
        cell_values = self._join_cell_values(output_file, output_variable)
        self._cell_values_cache[cache_key] = cell_values
        return cell_values

    def _join_cell_values(self, output_file: Path | str, output_variable: str) -> list | None:
        """The uncached join behind ``_cell_values``."""
        file_data = self.data[output_file]
        if output_variable not in file_data:
            log.warning(f"Output variable {output_variable} not found in {output_file}.")
            return None

        values = np.asarray(file_data[output_variable], dtype=np.float64)
        if self.ID_COLUMN in file_data:
            row_ids = np.asarray(file_data[self.ID_COLUMN]).astype(np.int64)
        else:
            log.warning(
                f"Output file {output_file} has no {self.ID_COLUMN} column. Assuming rows are ordered by node ID."
            )
            row_ids = np.arange(len(values), dtype=np.int64)

        # Map node ID -> value (NaN for nodes without a row)
        value_by_node = np.full(len(self.nodes), np.nan, dtype=np.float64)
        in_range = (row_ids >= 0) & (row_ids < len(self.nodes))
        if not in_range.all():
            log.warning(
                f"Ignoring {int((~in_range).sum())} rows of {output_file} with node IDs outside of the mesh."
            )
        value_by_node[row_ids[in_range]] = values[in_range]

        cell_values = value_by_node[self.voronoi['ids']]
        return [None if np.isnan(v) else float(v) for v in cell_values]

    def to_gltf(
        self,
        gltf_path: Path | str,
        to_epsg: int = 4326,
        z_offset: float = 0.0,
        output_variables=None,
        color_ramp_file=None,
        generate_legend=False,
        binary=True,
        variable_labels=None,
    ) -> dict:
        """Write mesh to glTF file.

        Args:
            gltf_path: Path to glTF file that will be written, without extension (e.g.: /path/to/out).
            to_epsg: EPSG code of the coordinate system used by the glTF file (e.g. 4326).
            z_offset: Offset to add to z values. Defaults to 0.
            output_variables: List of output variables to visualize. Defaults to None.
            color_ramp_file: Path to color ramp file. Defaults to None.
            generate_legend: Generate a legend for the glTF file. Defaults to False.
            binary: Write binary glTF (``.glb``, default). If False, write JSON glTF (``.gltf``) with the buffers
                and the color ramp image embedded as base64 data URIs (about a third larger).
            variable_labels: Optional ``{variable: {'title': str, 'factor': float}}`` for the legends: the title is
                drawn above the legend and the tick values are the file values times ``factor`` (display units).
                Cells are colored by display value: with a negative ``factor`` the color ramp is reversed, so the
                colors match the legend. The ``min``/``max`` in ``files`` are always in file units.

        Returns:
            Dictionary with metadata about the generated glTF files::

                {
                    'origin': [lon, lat, z],
                    'extents': [min_x, min_y, max_x, max_y],
                    'files': [
                        {'variable': 'Mu', 'output_file': '/out/salas.0010_00d', 'hours': 10, 'kind': 'd',
                         'gltf': '/path/to/out_salas-0010_00d_Mu.glb', 'legend': '/path/to/out_Mu_legend.png' or None,
                         'min': 0.1, 'max': 0.9},
                        ...
                    ],
                }

            ``files`` has one entry per variable and output file, in time order. For the bare mesh (no output
            files) the single entry has ``variable='Elevation'`` and ``output_file``, ``hours`` and ``kind`` set to
            None. ``min`` and ``max`` are the value range the colors of the file are scaled to (None when the
            variable has no values), so a client can label its own legend.

            The colors of an output variable are scaled to its minimum and maximum over all output files, so the
            same value has the same color in every time step and one legend (``<gltf_path>_<variable>_legend.png``)
            serves all of a variable's time steps. The bare mesh is scaled to its own elevation range.

            A variable that does not change from one output file to the next (see ``_unchanging_variables``) is
            written once, for its earliest time step: it still has a ``files`` entry per output file, and they all
            name that one glTF file.
        """
        self.data  # Ensure data is loaded
        generated_files = []
        extension = self.GLB_EXTENSION if binary else self.GLTF_EXTENSION

        to_epsg = int(to_epsg) if isinstance(to_epsg, str) else to_epsg

        model_center, crs_center = self._compute_centers()
        min_x, min_y, _, max_x, max_y, _ = self._compute_model_bounds()
        # expand bounding box by 10%
        percentage = 0.25
        min_x -= (max_x - min_x) * percentage
        min_y -= (max_y - min_y) * percentage
        max_x += (max_x - min_x) * percentage
        max_y += (max_y - min_y) * percentage
        model_extents = [min_x, min_y, max_x, max_y]

        # Output variables (and the bare mesh, colored by elevation) are rendered on the Voronoi cells.
        geometry = self._build_voronoi_geometry()
        origin_location, localized_cells = self._localize_crs(to_epsg=to_epsg, points=geometry['positions'])
        localized_cells = self._to_nue(localized_cells, z_offset=z_offset)
        cell_normals = self._compute_vertex_normals(localized_cells, geometry['triangles'])

        if color_ramp_file is None:
            color_ramp_file = self.DEFAULT_COLOR_RAMP_FILE

        log.debug("Saving glTF file...")
        if len(self.output_files) == 0:
            gltf, variable_data = self._build_voronoi_gltf(
                localized_cells, cell_normals, cell_values=self._cell_elevations(), color_ramp_file=color_ramp_file,
                binary=binary,
            )
            gltf = self._set_materials(gltf)
            gltf_file_path = Path(f'{gltf_path}{extension}')
            gltf.save(str(gltf_file_path))
            legend_path = None
            if generate_legend:
                legend_path = str(gltf_file_path)[:-len(extension)] + '_legend.png'
                self._generate_legend_for_values(variable_data, legend_path, color_ramp_file)
            valid_values = [x for x in variable_data if x is not None]
            value_range = (float(min(valid_values)), float(max(valid_values))) if valid_values else (None, None)
            generated_files.append(dict(
                variable=self.ELEVATION_VARIABLE, output_file=None, hours=None, kind=None,
                gltf=str(gltf_file_path), legend=legend_path, min=value_range[0], max=value_range[1],
            ))
        else:
            # Colors are scaled per variable over every output file (time step), not per file, so values keep the
            # same color as the time steps animate and one legend serves the whole series.
            value_ranges = self._variable_value_ranges(output_variables)
            unchanging = self._unchanging_variables(output_variables)
            shared_gltf_paths = {}  # unchanging variable -> the one glTF file written for it
            # Earliest time step first, so the one file of an unchanging variable is that of its earliest time step
            # and the entries are in a stable order (the order clients list the variables in).
            for output_file in self._output_files_in_time_order():
                # Get the file basename and clean out special characters
                basefile_name = os.path.basename(output_file).replace('.', '-')
                time_stamp = parse_output_file_name(output_file)
                if time_stamp is None:
                    log.warning(f"Could not parse a time stamp out of output file name: {output_file}")
                for variable in self._output_file_variables(output_file, output_variables):
                    factor = (variable_labels or {}).get(variable, {}).get('factor', 1.0)
                    value_range = value_ranges.get(variable)
                    # A constant variable sits at the bottom of the ramp and of its legend, whatever the factor
                    reverse = factor < 0 and value_range is not None and value_range[0] != value_range[1]
                    gltf_file_path = None
                    if self._cell_values(output_file, variable) is not None:  # this file has the variable
                        gltf_file_path = shared_gltf_paths.get(variable)
                    if gltf_file_path is None:
                        gltf_file_path = Path(f'{gltf_path}_{basefile_name}_{variable}{extension}')
                        gltf, _ = self._build_voronoi_gltf(
                            localized_cells, cell_normals, output_file, variable, color_ramp_file=color_ramp_file,
                            binary=binary, value_range=value_range, reverse=reverse,
                        )
                        if gltf is not None:
                            gltf = self._set_materials(gltf)
                            separator()
                            log.debug("Saving glTF file...")
                            gltf.save(str(gltf_file_path))
                            if variable in unchanging:
                                shared_gltf_paths[variable] = gltf_file_path
                        else:
                            gltf_file_path = None
                    if gltf_file_path is not None:
                        value_range = value_ranges.get(variable, (None, None))
                        generated_files.append(dict(
                            variable=variable,
                            output_file=str(output_file),
                            hours=time_stamp['total_hours'] if time_stamp else None,
                            kind=time_stamp['kind'] if time_stamp else None,
                            gltf=str(gltf_file_path),
                            legend=None,
                            min=value_range[0],
                            max=value_range[1],
                        ))

            if generate_legend:  # One legend per variable, spanning its range over all time steps
                for variable in dict.fromkeys(f['variable'] for f in generated_files):
                    legend_path = f'{gltf_path}_{variable}_legend.png'
                    if variable not in value_ranges:
                        log.warning(f"No values to generate a legend from. Skipping legend: {legend_path}")
                        continue
                    log.debug(f"Generating legend: {legend_path}")
                    spec = (variable_labels or {}).get(variable, {})
                    # Display units, low to high (the cells of a negative factor are colored in reverse to match)
                    low, high = sorted(v * spec.get('factor', 1.0) for v in value_ranges[variable])
                    self._generate_legend(low, high, legend_path, color_ramp_file, title=spec.get('title'))
                    for entry in generated_files:
                        if entry['variable'] == variable:
                            entry['legend'] = legend_path

        separator()
        log.info(f"Successfully created glTF: {str(gltf_path)}")
        log.debug(f"Pre-localization Location: {origin_location}")
        log.debug(f"Real-world Model Center Location: {model_center}")
        log.debug(f"Real-world CRS Center Location: {crs_center}")
        meta = dict(
            origin=model_center,
            extents=model_extents,
            files=generated_files,
        )
        return meta

    def _get_array_min_max(self, array: np.ndarray) -> tuple:
        """Get min and max values of an array."""
        min_x, max_x = array[:, 0].min(), array[:, 0].max()
        min_y, max_y = array[:, 1].min(), array[:, 1].max()
        min_z, max_z = array[:, 2].min(), array[:, 2].max()
        return min_x, max_x, min_y, max_y, min_z, max_z

    def _summarize_array(self, array: np.ndarray) -> None:
        """Print summary of given array."""
        log.debug(f"Shape: {array.shape}")
        log.debug(f"Dtype: {array.dtype}")
        min_x, max_x, min_y, max_y, min_z, max_z = self._get_array_min_max(array)
        log.debug(f"X: min={min_x}, max={max_x}")
        log.debug(f"Y: min={min_y}, max={max_y}")
        log.debug(f"Z: min={min_z}, max={max_z}")

    def _read_mesh_arrays(self, mesh_basename: Path) -> tuple:
        """Read mesh files and return the nodes (float64), triangles and node boundary types."""
        log.info(f"Reading tRIBS mesh files for: {mesh_basename}...")
        nodes_path = Path(f"{str(mesh_basename)}.nodes")
        z_path = Path(f"{str(mesh_basename)}.z")
        tri_path = Path(f"{str(mesh_basename)}.tri")

        assert nodes_path.exists, f"nodes file does not exist: {nodes_path}"
        assert z_path.exists, f"z file does not exist: {z_path}"
        assert tri_path.exists, f"tri file does not exist: {tri_path}"

        log.info(f"Found the tRIBS mesh files: {nodes_path}, {z_path}, {tri_path}")

        with open(nodes_path, "r") as nodes_file, open(z_path, "r") as z_file:
            # Skip header row
            next(nodes_file)
            next(z_file)

            # Read count row
            nodes_count = int(nodes_file.readline().strip())
            z_count = int(z_file.readline().strip())
            assert nodes_count == z_count, "nodes and z files have different counts."

            # Read nodes
            nodes_list = []
            boundary_types = []
            for node_row, z_row in zip(nodes_file, z_file):
                x, y, _edge_id, _boundary = node_row.split()  # TODO: create edge_id and boundary arrays
                z = z_row.strip()
                boundary_types.append(_boundary)
                nodes_list.append([float(x), float(y), float(z)])

            assert len(nodes_list) == nodes_count, "nodes file has incorrect count."

            # Create nodes array
            nodes = np.array(nodes_list, dtype=np.float64)

        # Read triangles
        with open(tri_path, 'r') as tri_file:
            # Skip header row
            next(tri_file)

            # Read count row
            tri_list = []
            tri_count = int(tri_file.readline().strip())

            # Read triangles
            for tri_row in tri_file:
                v1, v2, v3, _n1, _n2, _n3, _e1, _e2, _e3 = tri_row.split()  # TODO: create n and e arrays
                tri_offset = 0
                tri_list.append([int(v1) - tri_offset, int(v2) - tri_offset, int(v3) - tri_offset])

            assert len(tri_list) == tri_count, "tri file has incorrect count."

            # Create triangles array
            triangles = np.array(tri_list, dtype=np.uint32)

        return nodes, triangles, boundary_types

    def _parse_output_data(self) -> tuple:
        """Read output files and return data arrays."""
        separator()
        for output_basename in self.output_files:
            log.info(f"Reading output files for: {output_basename}...")
            self.data[output_basename] = {}
            with open(output_basename) as output_file:
                log.info(f"Reading output file: {output_basename}...")
                reader = csv.reader(output_file)
                # Some tRIBS builds pad header names with spaces (e.g. "VegFraction "), which would otherwise leak
                # into the glTF file names.
                header = [h.strip() for h in next(reader)]
                colmap = dict(zip(header, range(len(header))))
            file_data = np.array(np.loadtxt(output_basename, delimiter=",", skiprows=1))
            for header, col in colmap.items():
                self.data[output_basename][header] = file_data[:, col]

    def _normalize_v3(self, vector: np.ndarray) -> np.ndarray:
        """Normalize a numpy array of 3 component vectors shape=(n,3)."""
        lens = np.sqrt(vector[:, 0]**2 + vector[:, 1]**2 + vector[:, 2]**2)
        vector[:, 0] = np.divide(vector[:, 0], lens, out=np.zeros_like(vector[:, 0]), where=lens != 0)
        vector[:, 1] = np.divide(vector[:, 1], lens, out=np.zeros_like(vector[:, 1]), where=lens != 0)
        vector[:, 2] = np.divide(vector[:, 2], lens, out=np.zeros_like(vector[:, 2]), where=lens != 0)
        return vector

    def _reproject_nodes(self, nodes: np.ndarray, from_epsg: int, to_epsg: int = 4978) -> np.ndarray:
        """Reporject nodes from from_epsg to to_epsg.

            Args:
                nodes: Array of 3D node coordinates.
                from_epsg: EPSG code of the source coordinate system.
                to_epsg: EPSG code of the target coordinate system. Defaults to ECEF (EPSG:4978).

            Returns:
                Array of reprojected 3D node coordinates.
        """
        from_crs = CRS.from_epsg(from_epsg).to_3d()
        to_crs = CRS.from_epsg(to_epsg).to_3d()
        separator()
        log.debug(f"Transforming nodes from EPSG:{from_epsg} to EPSG:{to_epsg}...")
        log.debug(f"FROM CRS: {repr(from_crs)}")
        log.debug(f"TO CRS: {repr(to_crs)}")
        transformer = Transformer.from_crs(from_crs, to_crs, always_xy=True)
        fx, fy, fz = transformer.transform(nodes[:, 0], nodes[:, 1], nodes[:, 2])
        t_nodes = np.dstack((fx, fy, fz))[0].astype(np.float32)

        log.debug("Pre Transformation Summary:")
        log.debug(f"CRS: {from_crs.name}")
        self._summarize_array(nodes)
        log.debug("Post Transformation Summary:")
        log.debug(f"CRS: {to_crs.name}")
        self._summarize_array(t_nodes)
        assert t_nodes.shape == nodes.shape, "Transformed nodes array has incorrect shape."
        assert t_nodes.dtype == np.float32, "Transformed nodes array has incorrect dtype."
        return t_nodes, to_epsg

    def _localize_crs(self, to_epsg: int = 4326, points: np.ndarray = None) -> tuple[list, np.ndarray]:
        """Localize coordinates to an origin at the center of the mesh.

        Args:
            to_epsg: EPSG code of the target coordinate system. Defaults to WGS84 (EPSG:4326).
            points: (n, 3) array of points (in mesh coordinates) to localize. Defaults to the mesh nodes. The origin
                is always the center of the mesh nodes so that all geometry of a mesh shares the same origin.

        Returns:
            Origin location in WGS84 lon-lat coordinates.
            Localized points array (float32).
        """
        separator()
        log.debug("Normalizing nodes...")
        xstat = np.mean(self.nodes[:, 0])
        ystat = np.mean(self.nodes[:, 1])
        zstat = np.mean(self.nodes[:, 2])
        log.debug(f"Mean X, Y, Z: {xstat}, {ystat}, {zstat}")
        origin_location = [xstat, ystat, zstat]
        points = self.nodes if points is None else points
        l_nodes = (points - origin_location).astype(np.float32)
        log.debug("Pre Localization Summary:")
        self._summarize_array(points)
        log.debug("Post Localization Summary:")
        self._summarize_array(l_nodes)
        assert l_nodes.shape == points.shape, "Localized nodes array has incorrect shape."
        from_crs = CRS.from_epsg(self.mesh_epsg).to_3d()
        to_crs = CRS.from_epsg(to_epsg).to_3d()
        transformer = Transformer.from_crs(from_crs, to_crs, always_xy=True)
        origin_location = list(transformer.transform(origin_location[0], origin_location[1], origin_location[2]))
        return origin_location, l_nodes

    def _to_nue(self, nodes: np.ndarray, z_offset: float = 0) -> np.ndarray:
        """Rearrange axes to be compatible with Cesium North Up East tangent plane transformation.

        Args:
            nodes: Array of 3D node coordinates.
            z_offset: Offset to add to z values. Defaults to 0.
        """
        separator()
        log.debug("Converting to NUE coordinates...")
        self._summarize_array(nodes)
        x = nodes[:, 0]
        y = nodes[:, 1]
        z = nodes[:, 2] + z_offset
        nue_nodes = np.dstack((z, x, y))[0]
        self._summarize_array(nue_nodes)
        assert nue_nodes.shape == nodes.shape, "NUE nodes array has incorrect shape."
        assert nue_nodes.dtype == np.float32, "NUE nodes array has incorrect dtype."
        return nue_nodes

    def _compute_model_bounds(self, to_epsg: int = 4326) -> tuple:
        """Compute the bounding box of the model in WGS84 coordinates.

        Args:
            to_epsg: EPSG code of the target coordinate system. Defaults to WGS84 (EPSG:4326).

        Returns:
            Bounding box of the model in WGS84 coordinates.
        """
        separator()
        log.debug("Computing model bounds...")
        min_x, max_x, min_y, max_y, min_z, max_z = self._get_array_min_max(self.nodes)
        from_crs = CRS.from_epsg(self.mesh_epsg).to_3d()
        to_crs = CRS.from_epsg(to_epsg).to_3d()
        transformer = Transformer.from_crs(from_crs, to_crs, always_xy=True)
        min_x, min_y, min_z = transformer.transform(min_x, min_y, min_z)
        max_x, max_y, max_z = transformer.transform(max_x, max_y, max_z)
        log.debug(f"Model Bounds (UTM): [{min_x}, {min_y}, {min_z}] - [{max_x}, {max_y}, {max_z}]")

        arr = [min_x, min_y, min_z, max_x, max_y, max_z]
        if float('inf') in arr or float('-inf') in arr:
            raise ValueError(
                f"Projection Error: Could not transform coordinates from EPSG:{self.mesh_epsg} (given) to "
                f"EPSG:{to_epsg}. Try using a projection that is compatible with EPSG:{to_epsg}."
            )

        return min_x, min_y, min_z, max_x, max_y, max_z

    def _compute_centers(self, to_epsg: int = 4326) -> tuple:
        """Compute center of nodes array and center of SRID in WGS84 coordinates.

        Args:
            to_epsg: EPSG code of the target coordinate system. Defaults to WGS84 (EPSG:4326).

        Returns:
            Center of mesh nodes array in to_srid coordinates.
            Center of SRID in to_srid coordinates.
        """
        separator()
        log.debug("Computing centers...")
        from_crs = CRS.from_epsg(self.mesh_epsg).to_3d()
        to_crs = CRS.from_epsg(to_epsg).to_3d()
        transformer = Transformer.from_crs(from_crs, to_crs, always_xy=True)
        # Compute Center of Nodes
        ncx = np.mean(self.nodes[:, 0])
        ncy = np.mean(self.nodes[:, 1])
        ncz = np.mean(self.nodes[:, 2])
        log.debug(f"Center of Nodes (UTM): [{ncx}, {ncy}, {ncz}]")
        ncx, ncy, ncz = transformer.transform(ncx, ncy, ncz)
        log.debug(f"Center of Nodes (WGS84): [{ncx}, {ncy}, {ncz}]")

        if float('inf') in [ncx, ncy, ncz] or float('-inf') in [ncx, ncy, ncz]:
            raise ValueError(
                f"Projection Error: Could not transform coordinates from EPSG:{self.mesh_epsg} (given) to "
                f"EPSG:{to_epsg}. Try using a projection that is compatible with EPSG:{to_epsg}."
            )

        # Compute Origin of Given Coordinate System
        scx, scy, scz = transformer.transform(0, 0, 0)
        log.debug(f"Origin of CRS (WGS84): [{scx}, {scy}, {scz}]")

        if float('inf') in [scx, scy, scz] or float('-inf') in [scx, scy, scz]:
            raise ValueError(
                f"Projection Error: Could not transform coordinates from EPSG:{self.mesh_epsg} (given) to "
                f"EPSG:{to_epsg}. Try using a projection that is compatible with EPSG:{to_epsg}."
            )

        return [ncx, ncy, ncz], [scx, scy, scz]

    def _values_to_texcoords(self, values, value_range: tuple = None, reverse: bool = False) -> np.ndarray:
        """Convert raw values (None for no value) to texture coordinates into the color ramp image.

        The color ramps are 256x256 images whose colors vary along the v (row) axis in the u=0 column and are fully
        transparent in the u=1 column, so a value maps to (0, normalized value) and "no value" maps to (1, 1).
        ``value_range`` is the (min, max) the values are normalized to; defaults to the range of the values.
        ``reverse`` runs the ramp from max to min instead, for variables whose display conversion factor is negative
        (their smallest raw value is their largest display value).
        """
        normalized = self._interpolate_array(values, value_range=value_range)
        if reverse:
            normalized = [1.0 - x if x is not None else None for x in normalized]
        return np.array([[0.0, x] if x is not None else [1.0, 1.0] for x in normalized], dtype=np.float32)

    def _build_voronoi_gltf(
        self,
        positions: np.ndarray,
        normals: np.ndarray,
        output_file: Path | str = None,
        output_variable: str = None,
        color_ramp_file: Path | str = None,  # Must be 256x256
        binary: bool = True,
        cell_values: list = None,
        value_range: tuple = None,
        reverse: bool = False,
    ) -> tuple[pygltflib.GLTF2 | None, list | None]:
        """Build glTF mesh of the Voronoi cells, each cell uniformly colored by one value.

        Args:
            positions: Localized (NUE) vertex positions from ``_build_voronoi_geometry``.
            normals: Vertex normals matching ``positions``.
            output_file: Output file (_00d/_00i) to take the values from (ignored when ``cell_values`` is given).
            output_variable: Column of the output file to visualize (ignored when ``cell_values`` is given).
            color_ramp_file: Path to the 256x256 color ramp image.
            binary: Prepare a binary glTF (.glb).
            cell_values: One value per cell in ``self.voronoi['ids']`` (None for no value). Used instead of an output
                file, e.g. the node elevations for the bare mesh.
            value_range: (min, max) the values are colored against, e.g. the range of the variable over all time
                steps. Defaults to the range of the values in this file.
            reverse: Color from the top of the ramp (min) to the bottom (max), see ``_values_to_texcoords``.

        Returns:
            glTF object and the list of raw cell values (None for cells without a value), or (None, None) if the
            variable is not in the output file.
        """
        separator()
        log.debug("Building glTF (Voronoi cells)...")
        if cell_values is None:
            cell_values = self._cell_values(output_file, output_variable)
            if cell_values is None:
                return None, None

        geometry = self._build_voronoi_geometry()
        cell_texcoords = self._values_to_texcoords(cell_values, value_range=value_range, reverse=reverse)
        vertex_texcoords = cell_texcoords[geometry['vertex_cell']]
        vertex_cell_ids = np.asarray(self.voronoi['ids'])[geometry['vertex_cell']]
        gltf = self._assemble_gltf(
            positions,
            geometry['triangles'],
            normals,
            vertex_texcoords,
            color_ramp_file,
            binary=binary,
            cell_ids=vertex_cell_ids,
        )
        return gltf, cell_values

    def _assemble_gltf(
        self,
        nodes: np.ndarray,
        triangles: np.ndarray,
        normals: np.ndarray,
        variable_data: np.ndarray,
        color_ramp_file: Path | str,  # Must be 256x256
        binary: bool = True,
        cell_ids: np.ndarray = None,
    ) -> pygltflib.GLTF2:
        """Assemble a glTF from vertex positions, triangle indices, vertex normals and vertex texture coordinates.

        Args:
            nodes: (V, 3) float32 vertex positions (localized, NUE axis order).
            triangles: (F, 3) uint32 triangle vertex indices.
            normals: (V, 3) float32 vertex normals.
            variable_data: (V, 2) float32 texture coordinates into the color ramp image.
            color_ramp_file: Path to the 256x256 color ramp image.
            binary: Prepare a binary glTF (.glb): the color ramp image is stored in the binary buffer and the buffer
                is kept binary. Otherwise the image is a base64 data URI and the buffer is converted to a data URI.
            cell_ids: (V,) node ID of the cell each vertex belongs to, stored as the ``_CELL_ID`` vertex attribute so
                the app can name the cell under the pointer. Stored as float32, since glTF allows unsigned ints only
                for indices: exact for IDs up to 2**24.
        """
        assert nodes.dtype == np.float32, "Vertex positions must be float32."
        assert len(normals) == len(nodes), "Normals and vertex positions have different lengths."
        assert len(variable_data) == len(nodes), "Texture coordinates and vertex positions have different lengths."
        assert cell_ids is None or len(cell_ids) == len(nodes), "Cell IDs and vertex positions have different lengths."
        triangles = np.ascontiguousarray(triangles, dtype=np.uint32)
        triangles_binary_blob = triangles.flatten().tobytes()
        nodes_binary_blob = np.ascontiguousarray(nodes).tobytes()
        normals_binary_blob = np.ascontiguousarray(normals, dtype=np.float32).tobytes()
        variable_data_blob = np.ascontiguousarray(variable_data, dtype=np.float32).tobytes()
        textures = []
        samplers = []
        images = []

        # Create accessors
        accessors = [
            pygltflib.Accessor(
                bufferView=0,
                componentType=pygltflib.UNSIGNED_INT,
                count=triangles.size,
                type=pygltflib.SCALAR,
                max=[int(triangles.max())],
                min=[int(triangles.min())],
            ),
            pygltflib.Accessor(
                bufferView=1,
                componentType=pygltflib.FLOAT,
                count=len(nodes),
                type=pygltflib.VEC3,
                max=nodes.max(axis=0).tolist(),
                min=nodes.min(axis=0).tolist(),
            ),
            pygltflib.Accessor(
                bufferView=2,
                componentType=pygltflib.FLOAT,
                count=len(normals),
                type=pygltflib.VEC3,
            ),
            pygltflib.Accessor(
                bufferView=3,
                componentType=pygltflib.FLOAT,
                count=len(variable_data),
                type=pygltflib.VEC2,
            ),
        ]

        # Create buffer views
        buffer_views = [
                pygltflib.BufferView(  # Flattened triangles array
                    buffer=0,
                    byteLength=len(triangles_binary_blob),
                    target=pygltflib.ELEMENT_ARRAY_BUFFER,
                ),
                pygltflib.BufferView(  # Node Locations
                    buffer=0,
                    byteOffset=len(triangles_binary_blob),
                    byteLength=len(nodes_binary_blob),
                    target=pygltflib.ARRAY_BUFFER,
                ),
                pygltflib.BufferView(  # Normals
                    buffer=0,
                    byteOffset=len(triangles_binary_blob) + len(nodes_binary_blob),
                    byteLength=len(normals_binary_blob),
                    target=pygltflib.ARRAY_BUFFER,
                ),
                pygltflib.BufferView(  # Texcoord Values
                    buffer=0,
                    byteOffset=len(triangles_binary_blob) + len(nodes_binary_blob) + len(normals_binary_blob),
                    byteLength=len(variable_data_blob),
                    target=pygltflib.ARRAY_BUFFER,
                )
            ]

        buffer_binary_blob = triangles_binary_blob + nodes_binary_blob + normals_binary_blob + variable_data_blob
        mesh_atts = pygltflib.Attributes(POSITION=1, NORMAL=2, TEXCOORD_0=3)

        if cell_ids is not None:
            if len(cell_ids) and np.max(cell_ids) > 2**24:
                raise ValueError(f'Cell IDs above {2**24} cannot be stored exactly as float32: {np.max(cell_ids)}.')
            cell_ids = np.ascontiguousarray(cell_ids, dtype=np.float32)
            cell_ids_blob = cell_ids.tobytes()
            accessors.append(
                pygltflib.Accessor(
                    bufferView=len(buffer_views),
                    componentType=pygltflib.FLOAT,
                    count=len(cell_ids),
                    type=pygltflib.SCALAR,
                    max=[float(cell_ids.max())],
                    min=[float(cell_ids.min())],
                )
            )
            buffer_views.append(
                pygltflib.BufferView(  # Cell IDs
                    buffer=0,
                    byteOffset=len(buffer_binary_blob),
                    byteLength=len(cell_ids_blob),
                    target=pygltflib.ARRAY_BUFFER,
                )
            )
            buffer_binary_blob += cell_ids_blob
            mesh_atts._CELL_ID = len(accessors) - 1

        samplers.append(pygltflib.Sampler(
            wrapS=pygltflib.CLAMP_TO_EDGE,
            wrapT=pygltflib.CLAMP_TO_EDGE,
        ))

        # Get Image
        with open(color_ramp_file, 'rb') as f:
            image_data = f.read()
        if binary:
            # Store the image in the binary buffer (4-byte aligned) and reference it through a buffer view
            padding = (-len(buffer_binary_blob)) % 4
            buffer_binary_blob += b'\x00' * padding
            buffer_views.append(pygltflib.BufferView(  # Color ramp image
                buffer=0,
                byteOffset=len(buffer_binary_blob),
                byteLength=len(image_data),
            ))
            buffer_binary_blob += image_data
            images.append(pygltflib.Image(bufferView=len(buffer_views) - 1, mimeType='image/png'))
        else:
            images.append(
                pygltflib.Image(uri=f'data:image/png;base64,{base64.b64encode(image_data).decode("utf-8")}', )
            )
        buffer_byte_length = len(buffer_binary_blob)
        textures.append(pygltflib.Texture(
            sampler=0,
            source=0,
        ))

        # Create Mesh
        meshes = [
            pygltflib.Mesh(
                primitives=[
                    pygltflib.Primitive(
                        attributes=mesh_atts,
                        indices=0,
                        material=0,
                        mode=pygltflib.TRIANGLES,
                    )
                ]
            )
        ]

        # Create buffers
        buffers = [pygltflib.Buffer(byteLength=buffer_byte_length)]

        gltf = pygltflib.GLTF2(
            scene=0,
            scenes=[pygltflib.Scene(nodes=[0])],
            nodes=[pygltflib.Node(mesh=0)],
            meshes=meshes,
            accessors=accessors,
            bufferViews=buffer_views,
            buffers=buffers,
            samplers=samplers,
            images=images,
            textures=textures,
        )
        gltf.set_binary_blob(buffer_binary_blob)
        if not binary:
            gltf.convert_buffers(pygltflib.BufferFormat.DATAURI)
        return gltf

    def _set_materials(self, gltf: pygltflib.GLTF2) -> None:
        """Set materials for the glTF mesh."""
        separator()
        log.debug("Setting materials...")
        log.debug(f"Materials before: {gltf.materials}")
        gltf.materials = [
            pygltflib.Material(
                name="tRIBS Base Material",
                doubleSided=True,
                alphaMode="MASK",
                pbrMetallicRoughness=pygltflib.PbrMetallicRoughness(
                    baseColorFactor=[1.0, 1.0, 1.0, 1.0],
                    baseColorTexture=pygltflib.TextureInfo(index=0, texCoord=0),
                    metallicFactor=0.0,
                    roughnessFactor=1.0,
                ),
                emissiveFactor=[0.0, 0.0, 0.0],
            ),
        ]
        log.debug(f"Materials after: {gltf.materials}")
        return gltf

    def _interpolate_array(self, arr, value_range: tuple = None):
        """Normalize values to [0, 1] over ``value_range`` (min, max), or over the values themselves when it is not
        given or either of its bounds is None.

        None values stay None. Values outside of ``value_range`` are clipped. When there is not a single finite
        value, every entry is None (the cells are drawn as "no value").
        """
        arr = np.array(arr)
        arr = np.where(arr == None, np.nan, arr).astype(np.float64)  # NOQA: E711 - arr is None does not work here.
        if not np.isfinite(arr).any():  # Nothing to normalize (e.g. a variable missing from every cell)
            return [None] * len(arr)
        if value_range is None or None in value_range:
            min_val = np.nanmin(arr)
            max_val = np.nanmax(arr)
        else:
            min_val, max_val = value_range

        range_val = max_val - min_val
        if range_val == 0:  # Prevent division by zero: constant values all map to the bottom of the ramp
            result = np.zeros_like(arr, dtype=np.float64)
            result[np.isnan(arr)] = np.nan
        else:
            result = np.clip((arr - min_val) / range_val, 0.0, 1.0)
        result = [x if not np.isnan(x) else None for x in result]  # Replace NaN values with None in the final array
        return result

    def _generate_legend_for_values(self, values, legend_path, image_path) -> bool:
        """Generate a legend spanning the range of the given values (ignoring None values).

        Returns:
            True if a legend was written, False if there were no values to build a legend from.
        """
        valid_values = [x for x in values if x is not None]
        if not valid_values:
            log.warning(f"No values to generate a legend from. Skipping legend: {legend_path}")
            return False
        log.debug(f"Generating legend: {legend_path}")
        self._generate_legend(min(valid_values), max(valid_values), legend_path, image_path)
        return True

    def _generate_legend(self, min_val, max_val, legend_path, image_path, title=None):
        """Draw a legend PNG of the color ramp ``image_path`` labelled from ``min_val`` to ``max_val``, with an optional
        ``title`` (e.g. "Root-zone soil moisture (% saturation)") above it."""
        # Open the image
        image = Image.open(image_path).rotate(90)
        gradient = np.array(image)

        if max_val - min_val == 0:
            max_val += 1

        # Create a figure and axis to plot the gradient
        fig, ax = plt.subplots(figsize=(6, 1))
        ax.imshow(gradient, aspect='auto')

        # Set the ticks and labels
        ticks = np.linspace(0, 1, 5)
        tick_labels = np.linspace(min_val, max_val, 5)
        ax.set_xticks(ticks * (gradient.shape[1] - 1))
        ax.set_xticklabels([f'{label:.2f}' for label in tick_labels])
        ax.set_yticks([])
        if title:
            ax.set_title(title, fontsize=10)

        # Save the figure as a PNG file
        plt.savefig(legend_path, bbox_inches='tight')
        plt.close()

    def _reassign_bad_z_values(self, nodes: np.array) -> np.array:
        """
        Reassigns Z values that are approaching NODATA values to the closest
        node in the array that does not have a Z value approaching NODATA.

        Bad Z values are defined as those less than -1e8, which is a common
        value used to indicate no data in tRIBS meshes.

        Args:
            nodes (np.array): NumPy array of nodes where the third column is
                the elevation.

        Returns:
            np.array: The modified NumPy array of nodes with updated elevations.
        """
        if nodes.shape[1] < 3:
            log.warning("Input array must have 3 columns (x, y, z). Returning original nodes.")
            return nodes

        updated_nodes_array = nodes.copy()  # Work on a copy to preserve original nodes

        bad_z_indices = np.where(updated_nodes_array[:, 2] < -1e8)[0]
        good_z_indices = np.where(updated_nodes_array[:, 2] >= -1e8)[0]

        if len(good_z_indices) == 0:
            log.warning("Warning: No points with valid Z values found. Returning original nodes.")
            return nodes

        for bad_index in bad_z_indices:
            target_point = updated_nodes_array[bad_index, :2]  # Get x, y of the bad point

            # Calculate squared Euclidean distances to all good points
            distances_sq = np.sum((updated_nodes_array[good_z_indices, :2] - target_point)**2, axis=1)

            # Find the index of the closest positive Z point nwithin the good indices
            closest_good_index_in_subset = np.argmin(distances_sq)

            # Get the actual index in the original array
            closest_good_index = good_z_indices[closest_good_index_in_subset]

            # Assign the Z value
            updated_nodes_array[bad_index, 2] = updated_nodes_array[closest_good_index, 2]

        return updated_nodes_array


def separator() -> None:
    """Log separator."""
    log.debug("=" * 100)


def main(args):  # pragma: no cover
    tribs_mesh = tRIBSMeshViz(
        args.mesh, args.srid, args.output_files, voi_file=args.voi, clip_cells_to_mesh=not args.no_clip,
    )
    tribs_mesh.to_gltf(args.gltf, output_variables=args.variables, generate_legend=args.legend)


def parse_args():  # pragma: no cover
    parser = argparse.ArgumentParser(description='Convert a tRIBS mesh to glTF for visualization in Cesium.')
    parser.add_argument('mesh', type=str, help='Basename path to mesh file (e.g.: /path/to/basename).')
    parser.add_argument('gltf', help='Path to glTF file that will be written (e.g.: /path/to/out).')
    parser.add_argument('srid', type=int, help='EPSG code of the coordinate system used by the mesh file (e.g. 26912).')
    parser.add_argument('-d', '--debug', default=False, action='store_true', help='Enable debug logging.')
    parser.add_argument('--voi', default=None, help='Path to the tRIBS _voi file (defaults to <mesh>_voi if present).')
    parser.add_argument(
        '-v', '--variables', action='append', default=None,
        help='Output variable to visualize; repeat the option for several (default: all).'
    )
    parser.add_argument('--legend', default=False, action='store_true', help='Also write legend images.')
    parser.add_argument(
        '--no-clip', default=False, action='store_true',
        help='Do not clip Voronoi cells to the mesh footprint (keeps the spikes flat boundary triangles produce).'
    )
    parser.add_argument('output_files', nargs='*', help='Output files (_00d/_00i) to read and visualize.')
    return parser.parse_args()


if __name__ == '__main__':  # pragma: no cover
    args = parse_args()
    logging.basicConfig(level=logging.INFO if not args.debug else logging.DEBUG, format='%(levelname)s: %(message)s')
    main(args)
