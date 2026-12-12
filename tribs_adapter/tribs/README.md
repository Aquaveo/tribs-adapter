# tRIBS Executables Module

This module contains binaries for the tRIBS model for use in the tRIBS adapter and web application.

## Executables

* tRIBS: The serial version of the tRIBS model.
* tRIBSpar: The parallel (MPI) version of the tRIBS model.

`tribs_adapter.tribs.get_tribs_path()` returns the path to either one.

## Version

tRIBS **6.0.1** (tag `v6.0.1`, commit `d0df29e050f0ee3a559fb6e8739dba49029f480a`).

Both binaries print `tRIBS Version 6.0.1, Fall 2026` when run without arguments.

The files here are the `tribs-binaries` artifact of the **Build tRIBS** workflow, run
[48926623645](https://github.com/Aquaveo/tribs-adapter/actions/runs/48926623645):

| File | SHA-256 |
|---|---|
| `tRIBS` | `a03878edf19c283cad9e725cc4caa56cf5d8d646c0cd67d06fe0c630618ee99b` |
| `tRIBSpar` | `6f7a24e8eac5c32fc8f5fa7193fb16101048bc7919a11c6c27386b6faf2708f0` |

The workflow's log prints the same sums, and a rebuild of the same commit gives the same files.

tRIBS 6 does not read tRIBS 5 input files: the control file, the text input formats and the output formats
all changed.

## Source Code

https://github.com/tRIBS-Model/tRIBS

## How the binaries are built

They are built by `scripts/build_tribs.sh` (at the top of this repository) in an `ubuntu:22.04` container, by
the **Build tRIBS** GitHub workflow. Ubuntu 22.04 is the base of the `fhmb-condor` worker image, the oldest
system the binaries run on.

* Linux x86-64, built with GCC 11 as a Release build, without GDAL (grids are read as ASCII only).
* libstdc++ and libgcc are linked in. The binaries need glibc 2.34 or newer (the build log prints the newest
  glibc symbol version each one uses).
* METIS 5.2 and GKlib are built from the tRIBS source tree and linked in.
* `tRIBSpar` also needs OpenMPI 4 at run time (`libmpi.so.40`, and `mpirun` to launch it). It does not use
  the MPI C++ bindings (`libmpi_cxx`).

To update the binaries:

1. Change the tag, commit and version banner at the top of `scripts/build_tribs.sh`.
2. Open a pull request with that change: the **Build tRIBS** workflow runs on pull requests that change the
   script. (It can also be run by hand, once the workflow file is on the default branch.)
3. Download the run's `tribs-binaries` artifact and replace `tRIBS` and `tRIBSpar` here, keeping them
   executable (`chmod +x`, and `git update-index --chmod=+x` if the file mode is not tracked).
4. Update the version, the run and the two SHA-256 sums above, and the version in
   `tests/intermediate_tests/test_tribs.py`.

## License

The tRIBS model source code is released under the MIT License. See the LICENSE file in this module for more information.

The binaries also contain METIS and GKlib (Copyright Regents of the University of Minnesota), which are
released under the Apache License 2.0. See `LICENSE-METIS.txt` in this module. Their source is in the tRIBS
repository under `src/metis_builds`.
