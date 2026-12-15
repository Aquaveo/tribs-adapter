"""Put the output of a tRIBS run in the shape the app reads: one serial-named file per output, and the mesh tRIBS
wrote with it in node ID order.

tRIBS numbers the nodes of the mesh itself: after reading the input mesh it sorts the nodes (``tFlowNet``,
``SortNodesByNetOrder`` and ``SortStreamNodes``) and renumbers them, for every OPTMESHINPUT but 9. Every node ID in
its output (``_voi``, ``_00d``/``_00i``, ``.pixel``, ``.qout``) is one of those, not a row of the input ``.nodes``
file. The mesh it writes with the output (``<OUTFILENAME>.nodes``, ``.edges``, ``.tri``, ``.z``) is the one the IDs
belong to.

A tRIBSpar run writes each output once per partition (``<name>.0``, ``<name>.1``, ...) and its mesh once, as
``<OUTFILENAME>.nodes.0`` etc., with the rows of nodes and edges in an order of its own: row ``i`` is not node ``i``.
The triangles still name their nodes and edges by ID, which is enough to give every row its ID back
(see ``write_output_mesh``).
"""
from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

log = logging.getLogger(__name__)

MESH_EXTENSIONS = ('.nodes', '.edges', '.tri', '.z')
VOI_SUFFIX = '_voi'

# <name>.<partition>, as tRIBSpar names the files of each partition
_PARTITION_FILE = re.compile(r'^(?P<name>.+)\.(?P<partition>\d+)$')
# Spatial output: <OUTFILENAME>.<hours>_<minutes>d (dynamic) or i (integrated)
_SPATIAL_TABLE = re.compile(r'\.\d{4,}_\d{2}[di]$')
# Files of one node or outlet: <OUTFILENAME><node>.pixel, <OUTHYDROFILENAME><node>.qout, and the control file
_SINGLE_PARTITION_SUFFIXES = ('.pixel', '.qout', '.cntrl')


def _partition_files(base: Path) -> dict[Path, list[Path]]:
    """The partition files whose name starts with ``base``, by the serial file they make up, in partition order."""
    by_target = {}
    if not base.parent.is_dir():
        return by_target
    for path in base.parent.iterdir():
        match = _PARTITION_FILE.match(path.name)
        if not path.is_file() or not path.name.startswith(base.name) or match is None:
            continue
        by_target.setdefault(path.with_name(match.group('name')), []).append((int(match.group('partition')), path))
    return {target: [path for _, path in sorted(parts)] for target, parts in by_target.items()}


def _merge_tables(parts: list[Path]) -> str:
    """One table of every partition's rows, by node ID, as a serial run writes it.

    The rows are kept as text, so every number stays as tRIBS wrote it. A node that more than one partition wrote
    the same row for is written once.

    Raises:
        ValueError: When the partitions do not have the same columns, a row has no ID, or a node has rows that
            differ.
    """
    header, rows = None, []
    for part in parts:
        lines = [line for line in part.read_text().splitlines() if line.strip()]
        if not lines:
            continue
        if header is None:
            header = lines[0]
        elif lines[0] != header:
            raise ValueError(f'{part.name} does not have the columns of {parts[0].name}.')
        rows.extend(lines[1:])
    if header is None:
        raise ValueError(f'{parts[0].name} and the other partition files are empty.')

    columns = [column.strip() for column in header.split(',')]
    if 'ID' in columns:
        rows = _rows_by_id(rows, columns.index('ID'), parts[0])
    return '\n'.join([header] + rows) + '\n'


def _rows_by_id(rows: list[str], id_column: int, first_part: Path) -> list[str]:
    """The rows in ID order, one for each ID."""
    by_id, repeated, differing = {}, 0, []
    for row in rows:
        try:
            node_id = int(row.split(',')[id_column])
        except (IndexError, ValueError) as e:
            raise ValueError(f'A row of {first_part.name} or another partition file has no node ID: {e}') from e
        if node_id not in by_id:
            by_id[node_id] = row
        elif by_id[node_id] == row:
            repeated += 1
        else:
            differing.append(node_id)
    if differing:
        some = ', '.join(str(node_id) for node_id in sorted(set(differing))[:5])
        raise ValueError(
            f'The partition files of {first_part.name} have rows that differ for {len(set(differing))} node(s) '
            f'(ID {some}).'
        )
    if repeated:
        log.warning(
            f'{repeated} row(s) of {first_part.name} and the other partition files are written by more than one '
            f'partition; each is kept once.'
        )
    return [by_id[node_id] for node_id in sorted(by_id)]


def _merge_voi(parts: list[Path]) -> str:
    """One _voi file of every partition's cells. Each file ends with an extra END line, which is written once."""
    blocks = []
    for part in parts:
        lines = part.read_text().splitlines()
        while lines and not lines[-1].strip():
            lines.pop()
        closed = lines and lines[-1].strip() == 'END' and (len(lines) == 1 or lines[-2].strip() == 'END')
        if closed:
            lines.pop()  # the END that closes the file (all a partition without cells has); a cell keeps its own
        blocks.extend(lines)
    return '\n'.join(blocks + ['END']) + '\n'


def merge_parallel_output(out_base: Path | str, hyd_base: Path | str | None = None) -> list[Path]:
    """Write the serial-named file of each tRIBSpar output in ``out_base``'s and ``hyd_base``'s folders: the files
    the app collects. A serial run has no partition files and nothing is written.

    - Spatial output (``_00d``, ``_00i``): the rows of every partition as tRIBS wrote them, ordered by ID.
    - ``_voi``: the cells of every partition.
    - ``.pixel``, ``.qout``: the file of the partition that wrote it (a node's file is written by the partition that
      holds the node). When more than one has it, the first partition's is kept.
    - ``.cntrl``: every partition writes one; the first partition's is kept.

    The partition files win: a serial-named file that is already there is written again from them, with a warning
    when that changes it (a file left by another run in the same folder; which run is the newer one cannot be told).
    The mesh files are not merged here: tRIBSpar writes them once (``.0``), see ``write_output_mesh``.

    Args:
        out_base: The OUTFILENAME of the run, as a path.
        hyd_base: The OUTHYDROFILENAME of the run, as a path.

    Returns:
        The files written.
    """
    written = []
    bases = [Path(out_base)] + ([Path(hyd_base)] if hyd_base is not None else [])
    for base in bases:
        for target, parts in sorted(_partition_files(base).items()):
            if target.suffix in MESH_EXTENSIONS:
                continue
            if _SPATIAL_TABLE.search(target.name):
                content = _merge_tables(parts).encode()
            elif target.name.endswith(VOI_SUFFIX):
                content = _merge_voi(parts).encode()
            elif target.name.endswith(_SINGLE_PARTITION_SUFFIXES):
                if len(parts) > 1:
                    # Every partition writes a control file; a node's file is expected from one partition only
                    report = log.debug if target.suffix == '.cntrl' else log.warning
                    report(f'{target.name} was written by {len(parts)} partitions; keeping {parts[0].name}.')
                content = parts[0].read_bytes()
            else:
                log.debug(f'Not merging the partitions of {target.name}: not a file the app reads.')
                continue
            if target.is_file() and target.read_bytes() != content:
                log.warning(
                    f'{target.name} replaced by its {len(parts)} partition file(s): the file that was there did not '
                    f'hold what they do (left by another run?).'
                )
            target.write_bytes(content)
            written.append(target)
    if written:
        log.info(f'Merged the tRIBSpar partitions of {len(written)} output file(s).')
    return written


def _mesh_files(base: Path) -> dict[str, Path | None]:
    """The mesh files a run wrote, by extension: ``<base><ext>.0`` of a tRIBSpar run, ``<base><ext>`` of a serial
    run; None for one that is not there. When both runs' files are there the tRIBSpar ones are taken, as the
    partition files are in ``merge_parallel_output``: all of one run, never some of each.
    """
    serial = {extension: base.with_name(base.name + extension) for extension in MESH_EXTENSIONS}
    parallel = {extension: base.with_name(base.name + extension + '.0') for extension in MESH_EXTENSIONS}
    files = serial
    if any(path.is_file() for path in parallel.values()):
        files = parallel
        unused = [path.name for path in serial.values() if path.is_file()]
        if unused:
            log.warning(
                f'Using the mesh tRIBSpar wrote with {base.name} (the .0 files); {", ".join(unused)} not used '
                f'(left by another run?).'
            )
    return {extension: path if path.is_file() else None for extension, path in files.items()}


def _read_table(path: Path) -> tuple[str, list[str]]:
    """The first line (the time) and the rows of a tRIBS mesh file: ``<time>``, ``<count>``, then the rows."""
    lines = path.read_text().splitlines()
    if len(lines) < 2:
        raise ValueError(f'{path.name} is not a tRIBS mesh file: it has no count line.')
    count = int(lines[1].strip())
    rows = [line for line in lines[2:2 + count]]
    if len(rows) != count or any(not row.strip() for row in rows):
        raise ValueError(f'{path.name} says it has {count} rows, but has {len(rows)}.')
    return lines[0], rows


def _write_table(path: Path, first_line: str, rows: list[str]):
    path.write_text('\n'.join([first_line, str(len(rows))] + rows) + '\n')


def _ids_from_triangles(tri_rows: list[str]) -> tuple[dict[int, int], dict[tuple[int, int], int]]:
    """From the triangles: the node each edge starts at, and the ID of each edge by its two nodes.

    Edge ``e_k`` of a triangle (columns 7 to 9) goes from its node ``p_k`` to ``p_(k+2)``; the edge back is
    ``e_k ^ 1``. An edge on the hull of the mesh borders no triangle, but its edge back does.
    """
    origin_of_edge, edge_by_nodes = {}, {}
    for row in tri_rows:
        values = [int(v) for v in row.split()]
        nodes, edges = values[0:3], values[6:9]
        for k in range(3):
            origin, destination = nodes[k], nodes[(k + 2) % 3]
            origin_of_edge[edges[k]] = origin
            origin_of_edge.setdefault(edges[k] ^ 1, destination)
            edge_by_nodes[(origin, destination)] = edges[k]
            edge_by_nodes.setdefault((destination, origin), edges[k] ^ 1)
    return origin_of_edge, edge_by_nodes


def _check_ids(ids: list[int], what: str, path: Path):
    if sorted(ids) != list(range(len(ids))):
        raise ValueError(f'Could not give every {what} of {path.name} its ID: the IDs are not 0 to {len(ids) - 1}.')


def write_output_mesh(out_base: Path | str, dest_dir: Path | str) -> Path | None:
    """Write the mesh tRIBS wrote with its output into ``dest_dir``, with row ``i`` of the nodes (and of the z
    values and the edges) being node (edge) ``i``: the IDs the output is written with. The ``_voi`` file of the run
    is copied with it when there is one (merge a tRIBSpar run's first, see ``merge_parallel_output``).

    A serial run's mesh is in that order already and is copied as it is. A tRIBSpar run's (``.nodes.0`` etc.) is
    not: the ID of each row is found from the triangles, which name their nodes and edges by ID. A node row's ID is
    that of the node its edge (third column) starts at; an edge row's ID is that of the edge between its two nodes.

    Args:
        out_base: The OUTFILENAME of the run, as a path.
        dest_dir: Folder to write ``<name>.nodes``, ``.edges``, ``.tri``, ``.z`` and ``<name>_voi`` into.

    Returns:
        The base path of the mesh written (``dest_dir / <name>``), or None when the run wrote no mesh.

    Raises:
        ValueError: When a mesh file is missing or does not agree with the others.
    """
    out_base = Path(out_base)
    files = _mesh_files(out_base)
    if not any(files.values()):
        return None
    missing = [extension for extension, path in files.items() if path is None]
    if missing:
        raise ValueError(f'The mesh tRIBS wrote with {out_base.name} has no {", ".join(missing)} file.')

    dest = Path(dest_dir) / out_base.name
    if not any(path.name.endswith('.0') for path in files.values()):
        # A serial run: the rows are in ID order
        for extension, path in files.items():
            shutil.copyfile(path, dest.with_name(dest.name + extension))
        _copy_voi(out_base, dest)
        return dest

    node_time, node_rows = _read_table(files['.nodes'])
    z_time, z_rows = _read_table(files['.z'])
    edge_time, edge_rows = _read_table(files['.edges'])
    tri_time, tri_rows = _read_table(files['.tri'])
    if len(z_rows) != len(node_rows):
        raise ValueError(f'{files[".z"].name} has {len(z_rows)} rows for {len(node_rows)} nodes.')

    try:
        origin_of_edge, edge_by_nodes = _ids_from_triangles(tri_rows)
        node_ids = [origin_of_edge[int(row.split()[2])] for row in node_rows]
        edge_ids = [edge_by_nodes[(int(row.split()[0]), int(row.split()[1]))] for row in edge_rows]
    except (KeyError, IndexError, ValueError) as e:
        raise ValueError(f'The mesh tRIBS wrote with {out_base.name} does not agree with its triangles: {e}') from e
    _check_ids(node_ids, 'node', files['.nodes'])
    _check_ids(edge_ids, 'edge', files['.edges'])

    log.info(f'Output mesh of {out_base.name}: the rows of its {len(node_rows)} nodes put back in ID order.')
    by_node = sorted(range(len(node_ids)), key=node_ids.__getitem__)
    by_edge = sorted(range(len(edge_ids)), key=edge_ids.__getitem__)
    _write_table(dest.with_name(dest.name + '.nodes'), node_time, [node_rows[i] for i in by_node])
    _write_table(dest.with_name(dest.name + '.z'), z_time, [z_rows[i] for i in by_node])
    _write_table(dest.with_name(dest.name + '.edges'), edge_time, [edge_rows[i] for i in by_edge])
    _write_table(dest.with_name(dest.name + '.tri'), tri_time, tri_rows)
    _copy_voi(out_base, dest)
    return dest


def _copy_voi(out_base: Path, dest: Path):
    voi = out_base.with_name(out_base.name + VOI_SUFFIX)
    if voi.is_file():
        shutil.copyfile(voi, dest.with_name(dest.name + VOI_SUFFIX))
