Output of a 4 hour run of the salas model with tRIBS 5.3.0, from a mesh in .points order (OPTMESHINPUT 1):
serial/ with tRIBS, parallel/ with tRIBSpar -np 2. Trimmed to the files the tests use.
tRIBS renumbers the nodes, so the IDs in the output are rows of the mesh it writes (out.nodes), not of its input mesh.
