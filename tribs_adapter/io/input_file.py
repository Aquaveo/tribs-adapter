"""The tRIBS 6 input file (*.in) as a model. The 5.x model is in tribs_adapter.io.legacy.input_file."""
import copy
from enum import auto, unique
from datetime import datetime
from pathlib import Path
from typing import Any, Generator, Tuple, get_args
import warnings

from pydantic import BaseModel, BeforeValidator, ConfigDict
from strenum import StrEnum  # TODO: Replace with built-in StrEnum when upgrade to >= Python 3.11
from typing_extensions import Annotated

from tribs_adapter.io.options import (
    OptBedrock, OptEvapTrans, OptGFlux, OptGraph, OptGroundwater, OptGwFile, OptHillAlbedo, OptIntercept, OptLanduse,
    OptLuInterp, OptMeshInput, OptMetData, OptParallelMode, OptPercolation, OptRadShelt, OptRainDistribution,
    OptRainSource, OptSpatial, OptReservoir, OptRestartMode, OptRunon, OptSnow, OptSoilType, OptWidthInterpolation
)
from tribs_adapter.io.file_paths import NOT_SET, FileDatabasePath, FileDatabasePathCollection
import tribs_adapter.io.renderer as renderer
from tribs_adapter.io.util import datetime_from_str, parse_in_file
from tribs_adapter.common.file_to_dataset import FILE_TO_DATASET

# What marks an input file as tRIBS 5.x. Several option numbers stay valid in tRIBS 6 with another meaning
# (RAINSOURCE 2 was radar and is rain gauges now), so a 5.x file must be refused, not read.
LEGACY_OPTION_VALUES = {  # card -> smallest value that only tRIBS 5.x has
    'OPTMESHINPUT': 3,
    'RAINSOURCE': 3,
    'OPTINTERCEPT': 2,
    'OPTEVAPOTRANS': 3,
}
LEGACY_ONLY_CARDS = ('OPTHEADER', 'OPTVIZ', 'CONVERTDATA', 'STOCHASTICMODE', 'FORECASTMODE', 'OUTHYDROFILENAME')


class InputFileError(ValueError):
    """A tRIBS input file, or a file it names, cannot be used. The message is written for the person who gave it."""


class LegacyInputFileError(InputFileError):
    """The input file is in the tRIBS 5.x format. `cards` lists what gives it away, e.g. ['RAINSOURCE 3']."""
    def __init__(self, file_name: str, cards: list[str]):
        super().__init__(file_name, cards)
        self.file_name = file_name
        self.cards = cards

    def __str__(self):
        return (
            f'"{self.file_name}" is a tRIBS 5 input file, which tRIBS 6 cannot run ({", ".join(self.cards)}). '
            'Convert the model to the tRIBS 6 format and upload it again.'
        )


def find_legacy_cards(flat_dict: dict[str, Any]) -> list[str]:
    """What in the given cards (card -> value text) only a tRIBS 5.x input file has. Empty for a tRIBS 6 file."""
    found = []
    for card, first_legacy_value in LEGACY_OPTION_VALUES.items():
        value = str(flat_dict.get(card, '')).split('#')[0].strip()
        try:
            number = float(value)
        except ValueError:
            continue  # not a number: the model says what is wrong with it
        if number >= first_legacy_value:
            found.append(f'{card} {value}')
    found.extend(card for card in LEGACY_ONLY_CARDS if flat_dict.get(card) not in (None, '', NOT_SET))
    return found


# Supporting Types and Models ---------------------------------------------------------------------------------------- #
TribsDatetime = Annotated[datetime, BeforeValidator(lambda v: datetime_from_str(v))]


class CardGroup(BaseModel):
    """A group of cards. A value assigned to a card is validated, so set_value takes the same raw values a file has."""
    model_config = ConfigDict(validate_assignment=True)


class TimeVariables(CardGroup):
    STARTDATE: TribsDatetime | None = datetime.now()
    RUNTIME: float = 1440.0
    TIMESTEP: float = 3.75
    GWSTEP: float = 30.0
    METSTEP: float = 60.0
    RAININTRVL: float = 1.0
    OPINTRVL: float = 1.0
    SPOPINTRVL: float = 168.0
    INTSTORMMAX: float = 1000.0
    RAINSEARCH: float = 24.0


class RoutingVariables(CardGroup):
    BASEFLOW: float = 0.01
    KINEMVELCOEF: float = 25.0
    FLOWEXP: float = 0.4
    CHANNELROUGHNESS: float = 0.3
    CHANNELWIDTH: float = 10.0
    CHANNELWIDTHCOEFF: float = 2.3
    CHANNELWIDTHEXPNT: float = 0.5
    CHANNELWIDTHFILE: FileDatabasePath = FileDatabasePath()


class MeteorologicalVariables(CardGroup):
    TLINKE: float = 2.0
    TEMPLAPSE: float = -0.0065
    PRECLAPSE: float = 0.0
    # Where the watershed is, for the position of the sun. tRIBS needs all three when OPTEVAPOTRANS is not 0.
    UTCOFFSET: float | None = None  # hours
    CENTROIDLAT: float | None = None  # decimal degrees
    CENTROIDLONG: float | None = None  # decimal degrees, west negative


class RunParameters(CardGroup):
    time_variables: TimeVariables = TimeVariables()
    routing_variables: RoutingVariables = RoutingVariables()
    meteorological_variables: MeteorologicalVariables = MeteorologicalVariables()


# Run Options -------------------------------------------------------------------------------------------------------- #
class RunOptions(CardGroup):
    OPTMESHINPUT: OptMeshInput = OptMeshInput.tMesh
    RAINSOURCE: OptRainSource = OptRainSource.rainGauges
    OPTEVAPOTRANS: OptEvapTrans = OptEvapTrans.penmanMonteith
    OPTSNOW: OptSnow = OptSnow.singleLayer
    HILLALBOPT: OptHillAlbedo = OptHillAlbedo.dynamic
    OPTRADSHELT: OptRadShelt = OptRadShelt.local
    OPTINTERCEPT: OptIntercept = OptIntercept.canopyWaterBalance
    OPTLANDUSE: OptLanduse = OptLanduse.static
    OPTLUINTERP: OptLuInterp = OptLuInterp.constant
    GFLUXOPTION: OptGFlux = OptGFlux.forceRestore
    METDATAOPTION: OptMetData = OptMetData.hydroMetGrid
    OPTBEDROCK: OptBedrock = OptBedrock.gridded
    OPTGROUNDWATER: OptGroundwater = OptGroundwater.moduleOn
    WIDTHINTERPOLATION: OptWidthInterpolation = OptWidthInterpolation.measuredAndObservered
    OPTGWFILE: OptGwFile = OptGwFile.grid
    OPTRUNON: OptRunon = OptRunon.noRunon
    OPTRESERVOIR: OptReservoir = OptReservoir.inactive
    OPTSOILTYPE: OptSoilType = OptSoilType.tabular
    OPTPERCOLATION: OptPercolation = OptPercolation.inactive


# Files and Pathnames ------------------------------------------------------------------------------------------------ #
class MeshGeneration(CardGroup):
    INPUTDATAFILE: FileDatabasePath = FileDatabasePath()
    POINTFILENAME: FileDatabasePath = FileDatabasePath()


class ResamplingGrids(CardGroup):
    SOILTABLENAME: FileDatabasePath = FileDatabasePath()
    SOILMAPNAME: FileDatabasePath = FileDatabasePath()
    LANDTABLENAME: FileDatabasePath = FileDatabasePath()
    LANDMAPNAME: FileDatabasePath = FileDatabasePath()
    GWATERFILE: FileDatabasePath = FileDatabasePath()
    DEMFILE: FileDatabasePath = FileDatabasePath()
    RAINFILE: FileDatabasePath = FileDatabasePath()
    RAINEXTENSION: str = ""
    RAINDISTRIBUTION: OptRainDistribution = OptRainDistribution.spatiallyDistributed
    DEPTHTOBEDROCK: float = 10.0
    BEDROCKFILE: FileDatabasePath = FileDatabasePath()
    LUGRID: FileDatabasePath = FileDatabasePath()
    SCGRID: FileDatabasePath = FileDatabasePath()


class MeteorologicalData(CardGroup):
    HYDROMETSTATIONS: FileDatabasePath = FileDatabasePath()
    HYDROMETGRID: FileDatabasePath = FileDatabasePath()
    GAUGESTATIONS: FileDatabasePath = FileDatabasePath()


class ReservoirData(CardGroup):
    RESPOLYGONID: FileDatabasePath = FileDatabasePath()
    RESDATA: FileDatabasePath = FileDatabasePath()


class ModuleData(CardGroup):
    """Parameter files of optional modules. tRIBS uses built-in values for a file that is not given."""
    SNOWFILENAME: FileDatabasePath = FileDatabasePath()  # snow parameters (*.spf)
    RSPARAMFILE: FileDatabasePath = FileDatabasePath()  # stomatal resistance parameters


class OutputData(CardGroup):
    OUTFILENAME: FileDatabasePathCollection = FileDatabasePathCollection()
    NODEOUTPUTLIST: FileDatabasePath = FileDatabasePath()
    HYDRONODELIST: FileDatabasePath = FileDatabasePath()
    OUTLETNODELIST: FileDatabasePath = FileDatabasePath()
    OPTSPATIAL: OptSpatial = OptSpatial.spatialoutputOn
    DYNVARFILE: FileDatabasePath = FileDatabasePath()  # which variables go into the spatial output


class FilesAndPathnames(CardGroup):
    mesh_generation: MeshGeneration = MeshGeneration()
    resampling_grids: ResamplingGrids = ResamplingGrids()
    meteorological_data: MeteorologicalData = MeteorologicalData()
    output_data: OutputData = OutputData()
    reservoir_data: ReservoirData = ReservoirData()
    module_data: ModuleData = ModuleData()


# Modes -------------------------------------------------------------------------------------------------------------- #
class ChannelTransmissionLosses(CardGroup):
    CHANNELCONDUCTIVITY: float = 0.0
    TRANSIENTCONDUCTIVITY: float = 0.0
    TRANSIENTTIME: float = 0.0
    CHANNELPOROSITY: float = 0.0
    CHANPOREINDEX: float = 0.0
    CHANPSIB: float = 0.0


class RestartMode(CardGroup):
    RESTARTMODE: OptRestartMode = OptRestartMode.inactive
    RESTARTINTRVL: float | None = None  # hours; only read when RESTARTMODE writes restart files
    RESTARTDIR: FileDatabasePath = FileDatabasePath()
    RESTARTFILE: FileDatabasePath = FileDatabasePath()


class ParallelMode(CardGroup):
    PARALLELMODE: OptParallelMode = OptParallelMode.parallel
    GRAPHOPTION: OptGraph = OptGraph.surfaceFlow
    GRAPHFILE: FileDatabasePath = FileDatabasePath()
    NUMPARTITIONS: int | None = None  # only read with PARALLELMODE 2 (partition only)


class Modes(CardGroup):
    channel_transmission_losses: ChannelTransmissionLosses = ChannelTransmissionLosses()
    restart: RestartMode = RestartMode()
    parallel: ParallelMode = ParallelMode()


# Base Model --------------------------------------------------------------------------------------------------------- #
class tRIBSInput(BaseModel):
    file_name: str = ""
    run_parameters: RunParameters = RunParameters()
    run_options: RunOptions = RunOptions()
    files_and_pathnames: FilesAndPathnames = FilesAndPathnames()
    modes: Modes = Modes()

    @unique
    class FilesMode(StrEnum):
        """tRIBS Model Input File Mode Flags."""
        ALL_FILES = auto()
        INPUT_ONLY = auto()
        OUTPUT_ONLY = auto()

    @property
    def input_file_cards(self):
        """Returns a list of all the cards associated with input files."""
        if not getattr(self, '_input_file_cards', None):
            self._input_file_cards = [c for c in FILE_TO_DATASET.keys() if FILE_TO_DATASET[c]['is_input'] is True]
        return self._input_file_cards

    @property
    def output_file_cards(self):
        """Returns a list of all the cards associated with output files."""
        if not getattr(self, '_output_file_cards', None):
            self._output_file_cards = [c for c in FILE_TO_DATASET.keys() if FILE_TO_DATASET[c]['is_output'] is True]
        return self._output_file_cards

    @property
    def xdf_cards(self):
        """Returns a list of all the cards that point to SDF and GDF files."""
        if not getattr(self, '_xdf_cards', None):
            self._xdf_cards = ['HYDROMETSTATIONS', 'GAUGESTATIONS', 'HYDROMETGRID', 'LUGRID', 'SCGRID']
        return self._xdf_cards

    @classmethod
    def from_input_file(cls, input_file: Path | str) -> "tRIBSInput":
        """Create a new tRIBSInput instance from the contents of the given tRIBS Model Input File (*.in).

        Raises:
            LegacyInputFileError: If the file is in the tRIBS 5.x format.
        """
        flat_dict = parse_in_file(input_file)
        input_file_name = Path(input_file).name
        legacy_cards = find_legacy_cards(flat_dict)
        if legacy_cards:
            raise LegacyInputFileError(input_file_name, legacy_cards)
        return cls.from_flat_dict(flat_dict, input_file_name)

    @classmethod
    def from_flat_dict(cls, flat_dict: dict[str, Any], input_file_name: str) -> "tRIBSInput":
        """Create a new tRIBSInput instance from the given flat dictionary of tRIBS Model Input File data.

        A card whose value is the word None is not set: it becomes None where the card allows that (for example
        RESTARTINTRVL) and is otherwise treated as not given, so it takes its default. Cards that are not part of
        the tRIBS 6 input file are ignored.
        """

        def build(model_class: type[BaseModel]) -> BaseModel:
            """An instance of model_class with its cards, and its nested groups, filled from the flat dictionary."""
            values = {}
            for name, field in model_class.model_fields.items():
                if isinstance(field.annotation, type) and issubclass(field.annotation, BaseModel) \
                        and not issubclass(field.annotation, (FileDatabasePath, FileDatabasePathCollection)):
                    values[name] = build(field.annotation)
                elif name in flat_dict and flat_dict[name] != NOT_SET:
                    values[name] = flat_dict[name]
                elif name in flat_dict and type(None) in get_args(field.annotation):
                    values[name] = None
            return model_class(**values)

        tribs_input = build(cls)
        tribs_input.file_name = input_file_name
        return tribs_input

    def copy_update(self, update_dict: dict) -> "tRIBSInput":
        """Returns a new instance of the tRIBSInput with values updated from the given dictionary."""
        def flatten(d):
            def _flatten(d):
                file_collection_keys = ['file_database_paths', 'resource_id', 'file_collection_id']
                items = []
                for k, v in d.items():
                    if isinstance(v, dict) and not any([i in v for i in file_collection_keys]):
                        items.extend(_flatten(v))
                    else:
                        items.append((k, v))
                return items

            return dict(_flatten(d))

        self_dict = self.model_dump()
        self_flat = flatten(self_dict)
        update_flat = flatten(update_dict)
        self_flat.update(update_flat)
        return type(self).from_flat_dict(self_flat, self_flat["file_name"])

    def to_input_file(self, path: Path | str) -> Path:
        """Export this tRIBSInput instance to the tRIBS Model Input File format (*.in).

        Args:
            path: File path or directory to write the tRIBS Model Input File to.

        Returns:
            Path to the written tRIBS Model Input File.
        """
        # Ensure path is a Path object
        path = Path(path)

        # Existing directory given
        if path.exists() and path.is_dir():
            path = path / self.file_name if self.file_name else path / "tRIBS.in"

        # Non-existing directory given
        elif not path.exists() and not path.suffix:
            path.mkdir(parents=True, exist_ok=True)
            path = path / self.file_name if self.file_name else path / "tRIBS.in"

        # Export model data to Python dict for template context
        context = self.model_dump()
        rendered = renderer.render('input_file.in.jinja', context)
        with open(path, 'w') as f:
            f.write(rendered)
        return path

    @staticmethod
    def _is_group(field: Any) -> bool:
        """True for a group of cards, False for a card's value (file path models are values)."""
        return isinstance(field, BaseModel) and not isinstance(field, (FileDatabasePath, FileDatabasePathCollection))

    def files(self, /, mode: FilesMode = FilesMode.ALL_FILES) -> Generator[Tuple[str, FileDatabasePath], None, None]:
        """Generator that yields the file cards that were given a value, with their value.

        Args:
            mode: Mode flag to filter the yielded file fields by. Defaults to FilesMode.ALL_FILES.
        """
        def _yield_file_fields(model: BaseModel) -> Generator[FileDatabasePath, None, None]:
            for card in type(model).model_fields:
                field = getattr(model, card)
                if self._is_group(field):
                    yield from _yield_file_fields(field)
                elif card in model.model_fields_set and isinstance(field,
                                                                   (FileDatabasePath, FileDatabasePathCollection)):
                    if mode == self.FilesMode.INPUT_ONLY and card not in self.input_file_cards:
                        continue  # Skip non-input file fields
                    elif mode == self.FilesMode.OUTPUT_ONLY and card not in self.output_file_cards:
                        continue  # Skip non-output file fields
                    yield card, field

        yield from _yield_file_fields(self)

    def get_value(self, card: str, default: Any = None) -> str | Any:
        """Get the value of the given card.

        Args:
            card: The card to get the value of.
            default: What to return for a card that was not given a value, or that the input file does not have.

        Returns:
            The value of the given card.
        """
        def _get_card_value(model: BaseModel, card: str) -> str | None:
            for c in type(model).model_fields:
                field = getattr(model, c)
                if c == card:
                    return field if c in model.model_fields_set else None
                elif self._is_group(field):
                    val = _get_card_value(field, card)
                    if val is not None:
                        return val
            return None

        val = _get_card_value(self, card)

        return val if val is not None else default

    def set_value(self, card: str, value: Any) -> "tRIBSInput":
        """Set the value of the given card, whether or not it had a value before.

        Args:
            card: The card to set the value of.
            value: The value to set the card to.

        Returns:
            The updated tRIBSInput instance.

        Raises:
            KeyError: If the tRIBS 6 input file has no such card.
        """
        def _set_card_value(model: BaseModel, card: str, value: Any) -> bool:
            for c in type(model).model_fields:
                if c == card:
                    setattr(model, c, value)
                    return True
                field = getattr(model, c)
                if self._is_group(field) and _set_card_value(field, card, value):
                    return True
            return False

        if not _set_card_value(self, card, value):
            raise KeyError(f'"{card}" is not a card of the tRIBS 6 input file.')
        return self

    def get_expected_file_extensions(self, card: str) -> list[str]:
        """Get the expected file extensions for the given card.

        Args:
            card: The card to get the expected file extensions for.

        Returns:
            The expected file extensions for the given card.
        """
        dataset_attrs = FILE_TO_DATASET.get(card, None)
        if dataset_attrs is None:
            raise ValueError(f"Invalid card: card must be one of: {list(FILE_TO_DATASET.keys())}")

        file_extensions = copy.deepcopy(dataset_attrs.get('file_extensions', []))
        for i, file_extension in enumerate(file_extensions):
            # Look up extension from specified card value (e.g.: "card:OUTHYDROEXTENSION")
            if file_extension.startswith("card:"):
                file_extension_card = file_extension.split(":")[1]
                file_extension_card_value = self.get_value(file_extension_card)
                if file_extension_card_value:
                    # Replace the "card:<extensioncard>" with the actual extension value
                    file_extensions[i] = file_extension_card_value
                else:
                    # No value provided in extension card, so remove "card:<extensioncard>"
                    file_extensions.pop(i)
        return file_extensions

    def expand_paths(self, card: str, model_root: Path | str, only_existing: bool = True) -> list[Path]:
        """Expand basename and directory paths and validate file paths for a given file card.

        Args:
            card: The card to expand paths for.

        Returns:
            A list of expanded file paths.
        """
        dataset_attrs = FILE_TO_DATASET.get(card, None)
        if dataset_attrs is None:
            raise ValueError(f"Invalid card: card must be one of: {list(FILE_TO_DATASET.keys())}")

        # Determine expected file_extensions
        expected_file_extensions = self.get_expected_file_extensions(card)

        # Get file path / pattern that is specified in the input file
        file_path = Path(model_root) / self.get_value(card).path
        expanded_file_paths = []
        file_expected = not dataset_attrs.get('is_directory', False) and not dataset_attrs.get('is_basename', False)

        # File cards
        if file_expected:
            if file_path.is_dir():
                warnings.warn(
                    f'Card "{card}" expects file value to be a file path, '
                    f'but value "{file_path}" is a directory. Skipping.',
                    stacklevel=2
                )
                return []
            elif expected_file_extensions and not any([file_path.name.endswith(e) for e in expected_file_extensions]):
                warnings.warn(
                    f'Card "{card}" expects a file with one of the following extensions: '
                    f'{", ".join(expected_file_extensions)}, but value is "{str(file_path)}". Skipping.',
                    stacklevel=2
                )
                return []
            expanded_file_paths = [file_path]

        # Expand directory
        elif dataset_attrs.get('is_directory', False):
            for e in expected_file_extensions:
                expanded_file_paths.extend([p for p in file_path.glob(f'**/*{e}')])

        # Expand basename
        else:
            path_dir = file_path.parent
            basename = file_path.name
            for e in expected_file_extensions:
                expanded_file_paths.extend(path_dir.glob(f'{basename}*{e}'))

        # Collect only existing files
        if not only_existing:
            return expanded_file_paths

        existing_file_paths = []
        for f in expanded_file_paths:
            if f.exists():
                existing_file_paths.append(f)
            else:
                warnings.warn(f'Card "{card}" expects file "{f}", but it does not exist.', stacklevel=2)

        # Handle files listed in SDF and GDF files
        if card in self.xdf_cards and len(existing_file_paths) >= 1:
            # Iterate over a copy: the nested files must not be parsed as SDF/GDF files themselves
            for f in list(existing_file_paths):
                existing_file_paths.extend(self.paths_from_xdf(model_root, f))

        # Handle group by file extension
        if dataset_attrs.get('group_by_file_extension', False):
            grouped_file_paths = {}
            for e in expected_file_extensions:
                grouped_file_paths[e] = [p for p in existing_file_paths if p.name.endswith(e)]
            existing_file_paths = grouped_file_paths

        return existing_file_paths

    def paths_from_xdf(self, model_root: Path | str, file_path: Path | str) -> list[Path]:
        """Extract a list of files from a tRIBS 6 SDF or GDF file (comma separated, one header line).

        Args:
            model_root: The root directory of the model files.
            file_path: The path to the SDF or GDF file.

        Returns:
            A list of paths to files listed in the SDF or GDF file.
        """
        GDF = '.gdf'
        SDF = '.sdf'
        NO_DATA = 'NO_DATA'  # a GDF variable that has no grids
        paths = []
        model_root = Path(model_root)
        file_path = Path(file_path)

        with file_path.open() as f:
            lines = [line.strip() for line in f.readlines()]

        # SDF: ID,DataFile,Northing,Easting,Elevation or GDF: Variable,BasePath,FileExtension
        min_cols = 3 if file_path.suffix == GDF else 2
        for line_number, line in enumerate(lines[1:], start=2):  # the first line names the columns
            if not line:
                continue
            cols = [col.strip() for col in line.split(',')]
            if len(cols) < min_cols:
                raise InputFileError(
                    f'line {line_number} of "{file_path.name}" does not have the {min_cols} or more comma separated '
                    f'values of a tRIBS 6 {file_path.suffix} file ("{line}"). A tRIBS 5 {file_path.suffix} file must '
                    'be converted.'
                )
            if not cols[1] or cols[1] == NO_DATA:
                continue
            nested_file_path = model_root / Path(cols[1])

            if file_path.suffix == SDF:
                if not nested_file_path.exists():
                    warnings.warn(
                        f'File "{file_path.name}" expects file "{nested_file_path}", '
                        'but it does not exist.',
                        stacklevel=2
                    )
                    continue
                paths.append(nested_file_path)

            if file_path.suffix == GDF:
                # File
                if nested_file_path.is_file():
                    paths.append(nested_file_path)
                    continue
                # Directory
                elif nested_file_path.is_dir():
                    nested_file_paths = [p for p in nested_file_path.glob(f'*{cols[2]}')]
                # Basename
                else:
                    nested_file_paths = [p for p in nested_file_path.parent.glob(f'{nested_file_path.name}*{cols[2]}')]

                if nested_file_paths:
                    for n in nested_file_paths:
                        paths.append(n)
                else:
                    warnings.warn(
                        f'GDF file "{file_path.name}" expects file "{nested_file_path}" with extension "{cols[2]}", '
                        'but it could not be found.',
                        stacklevel=2
                    )

        return paths
