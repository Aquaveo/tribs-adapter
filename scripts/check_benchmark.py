#!/usr/bin/env python
"""Run a tRIBS benchmark model with the bundled binary and compare the result with its reference output.

    python scripts/check_benchmark.py <model dir> [--np N] [--work DIR]

The model directory holds one ``.in`` file, the inputs it names, and the reference output where its
``OUTFILENAME`` card points. The inputs are staged in a scratch directory, the model is run there, and the
hydrographs (``.qout``), basin series (``.mrf``, ``.rft``), node series (``.pixel``) and the final integrated
output (``_00i``) must be byte-identical to the reference.

Results depend on the partition, so a model is run on as many processes as its reference: one when
``PARALLELMODE`` is 0, otherwise the count in the name of the partition file tRIBS left beside the reference
(``<base>_SF_2nodes.reach``). ``--np`` overrides this.

Exit status: 0 when every file matches, 1 otherwise.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tribs_adapter.tribs import get_tribs_path  # noqa: E402
from tribs_adapter.workflows.utilities import get_mpi_launcher  # noqa: E402

COMPARED_SUFFIXES = ('.qout', '.mrf', '.rft', '.pixel', '_00i')
CARD = re.compile(r'^([A-Z][A-Z_0-9]+):')
PARTITION_FILE = re.compile(r'_(\d+)nodes\.reach$')


class BenchmarkError(Exception):
    """The benchmark could not be run or compared."""


def read_cards(in_file):
    """Card name -> value of a tRIBS 6 ``.in`` file (the value is the line after the card line)."""
    lines = Path(in_file).read_text().splitlines()
    cards = {}
    for i, line in enumerate(lines):
        match = CARD.match(line)
        if match:
            value = lines[i + 1].strip() if i + 1 < len(lines) else ''
            cards[match.group(1)] = '' if CARD.match(value) or value.startswith('#') else value
    return cards


def find_in_file(model_dir):
    in_files = sorted(Path(model_dir).glob('*.in'))
    if len(in_files) != 1:
        raise BenchmarkError(f'{model_dir}: expected one .in file, found {len(in_files)}')
    return in_files[0]


def reference_files(reference_dir):
    """The reference files that are compared, by name."""
    return sorted(f.name for f in Path(reference_dir).iterdir() if f.is_file() and f.name.endswith(COMPARED_SUFFIXES))


def process_count(cards, reference_dir):
    """How many processes the reference was made with."""
    if cards.get('PARALLELMODE', '0') == '0':
        return 1
    counts = {int(m.group(1)) for f in Path(reference_dir).iterdir() if (m := PARTITION_FILE.search(f.name))}
    if len(counts) != 1:
        raise BenchmarkError(
            f'{reference_dir}: cannot tell the process count of the reference (partition files for {sorted(counts)} '
            'processes); pass --np'
        )
    return counts.pop()


def stage(model_dir, work_dir, reference_dir):
    """Link (or copy) the model's inputs into work_dir, leaving the reference output out."""
    model_dir, reference_dir = Path(model_dir).resolve(), Path(reference_dir).resolve()
    for source in sorted(model_dir.rglob('*')):
        if not source.is_file() or reference_dir in source.parents:
            continue
        target = Path(work_dir) / source.relative_to(model_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(source, target)
        except OSError:
            shutil.copy2(source, target)
    (Path(work_dir) / reference_dir.relative_to(model_dir)).mkdir(parents=True, exist_ok=True)


def run_model(work_dir, in_name, processes):
    """Run the model in work_dir; the log goes to run.log there."""
    if processes == 1:
        command, env = [str(get_tribs_path(parallel=False)), in_name], None
    else:
        mpirun, env = get_mpi_launcher()
        command = [mpirun, '-np', str(processes), str(get_tribs_path(parallel=True)), in_name]
    log = Path(work_dir) / 'run.log'
    with open(log, 'w') as out:
        result = subprocess.run(command, cwd=work_dir, env=env, stdout=out, stderr=subprocess.STDOUT)
    if result.returncode != 0:
        raise BenchmarkError(f'tRIBS exited with status {result.returncode}; see {log}')


def first_difference(reference, result):
    """A description of the first difference between two files, or None when they are identical."""
    if not Path(result).is_file():
        return 'missing from the run'
    if Path(reference).read_bytes() == Path(result).read_bytes():
        return None
    reference_lines = Path(reference).read_text(errors='replace').splitlines()
    result_lines = Path(result).read_text(errors='replace').splitlines()
    if len(reference_lines) != len(result_lines):
        return f'{len(result_lines)} lines, reference has {len(reference_lines)}'
    differing = [i for i, (a, b) in enumerate(zip(reference_lines, result_lines), start=1) if a != b]
    if not differing:
        return 'differs in line endings or trailing bytes only'
    return f'{len(differing)} of {len(reference_lines)} lines differ, the first at line {differing[0]}'


def compare(reference_dir, result_dir):
    """File name -> difference, for every compared reference file that the run did not reproduce."""
    names = reference_files(reference_dir)
    if not names:
        raise BenchmarkError(f'{reference_dir}: no reference output to compare with')
    differences = {}
    for name in names:
        difference = first_difference(Path(reference_dir) / name, Path(result_dir) / name)
        if difference:
            differences[name] = difference
    return names, differences


def check(model_dir, processes=None, work_dir=None):
    """Run the benchmark and return (compared file names, differences)."""
    model_dir = Path(model_dir)
    in_file = find_in_file(model_dir)
    cards = read_cards(in_file)
    if not cards.get('OUTFILENAME'):
        raise BenchmarkError(f'{in_file}: no OUTFILENAME')
    output_dir = Path(cards['OUTFILENAME']).parent
    reference_dir = model_dir / output_dir
    if not reference_dir.is_dir():
        raise BenchmarkError(f'{reference_dir}: reference output folder not found')
    processes = processes or process_count(cards, reference_dir)
    stage(model_dir, work_dir, reference_dir)
    run_model(work_dir, in_file.name, processes)
    return compare(reference_dir, Path(work_dir) / output_dir)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('model_dir', help='benchmark folder: one .in file, its inputs and the reference output')
    parser.add_argument('--np', type=int, help='number of processes (default: as the reference was made)')
    parser.add_argument('--work', help='directory to run in; kept afterwards (default: a temporary directory)')
    args = parser.parse_args(argv)
    try:
        if args.work:
            if Path(args.work).exists() and any(Path(args.work).iterdir()):
                raise BenchmarkError(f'{args.work}: not empty')
            Path(args.work).mkdir(parents=True, exist_ok=True)
            names, differences = check(args.model_dir, args.np, args.work)
        else:
            with tempfile.TemporaryDirectory(prefix='tribs-benchmark-') as work_dir:
                names, differences = check(args.model_dir, args.np, work_dir)
    except (BenchmarkError, FileNotFoundError) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 1
    for name in names:
        if name in differences:
            print(f'DIFFERS {name}: {differences[name]}')
        else:
            print(f'ok      {name}')
    print(f'{len(names) - len(differences)} of {len(names)} files identical to the reference')
    return 1 if differences else 0


if __name__ == '__main__':
    sys.exit(main())
