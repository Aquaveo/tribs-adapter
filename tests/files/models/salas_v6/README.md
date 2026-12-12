# salas, tRIBS 6 format

A short (12 hour) version of the `salas` model with its input files in tRIBS 6 format. It is used to check
that the bundled tRIBS binaries run a model (`tests/intermediate_tests/test_tribs.py`).

The files were converted by hand from `tests/files/models/salas` (tRIBS 5 format). The land use thresholds
`Theta*s` and `Theta*t` (0.25, 0.15) were chosen to pass tRIBS 6's range checks, not taken from the 5.x
model, so the results are not a reference for the Salas basin.
