# tRIBS 6 input files

- `salas_snow.in`, `cf01.in`: the control files of the SALAS_SNOW and Cedar Flats CF01 (24 hour) tRIBS 6
  benchmark models, as converted from tRIBS 5.x.
- `*.json`: the model `tRIBSInput.from_input_file` builds from each.
- `*__written.in`: the file `tRIBSInput.to_input_file` writes for each. Runs of both benchmark models from these
  files gave output byte-identical to the runs from the original files (`scripts/check_benchmark.py`).
