from __future__ import annotations
import logging
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session, object_session
from tethysext.atcore.models.app_users import Resource

from tribs_adapter.common.dataset_types import DatasetTypes
from tribs_adapter.common.file_to_dataset import FILE_TO_DATASET
from tribs_adapter.io.input_file import tRIBSInput, FileDatabasePath
from tribs_adapter.io.options import OptConvertData, OptMeshInput
from tribs_adapter.io.util import relink_station_data_files
from tribs_adapter.services.tribs_spatial_manager import TribsSpatialManager, raster_data_files
from .mixins import InputFileAttrMixin, ProjectChildMixin, LinkMixin, SridAttrMixin

log = logging.getLogger(__name__)


class Scenario(Resource, InputFileAttrMixin, SridAttrMixin, ProjectChildMixin, LinkMixin):
    TYPE = 'scenario_resource'
    DISPLAY_TYPE_SINGULAR = 'Scenario'
    DISPLAY_TYPE_PLURAL = 'Scenarios'

    UPLOAD_STATUS_KEY = 'upload'

    __mapper_args__ = {
        'polymorphic_identity': TYPE,
    }

    link_as = LinkMixin.AS_CHILD

    # The card naming the .mdf files tRIBS writes when it converts raw data, for each station file card
    STATION_BASENAME_CARDS = {'GAUGESTATIONS': 'GAUGEBASENAME', 'HYDROMETSTATIONS': 'HYDROMETBASENAME'}
    # The CONVERTDATA options that make tRIBS read each of those cards (tHydroMetConvert.cpp)
    BASENAME_CONVERT_OPTIONS = {
        'GAUGEBASENAME': (OptConvertData.rainGauge, ),
        'HYDROMETBASENAME': (OptConvertData.hydroMet, OptConvertData.dmip),
    }

    @property
    def valid_link_types(self):
        from .dataset import Dataset
        return (Dataset, )

    @property
    def linked_datasets(self):
        """Get all Datasets that this Scenario is linked to."""
        from .dataset import Dataset
        return self.get_linked(of_type=Dataset)

    @property
    def realizations(self) -> list[Realization]:  # noqa: F821
        """Get all Realizations that belong to this Scenario."""
        from .realization import Realization
        return object_session(self).\
            query(Realization).\
            filter(Realization.parents.contains(self)).\
            all()

    def get_realization(self, realization_id: str | GUID) -> Realization | None:  # noqa: F821
        """Get a specific Realization that belongs to this Scenario."""
        from .realization import Realization
        return object_session(self).\
            query(Realization).\
            filter(Realization.parents.contains(self)).\
            filter(Realization.id == realization_id).\
            one_or_none()

    def add_realization(self, realization: Realization):  # noqa: F821
        """Add given Realization to this Scenario."""
        from .realization import Realization
        if not isinstance(realization, Realization):
            raise ValueError('realization must be an instance of Realization.')
        self.children.append(realization)

    def remove_realization(self, realization: Realization):  # noqa: F821
        """Remove given Realization from this Scenario."""
        from .realization import Realization
        if not isinstance(realization, Realization):
            raise ValueError('realization must be an instance of Realization.')
        self.children.remove(realization)

    @classmethod
    def new(
        cls,
        session: Session,
        name: str,
        description: str,
        created_by: str,
        project: Project,  # noqa: F821
        srid: str | int = None,
        input_file: Optional[Path | str] = None,
        spatial_manager: TribsSpatialManager = None,
    ) -> Scenario:
        """Create a new Scenario from a given tRIBS Input File.

        Args:
            session: SQLAlchemy session.
            name: Name of the Scenario.
            description: Description of the Scenario.
            created_by: Username of the user creating the Scenario.
            project: Project that the Scenario will belong to.
            srid: SRID of spatial datasets in the Scenario. Required if input_file provided.
            input_file: Path to the tRIBS Input File.
            spatial_manager: If given, use this spatial manager to generate visualizations for linked datasets.
        """
        # Create new Scenario
        scenario = cls(
            name=name,
            description=description,
            created_by=created_by,
            srid=srid,
        )

        # Set the project
        session.add(scenario)
        session.commit()

        # Initialize the Scenario
        try:
            scenario.init(project=project, srid=srid, input_file=input_file)
        except Exception:
            session.delete(scenario)
            session.commit()
            raise

        return scenario

    def init(
        self,
        project: Project,  # noqa: F821
        srid: str | int = None,
        input_file: Optional[Path | str] = None,
        spatial_manager: TribsSpatialManager = None
    ):
        """Initialize this Scenario with the given tRIBS Input File.

        Args:
            project: Project that this Scenario belongs to.
            srid: SRID of spatial datasets in the Scenario. Required if input_file provided.
            input_file: Path to the tRIBS Input File.
            spatial_manager: If given, use this spatial manager to generate visualizations for linked datasets.
        """
        from .dataset import Dataset

        if self.input_file is not None:
            raise RuntimeError('Scenario is already initialized.')

        if srid is None and input_file is not None:
            raise ValueError('srid is required if input_file is provided.')

        # Set the project
        session = object_session(self)
        self.project = project
        # A scenario in no organization is hidden from every user, admins included (atcore's AppUser.can_view), so
        # default to the project's organizations, as Dataset.new does.
        if not self.organizations:
            self.organizations.extend(project.organizations)
        organizations = self.organizations

        if input_file is None:
            # Intialize with empty input file
            tribs_input = tRIBSInput()
        else:
            # Parse input file
            input_file = Path(input_file)
            if not input_file.exists():
                raise FileNotFoundError(f'input_file "{input_file}" does not exist.')

            model_root = input_file.parent
            tribs_input = tRIBSInput.from_input_file(input_file)

            # Iterate through file cards and fields in the input file
            for card, field in tribs_input.files(mode=tribs_input.FilesMode.INPUT_ONLY):
                # Get paths for the card and verify files exist
                existing_file_paths = tribs_input.expand_paths(card, model_root)
                if len(existing_file_paths) < 1:
                    continue

                # Determine directory for preserving relative paths
                card_path = Path(tribs_input.get_value(card).path)
                dataset_attrs = FILE_TO_DATASET.get(card, {})
                if dataset_attrs.get('is_directory', False):
                    relative_to_dir = model_root / card_path
                else:
                    relative_to_dir = model_root / card_path.parent

                try:
                    # Create new Dataset
                    dataset_type = dataset_attrs.get('dataset_type', DatasetTypes.UNKNOWN)
                    dataset = Dataset.new(
                        session=session,
                        name=dataset_attrs.get('dataset_name', card),
                        description=f'{dataset_attrs.get("dataset_name", card)} for {self.name}.',
                        created_by=self.created_by,
                        dataset_type=dataset_type,
                        srid=srid if dataset_type in Dataset.SpatialDatasetTypes else None,
                        project=project,
                        link=self,
                        organizations=organizations if organizations else None,
                        items=existing_file_paths,
                        relative_to=relative_to_dir,
                    )

                except Exception:
                    log.exception(
                        f'Failed to initialize Dataset "{dataset_attrs.get("dataset_name", "UNKNOWN")}" '
                        f'for card "{card}". Skipping...'
                    )
                    continue

                # Update tRIBSInput field
                field.resource_id = dataset.id
                field.file_collection_id = dataset.file_collection.id
                field.file_collection_paths = [f for f in dataset.file_collection_client.files if '__meta__' not in f]

        self.input_file = tribs_input
        session.commit()

        # Generate visualization if spatial_manager is given
        if spatial_manager is not None:
            for dataset in self.linked_datasets:
                try:
                    dataset.generate_visualization(session=session, spatial_manager=spatial_manager)
                except Exception:
                    log.exception(f'Failed to generate visualization for Dataset named "{dataset.name}" ({dataset.id}.')

    def _export_input_datasets(self, tribs_input: tRIBSInput, dir_path: Path):
        from .dataset import Dataset
        # Reconstruct the same directory structure as the input file expects
        session = object_session(self)
        for card, f in tribs_input.files(mode=tribs_input.FilesMode.INPUT_ONLY):
            if not f.resource_id or not f.path:
                continue

            dataset = session.query(Dataset).get(f.resource_id)
            path_is_directory = FILE_TO_DATASET.get(card, {}).get('is_directory', False)

            if not path_is_directory:
                sub_dirs = Path(f.path).parent
                export_dir = dir_path / sub_dirs
                dataset.export(export_dir)
                # Append STARTDATE to LUGRID files before extension
                if card == 'LUGRID':
                    # tRIBS expects land-use grids named <prefix><STARTDATE>.asc, e.g. LA0928202400.asc
                    startdate = tribs_input.run_parameters.time_variables.STARTDATE
                    if startdate is None:
                        # Run Simulation sets STARTDATE from the rain and weather data before it exports
                        log.warning(
                            f'Scenario {self.id} has no STARTDATE: the LUGRID grids are exported without the date '
                            f'tRIBS expects in their names.'
                        )
                    for file in dataset.file_collection_client.files:
                        exported = export_dir / file
                        if file.endswith('.asc') and startdate is not None:
                            exported.rename(
                                exported.with_name(f'{exported.name[:2]}{startdate.strftime("%m%d%Y%H")}.asc')
                            )
                        elif file.endswith('.aux.xml'):
                            exported.unlink()

                if Path(f.path).suffix == '.sdf':
                    # A station file can name its .mdf files by a path from where it was made
                    relinked = relink_station_data_files(dir_path / f.path, sub_dirs.as_posix(), model_root=dir_path)
                    if relinked:
                        log.info(f'Pointed {relinked} station(s) of "{f.path}" at the data files in "{sub_dirs}".')

                if Path(f.path).suffix == '.gdf':
                    # Prepend the folder path to the files listed in the .gdf file
                    file_path = dir_path / f.path
                    self._prepend_folder_path_to_gdf_files(sub_dirs.name, file_path)
            else:
                dataset.export(dir_path / f.path)  # e.g. "Forecast/" or "Restart/"

    def export(self, directory: Path | str, with_datasets=True):
        """Export the input file and input datasets for this Scenario.

        Args:
            directory: Directory to export the input file and input files to.
        """
        # Ensure directory exists
        dir_path = Path(directory)
        dir_path.mkdir(parents=True, exist_ok=True)

        # Write the input file
        self.input_file.to_input_file(dir_path)

        if not with_datasets:
            return

        # Write the datasets
        self._export_input_datasets(self.input_file, dir_path)

    def serialize_custom_fields(self, d: dict):
        """Hook for app-specific subclasses to add additional fields to serialization.

        Args:
            base: Base serialized Resource dictionary.

        Returns:
            dict: Serialized Resource.
        """
        # Remove the input_file from attributes
        if 'input_file' in d['attributes']:
            d['attributes'].pop('input_file')

        # Add custom properties for Projects
        d.update({
            'input_file': self.input_file.model_dump() if self.input_file else None,
            'linked_datasets': [{
                'id': dataset.id,
                'name': dataset.name
            } for dataset in self.linked_datasets],
            'realizations': [realization.serialize(format='dict') for realization in self.realizations],
        })

        return d

    def link_dataset(self, dataset: Dataset, card: str, clear_basename: bool = True):  # noqa: F821
        """Link the given Dataset to this Scenario and point the card at it.

        Linking station data that holds its own .mdf files to GAUGESTATIONS or HYDROMETSTATIONS also clears the
        matching BASENAME card when tRIBS would not read it (see ``_clear_unused_basename``).

        Args:
            dataset: The dataset to link.
            card: The control file card to point at the dataset.
            clear_basename: False to leave the BASENAME cards alone.
        """
        if dataset.project.id != self.project.id:
            raise ValueError('Dataset must belong to the same Project as the Scenario.')
        if dataset not in self.children:  # A dataset on a second card is already linked
            self.add_link(dataset)
        # Scenarios made with "New Scenario" start without an SRID. Take it from their TIN, the mesh the
        # simulation output is on.
        if dataset.dataset_type == DatasetTypes.TRIBS_TIN and dataset.srid:
            if not self.srid:
                self.srid = dataset.srid
            elif str(self.srid) != str(dataset.srid):
                log.warning(
                    f'Scenario "{self.name}" has SRID {self.srid} but its TIN "{dataset.name}" has SRID '
                    f'{dataset.srid}; simulation output will be placed using the scenario SRID.'
                )
        fdp = FileDatabasePath(
            resource_id=str(dataset.id),
            file_collection_id=str(dataset.file_collection.id),
            file_collection_paths=[f for f in dataset.file_collection_client.files if '__meta__' not in f],
            path=self.validate_link_dataset_path(dataset, card),
        )
        # fdp.path = self.validate_link_dataset_path(fdp, card)
        self.input_file = self.input_file.set_value(card, fdp)
        if clear_basename:
            self._clear_unused_basename(dataset, card)

    def _clear_unused_basename(self, dataset: Dataset, card: str) -> bool:  # noqa: F821
        """Clear the BASENAME card left over from the station data a newly linked station dataset replaces.

        tRIBS reads GAUGEBASENAME and HYDROMETBASENAME only when CONVERTDATA selects them, to name the .mdf files it
        converts raw data into. A station dataset that holds its own .mdf files (named by its .sdf) needs neither,
        and a BASENAME card still naming the old data's .mdf would point at files the scenario no longer has.

        The scenario's input file is read as it is now, so call this once the input file is in its final state.

        Args:
            dataset: The dataset just linked.
            card: The card it was linked to.

        Returns:
            True if the BASENAME card was cleared.
        """
        basename_card = self.STATION_BASENAME_CARDS.get(card)
        if basename_card is None:
            return False
        if self.input_file.run_options.CONVERTDATA in self.BASENAME_CONVERT_OPTIONS[basename_card]:
            return False
        if not any(Path(f).suffix.lower() == '.mdf' for f in dataset.file_collection_client.files):
            return False
        basename = self.input_file.get_value(basename_card)
        if not basename or not (basename.path or basename.resource_id):
            return False
        log.info(
            f'Scenario "{self.name}": cleared {basename_card} ("{basename.path}"), which tRIBS does not read with '
            f'CONVERTDATA off, because "{dataset.name}" linked to {card} holds its own .mdf files.'
        )
        if basename.resource_id and str(basename.resource_id) != str(dataset.id):
            from .dataset import Dataset
            old_dataset = object_session(self).query(Dataset).get(basename.resource_id)
            if old_dataset is not None:
                self.unlink_dataset(old_dataset, basename_card)
        self.input_file = self.input_file.set_value(basename_card, FileDatabasePath())
        return True

    @staticmethod
    def _file_for_card(files: list[str], card: str) -> str:
        """The file of a dataset that the given card points to.

        Args:
            files: The dataset's files; not empty.
            card: The control file card the dataset is linked to.

        Returns:
            The first file, by name, with one of the card's expected extensions, taking the extensions in their
            order of preference (FILE_TO_DATASET). When none has one: the first file that is not a metadata or
            sidecar file (.prj, .aux.xml, ...), or the first file of all.
        """
        files = sorted(files)  # a file collection lists its files in no particular order
        for extension in FILE_TO_DATASET.get(card, {}).get('file_extensions', []):
            for file in files:
                if Path(file).suffix.lower() == extension.lower():
                    return file
        data_files = raster_data_files(files)
        return data_files[0] if data_files else files[0]

    def validate_link_dataset_path(self, dataset: Dataset, card: str):  # noqa: F821
        """Update the path on the FileDatabasePath when linking."""
        path = ''
        files = [f for f in dataset.file_collection_client.files if '__meta__' not in f]
        if not files:
            return path
        if card == "INPUTDATAFILE":
            # Get the base name without extension of the first file, store in Output/Mesh directory
            for file in files:
                # Look for .edges, .nodes, .points, .z, and .tri files.
                # Don't use a .reach file with extra text in name before the extension.
                if Path(file).suffix in ['.edges', '.nodes', '.points', '.z', '.tri']:
                    path = str(Path('Output') / Path('Mesh') / Path(file).stem)
                    break
        elif card == "ARCINFOFILENAME":
            # Get the base name without extension of the first file, store in Output/Mesh directory
            path = str(Path('Output') / Path('Mesh') / Path(files[0]).stem)
        elif card in ["HYDROMETSTATIONS", "GAUGESTATIONS"]:
            # Look for file with the .sdf extension, store in Weather direcotry
            for file in files:
                if Path(file).suffix == '.sdf':
                    if card == "HYDROMETSTATIONS":
                        path = str(Path('Weather') / Path(file).name)
                    else:
                        path = str(Path('Rain') / Path(file).name)
        elif card in [
            "POINTFILENAME", "SOILTABLENAME", "SOILMAPNAME", "LANDTABLENAME", "LANDMAPNAME", "BEDROCKFILE",
            "GWATERFILE"
        ]:
            # The file the card expects (a TIN dataset also holds .nodes and .reach files, a raster dataset its
            # .prj and .aux.xml sidecars), stored in the Input directory
            path = str(Path('Input') / Path(self._file_for_card(files, card)).name)
        elif card in ["LUGRID", "SCGRID"]:
            # Look for file with the .gdf extension, store in Input direcotry
            for file in files:
                if Path(file).suffix == '.gdf':
                    path = str(Path('Input') / Path(file).name)
        elif card == "RAINFILE":
            # Get the name of the first file, store in Rain directory
            path = str(Path('Rain') / Path(files[0]).name[0])
        elif card in ["HYDROMETGRID", "HYDROMETCONVERT", "HYDROMETBASENAME"]:
            # Get the name of the first file, store in Weather directory
            path = str(Path('Weather') / Path(files[0]).name)
        elif card in ["GAUGECONVERT", "GAUGEBASENAME"]:
            # Get the name of the first file, store in Rain directory
            path = str(Path('Rain') / Path(files[0]).name)
        elif card in ["NODEOUTPUTLIST", "HYDRONODELIST", "OUTLETNODELIST"]:
            # Get the name of the first file, store in Input/Nodes directory
            path = str(Path('Input') / Path('Nodes') / Path(files[0]).name)
        return path

    def _prepend_folder_path_to_gdf_files(self, folder_path: str, file_path: str):
        """Prepend the given folder path to the files listed in the .gdf file."""
        lines = []
        with open(file_path, 'r') as file:
            for line in file.readlines():
                line = line.strip()
                if line.endswith('asc'):
                    var_name, filename, ext = line.split(' ')
                    new_line = ' '.join([var_name, str(Path(folder_path) / filename), ext])
                    line = new_line
                lines.append(line + '\n')

        with open(file_path, 'w') as file:
            file.writelines(lines)
            file.close()

    def unlink_dataset(self, dataset: Dataset, card: str):  # noqa: F821
        """Clear the card and unlink the given Dataset from this Scenario.

        The link is kept while another card still points at the dataset. A dataset that is not linked only has its
        card cleared.
        """
        input_file = self.input_file.set_value(card, FileDatabasePath())
        self.input_file = input_file
        dataset_id = str(dataset.id)
        for other_card in {key.strip() for key in FILE_TO_DATASET} - {card}:
            other = input_file.get_value(other_card)
            if getattr(other, 'resource_id', None) and str(other.resource_id) == dataset_id:
                return
        if dataset in self.children:
            self.remove_link(dataset)

    def link_point_file_from_tin(self) -> bool:
        """Point POINTFILENAME at the scenario's TIN when tRIBS builds its mesh from a points file (OPTMESHINPUT 8).

        Model Control does not show POINTFILENAME: the points file is the one in the TIN linked to INPUTDATAFILE. A
        POINTFILENAME that names a file of its own, a Point File dataset or a typed path, is left as it is. One that
        names another TIN, left from an earlier run, is replaced.

        Returns:
            True if the card was changed. The caller commits.
        """
        if self.input_file.get_value('OPTMESHINPUT') != OptMeshInput.pointTriangulator:
            return False
        tin_id = getattr(self.input_file.get_value('INPUTDATAFILE'), 'resource_id', None)
        if not tin_id:
            return False

        from .dataset import Dataset
        session = object_session(self)
        point_file = self.input_file.get_value('POINTFILENAME')
        current_id = getattr(point_file, 'resource_id', None)
        current = session.query(Dataset).get(current_id) if current_id else None
        if current_id and str(current_id) == str(tin_id):
            return False
        if current is not None and current.dataset_type != DatasetTypes.TRIBS_TIN:
            return False
        if not current_id and getattr(point_file, 'path', ''):
            return False

        tin = session.query(Dataset).get(tin_id)
        if tin is None or not any(Path(f).suffix.lower() == '.points' for f in tin.file_collection_client.files):
            return False  # nothing to point at: the check of the assembled model names the card
        if current is not None:
            self.unlink_dataset(current, 'POINTFILENAME')
        self.link_dataset(tin, 'POINTFILENAME')
        return True

    def update_input_file(self, update: dict):
        """Update the input file with a sparse dictionary representation of the input file.

        Args:
            update: Dictionary representation of the input file to update with. Can be sparse.
            validate: If True, validate the input file after updating.

        Raises:
            pydantic.ValidationError: If the update dict is invalid and validate is True.
        """
        from .dataset import Dataset
        session = object_session(self)
        if not self.input_file:
            self.input_file = tRIBSInput()

        # Copy input file for comparisons below
        original_input_file = self.input_file.model_copy(deep=True)
        updated_input_file = original_input_file.copy_update(update)

        linked_stations = []  # (dataset, card) of the station file cards this update points at a new dataset

        # Update linked datasets accordingly
        # Note: must iterate on the original_input_file b/c files only iterates over fields set on initialization
        for card, og_f in original_input_file.files(mode=tRIBSInput.FilesMode.INPUT_ONLY):
            up_f = updated_input_file.get_value(card)
            og_resource_id = og_f.resource_id if og_f else None
            up_resource_id = up_f.resource_id if up_f else None
            # Check for changes in resource_id (dataset assigned)
            if og_resource_id != up_resource_id:
                # Dataset was removed
                if og_resource_id and not up_resource_id:
                    dataset = session.query(Dataset).get(og_resource_id)
                    if dataset:
                        log.debug(f'Dataset "{dataset.id}" was removed from card "{card}" in Scenario "{self.id}".')
                        self.unlink_dataset(dataset, card)

                # Dataset was changed or added
                elif up_resource_id:
                    dataset = session.query(Dataset).get(up_resource_id)
                    if dataset and dataset.project.id == self.project.id:
                        # Unlink old dataset if it exists
                        if og_resource_id:
                            log.debug(f'Dataset "{dataset.id}" was changed for card "{card}" in Scenario "{self.id}".')
                            og_dataset = session.query(Dataset).get(og_resource_id)
                            if og_dataset:
                                self.unlink_dataset(og_dataset, card)

                        # Link new dataset
                        log.debug(f'Dataset "{dataset.id}" was added to card "{card}" in Scenario "{self.id}".')
                        self.link_dataset(dataset, card, clear_basename=False)
                        fdp_update = self.input_file.get_value(card)
                        updated_input_file.set_value(card, fdp_update)  # Preserve file collection info if missing
                        if card in self.STATION_BASENAME_CARDS:
                            linked_stations.append((dataset, card))
                    else:
                        log.warning(
                            f'Could not find Dataset with ID "{og_resource_id}" in Project '
                            f'"{self.project.id}": Resetting input file field for card {card} in Scenario '
                            f'"{self.id}".'
                        )
                        up_f = FileDatabasePath()

        self.input_file = updated_input_file

        # New station data can leave a BASENAME card naming .mdf files the scenario no longer has. Decided here, from
        # the updated input file (its CONVERTDATA), and not for a BASENAME card this update set itself.
        for dataset, card in linked_stations:
            basename_card = self.STATION_BASENAME_CARDS[card]
            if updated_input_file.get_value(basename_card) == original_input_file.get_value(basename_card):
                self._clear_unused_basename(dataset, card)

        session.commit()

    def delete_children(self):
        """Delete all children of this Scenario."""
        session = object_session(self)
        for realization in self.realizations:
            realization.delete_children()
            session.delete(realization)

        for dataset in self.linked_datasets:
            session.delete(dataset)

        session.commit()
