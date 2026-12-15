from __future__ import annotations
import copy
import datetime
import logging
import tempfile
from pathlib import Path

from sqlalchemy.orm import Session, object_session
from tethysext.atcore.models.app_users import Resource

from tribs_adapter.common.dataset_types import DatasetTypes
from tribs_adapter.common.file_to_dataset import FILE_TO_DATASET, OUTPUT_MESH_DATASET_NAME, VORONOI_OUTPUT_EXTENSIONS
from tribs_adapter.io.file_paths import FileDatabasePath
from tribs_adapter.io.tribs_output import merge_parallel_output, write_output_mesh
from tribs_adapter.services.tribs_spatial_manager import TribsSpatialManager
from .mixins import InputFileAttrMixin, LinkMixin, SridAttrMixin

log = logging.getLogger(__name__)


class Realization(Resource, InputFileAttrMixin, SridAttrMixin, LinkMixin):
    TYPE = 'realization_resource'
    DISPLAY_TYPE_SINGULAR = 'Realization'
    DISPLAY_TYPE_PLURAL = 'Realizations'

    UPLOAD_STATUS_KEY = 'upload'

    __mapper_args__ = {
        'polymorphic_identity': TYPE,
    }
    DATETIME_FORMAT = '%Y-%m-%dT%H:%M:%S'

    link_as = LinkMixin.AS_CHILD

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
    def exec_start(self) -> datetime.datetime:
        """Get model execution start time."""
        s = self.get_attribute('exec_start', None)
        if s is None:
            return None
        return datetime.datetime.strptime(s, self.DATETIME_FORMAT)

    @exec_start.setter
    def exec_start(self, value: datetime.datetime):
        """Set model execution start time."""
        if not isinstance(value, datetime.datetime):
            raise ValueError('exec_start must be an instance of datetime.datetime')
        s = datetime.datetime.strftime(value, self.DATETIME_FORMAT)
        self.set_attribute('exec_start', s)

    @property
    def exec_end(self) -> datetime.datetime:
        """Get model execution end time."""
        s = self.get_attribute('exec_end', None)
        if s is None:
            return None
        return datetime.datetime.strptime(s, self.DATETIME_FORMAT)

    @exec_end.setter
    def exec_end(self, value: datetime.datetime):
        """Set model execution end time."""
        if not isinstance(value, datetime.datetime):
            raise ValueError('exec_end must be an instance of datetime.datetime')
        s = datetime.datetime.strftime(value, self.DATETIME_FORMAT)
        self.set_attribute('exec_end', s)

    @property
    def output_problems(self) -> list[str]:
        """What went wrong while ``init`` collected the output of the run, one sentence each: tRIBSpar output that
        could not be put together, or the mesh tRIBS wrote with the output not kept. Empty when nothing did.

        ``init`` keeps the output it could collect in either case. With a problem that output may not be all of the
        run's, or is drawn on the scenario mesh, whose node order may not be the output's: the caller decides
        whether to accept it.
        """
        return list(self.get_attribute('output_problems', None) or [])

    @output_problems.setter
    def output_problems(self, value: list[str]):
        self.set_attribute('output_problems', [str(problem) for problem in value])

    @property
    def project(self) -> Project | None:  # noqa: F821
        """Get the Project that this scenario belongs to."""
        from .project import Project

        def find_project_parent(resource):
            for parent in resource.parents:
                if isinstance(parent, Project):
                    return parent
                else:
                    return find_project_parent(parent)

        project = find_project_parent(self)
        return project

    @property
    def scenario(self) -> Scenario:  # noqa: F821
        """Get the Scenario that this scenario belongs to."""
        from .scenario import Scenario
        session = object_session(self)
        if session is not None:
            scenario = object_session(self).\
                query(Scenario).\
                filter(Scenario.children.contains(self)).\
                one_or_none()
            return scenario

    @scenario.setter
    def scenario(self, value: Scenario):  # noqa: F821
        """Set the Scenario that this Scenario belongs to."""
        from .scenario import Scenario
        if not isinstance(value, Scenario):
            raise ValueError('scenario must be an instance of Scenario.')
        # Remove existing Scenario if one is already assigned
        prev_scenario = self.scenario
        if prev_scenario:
            self.parents.remove(prev_scenario)
        self.parents.append(value)

    @classmethod
    def new(
        cls,
        session: Session,
        name: str,
        description: str,
        created_by: str,
        scenario: Scenario,  # noqa: F821
        model_root: Path | str,
        spatial_manager: TribsSpatialManager = None,
    ) -> Realization:
        """Create a new Realization from a given Scenario and directory of output files.

        Args:
            session: SQLAlchemy session.
            name: Name of the Realization.
            description: Description of the Realization.
            created_by: Username of the user creating the Realization.
            scenario: Scenario that the Realization will belong to.
            model_root: Path to the tRIBS model directory with output.
            spatial_manager: If given, use this spatial manager to generate visualizations for linked datasets.
        """
        # Create new Realization
        realization = cls(
            name=name,
            description=description,
            created_by=created_by,
        )

        session.add(realization)
        session.commit()

        try:
            realization.init(scenario=scenario, model_root=model_root, spatial_manager=spatial_manager)
        except Exception:
            session.delete(realization)
            session.commit()
            raise

        return realization

    def init(
        self,
        scenario: Scenario,  # noqa: F821
        model_root: str | Path,
        spatial_manager: TribsSpatialManager = None,
    ):
        """Initialize this Realization with the output in the given tRIBS model directory.

        The output of a tRIBSpar run is put together first: the files a serial run writes are written into
        ``model_root`` next to the partition files (see ``merge_parallel_output``). Pass a copy of a model directory
        that must not change.

        The output is collected as far as it can be. What could not be (tRIBSpar output not put together, the mesh
        tRIBS wrote with the output not kept) is logged and listed in ``output_problems``: check it after this.

        Args:
            scenario: Scenario that this Realization belongs to.
            model_root: Path to the tRIBS model directory with output.
            spatial_manager: If given, use this spatial manager to generate visualizations for linked datasets.
        """
        from .dataset import Dataset

        if self.input_file is not None:
            raise RuntimeError('Realization is already initialized.')

        if not isinstance(model_root, Path):
            model_root = Path(model_root)

        if not model_root.is_dir():
            raise FileNotFoundError(f'model_root "{model_root}" is not a directory.')

        # Set the scenario
        self.scenario = scenario

        # Iterate through output file cards and fields in the input files and split into datasets by type
        session = object_session(self)
        project = scenario.project
        tribs_input = copy.deepcopy(scenario.input_file)
        out_base = self._output_base(tribs_input, 'OUTFILENAME', model_root)
        problems = []

        # A tRIBSpar run writes each output once per partition (<name>.0, <name>.1, ...): put them together first, in
        # the files a serial run writes, which are the ones collected below. Like each output dataset, this is done as
        # far as it can be: what it could not put together is not collected.
        for base in (out_base, self._output_base(tribs_input, 'OUTHYDROFILENAME', model_root)):
            if base is None:
                continue
            try:
                merge_parallel_output(base)
            except Exception as e:
                log.exception(f'Failed to put together the tRIBSpar output of {base.name}. Skipping...')
                problems.append(f'The tRIBSpar output of {base.name} could not be put together: {e}')

        for card, field in tribs_input.files(mode=tribs_input.FilesMode.OUTPUT_ONLY):
            # Get paths for the card
            existing_file_paths = tribs_input.expand_paths(card, model_root)

            # tRIBS writes the Voronoi polygon file (<OUTFILENAME>_voi) alongside the spatial variable output.
            # Keep it with the spatial output datasets: it is used to render the variables on the Voronoi cells.
            voi_path = Path(model_root) / f'{tribs_input.get_value(card).path}_voi'
            if voi_path.is_file():
                for ext in VORONOI_OUTPUT_EXTENSIONS:
                    if existing_file_paths.get(ext) and voi_path not in existing_file_paths[ext]:
                        existing_file_paths[ext].append(voi_path)

            # NOTE: Both output cards expect existing_file_paths to be a dictionary of file paths so assuming that here
            # Create a dataset for each
            for ext, file_paths in existing_file_paths.items():
                if len(file_paths) < 1:
                    continue

                dataset_attrs = FILE_TO_DATASET.get(card, {})
                card_path = Path(tribs_input.get_value(card).path)
                # NOTE: Both output cards expect basenames so assuming that here
                relative_path = model_root / card_path.parent

                try:
                    # Create new Dataset
                    dataset_type = dataset_attrs.get("dataset_type", {}).get(ext, card)
                    dataset = Dataset.new(
                        session=session,
                        name=dataset_attrs.get('dataset_name', {}).get(ext, card),
                        description=f'{dataset_attrs.get("dataset_name", {}).get(ext, card)} for {self.name}.',
                        created_by=self.created_by,
                        project=project,
                        dataset_type=dataset_type,
                        srid=scenario.srid if dataset_type in Dataset.SpatialDatasetTypes else None,
                        link=self,
                        items=file_paths,
                        relative_to=relative_path,
                        organizations=self.organizations,
                    )

                except Exception as e:
                    log.exception(
                        f'Failed to initialize Dataset "{dataset_attrs.get("dataset_name", {}).get(ext, "UNKNOWN")}" '
                        f'for card "{card}". Skipping...'
                    )
                    problems.append(
                        f'The {dataset_attrs.get("dataset_name", {}).get(ext, ext)} of {card} could not be '
                        f'collected: {e}'
                    )
                    continue

                field.file_database_paths.append(
                    FileDatabasePath(
                        resource_id=dataset.id,
                        file_collection_id=dataset.file_collection.id,
                        file_collection_paths=[f for f in dataset.file_collection_client.files if '__meta__' not in f]
                    )
                )

        # The mesh the output is drawn on, when there is output to draw. Without it the output is drawn on the
        # scenario mesh, whose node order may not be the output's: the output is kept, and the caller told.
        if out_base is not None and self.linked_datasets:
            try:
                output_mesh = self._add_output_mesh(session, project, scenario, tribs_input, out_base)
            except Exception as e:
                log.exception(f'Could not keep the mesh tRIBS wrote with {out_base.name}; output is drawn on the '
                              f'scenario mesh instead.')
                problems.append(f'The mesh tRIBS wrote with {out_base.name} could not be kept: {e}')
            else:
                if output_mesh is None:
                    problems.append(
                        f'The run wrote no mesh with {out_base.name}: there are no {out_base.name}.nodes, .edges, '
                        f'.tri and .z files.'
                    )

        self.output_problems = problems
        self.input_file = tribs_input
        session.commit()

        if not self.linked_datasets:
            log.warning(
                f'No output datasets were created for Realization "{self.name}" ({self.id}) from model_root '
                f'"{model_root}". Verify that the output file paths in the Scenario input file exist relative to '
                f'the model root.'
            )

        # Generate visualization if spatial_manager is given
        if spatial_manager is not None:
            for dataset in self.linked_datasets:
                try:
                    dataset.generate_visualization(session=session, spatial_manager=spatial_manager)
                except Exception:
                    log.exception(
                        f'Failed to generate visualization for Dataset named "{dataset.name}" ({dataset.id}).'
                    )

    @staticmethod
    def _output_base(tribs_input, card: str, model_root: Path) -> Path | None:
        """The base name of the output files of ``card`` (OUTFILENAME, OUTHYDROFILENAME) in ``model_root``."""
        path = getattr(tribs_input.get_value(card), 'path', None)
        return model_root / path if path else None

    def _add_output_mesh(self, session: Session, project, scenario, tribs_input, out_base: Path):
        """Keep the mesh tRIBS wrote with the output, in node ID order, and the run's _voi file in one dataset
        linked to this Realization: the output is drawn on it (see ``TribsSpatialManager.output_mesh_dataset``). It is
        listed with the OUTFILENAME output, so an export writes it where tRIBS wrote it.

        Returns:
            The Output Mesh dataset, or None when the run wrote no mesh.

        Raises:
            ValueError: When the mesh files do not agree with each other (see ``write_output_mesh``).
        """
        from .dataset import Dataset
        with tempfile.TemporaryDirectory() as mesh_dir:
            mesh_base = write_output_mesh(out_base, mesh_dir)
            if mesh_base is None:
                log.warning(
                    f'The run wrote no mesh with {out_base.name}; output is drawn on the scenario mesh instead.'
                )
                return None
            dataset = Dataset.new(
                session=session,
                name=OUTPUT_MESH_DATASET_NAME,
                description=f'The mesh tRIBS wrote with the output of {self.name}.',
                created_by=self.created_by,
                project=project,
                dataset_type=DatasetTypes.TRIBS_OUTPUT_MESH,
                srid=scenario.srid,
                link=self,
                items=sorted(Path(mesh_dir).iterdir()),
                organizations=self.organizations,
            )
        tribs_input.get_value('OUTFILENAME').file_database_paths.append(
            FileDatabasePath(
                resource_id=dataset.id,
                file_collection_id=dataset.file_collection.id,
                file_collection_paths=[f for f in dataset.file_collection_client.files if '__meta__' not in f]
            )
        )
        return dataset

    def export(self, directory: Path | str, with_datasets: bool = True):
        """Export the input file, input datasets, and output datasets for this Realization.

        Args:
            directory: Directory to export the input file and input files to.
        """
        from .dataset import Dataset

        dir_path = Path(directory)
        dir_path.mkdir(parents=True, exist_ok=True)

        # Export the input file
        self.input_file.to_input_file(dir_path)

        if not with_datasets:
            return

        # Export input datasets
        self.scenario._export_input_datasets(self.input_file, dir_path)

        # Export output datasets
        session = object_session(self)
        for _card, field in self.input_file.files(mode=self.input_file.FilesMode.OUTPUT_ONLY):
            for fdp in field.file_database_paths:
                if not fdp.resource_id:
                    continue

                dataset = session.query(Dataset).get(fdp.resource_id)
                if dataset is not None:
                    dataset.export(dir_path / Path(field.path).parent)

    def serialize_custom_fields(self, d: dict):
        """Hook for app-specific subclasses to add additional fields to serialization.

        Args:
            base: Base serialized Resource dictionary.

        Returns:
            dict: Serialized Resource.
        """
        # Remove the input_file from attributes
        d['attributes'].pop('input_file')

        # Add custom properties for Projects
        d['attributes'].pop('tribs_version', None)
        d.update({
            'tribs_version': self.tribs_version,
            'input_file': self.input_file.model_dump() if self.input_file else None,
            'linked_datasets': [{
                'id': dataset.id,
                'name': dataset.name
            } for dataset in self.linked_datasets],
        })

        return d

    def delete_children(self):
        """Delete all children of this Realization."""
        session = object_session(self)

        for dataset in self.linked_datasets:
            session.delete(dataset)

        session.commit()
