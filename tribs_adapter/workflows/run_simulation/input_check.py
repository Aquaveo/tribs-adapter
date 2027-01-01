"""Check, before tRIBS starts, that the files its control file names are there.

tRIBS checks them itself (``tPreProcess::CheckInputFile``), but when one is missing it prints "File ... for parameter
... not found... Correct the .in file and type 'y'" and waits for an answer. A Condor job has nobody to answer: tRIBS
reads the end of its input, takes that for an answer and asks again, without end. In minutes the prompt fills
hundreds of megabytes of the job's log and gigabytes of the MPI daemon's memory, and the one line that names the
missing file is buried in it.
"""
from dataclasses import dataclass
from pathlib import Path
import re

_CARD_LINE = re.compile(r'^([A-Z][A-Z0-9_]*):')

# The files tRIBS opens while it checks the control file, in its order, each with the option card and the values of
# it for which tRIBS opens the file (None: always). From tPreProcess::CheckInputFile, tRIBS 5.3, with one addition:
# tRIBS checks POINTFILENAME for option 2 only, and with option 8 stops at mesh creation ("Point file name: ... not
# found") when the file is missing.
CHECKED_FILE_CARDS = (
    ('POINTFILENAME', 'OPTMESHINPUT', (2, 8)),
    ('RESPOLYGONID', 'OPTRESERVOIR', (1, )),
    ('RESDATA', 'OPTRESERVOIR', (1, )),
    ('SCGRID', 'OPTSOILTYPE', (1, )),
    ('SOILTABLENAME', None, None),
    ('SOILMAPNAME', None, None),
    ('LANDTABLENAME', None, None),
    ('LANDMAPNAME', None, None),
    ('GWATERFILE', None, None),
    ('DEMFILE', 'OPTRADSHELT', (1, 2, 3)),
    ('GAUGESTATIONS', 'RAINSOURCE', (3, )),
    ('BEDROCKFILE', 'OPTBEDROCK', (1, )),
    ('HYDROMETCONVERT', 'CONVERTDATA', (1, )),
    ('GAUGECONVERT', 'CONVERTDATA', (2, )),
    ('HYDROMETSTATIONS', 'METDATAOPTION', (1, )),
    ('HYDROMETGRID', 'METDATAOPTION', (2, )),
    ('LUGRID', 'OPTLANDUSE', (1, )),
    ('WEATHERTABLENAME', 'STOCHASTICMODE', (6, )),
)


@dataclass(frozen=True)
class MissingInputFile:
    """A file the control file names that tRIBS would not find."""
    card: str
    path: str  # as written in the control file; empty when the card has no value

    def __str__(self):
        if not self.path:
            return f'{self.card} has no file name'
        return f'{self.card}: {self.path} not found'


def read_cards(control_file: Path | str) -> dict[str, str]:
    """The cards of a tRIBS control file with their values.

    Args:
        control_file: The control (.in) file.

    Returns:
        The value of each card: the line after the card's own, with the white space around it removed. It is empty
        when that line is blank or is the next card. Of a card written more than once the first counts, as in tRIBS.
    """
    lines = Path(control_file).read_text().splitlines()
    cards = {}
    for number, line in enumerate(lines):
        match = _CARD_LINE.match(line.strip())
        if not match or match.group(1) in cards:
            continue
        value = lines[number + 1].strip() if number + 1 < len(lines) else ''
        cards[match.group(1)] = '' if _CARD_LINE.match(value) else value
    return cards


def _option(cards: dict[str, str], card: str) -> int | None:
    try:
        return int(float(cards[card]))
    except (KeyError, ValueError):
        return None  # tRIBS asks for a missing or unreadable option; that is not this check's concern


def missing_input_files(control_file: Path | str) -> list[MissingInputFile]:
    """The files tRIBS would stop and ask for when started on the given control file.

    Args:
        control_file: The control (.in) file, in the folder tRIBS is run from: the paths in it are relative to it.

    Returns:
        One entry for each card tRIBS opens a file for whose value is empty or is not a file, in tRIBS's order.
    """
    control_file = Path(control_file)
    cards = read_cards(control_file)
    missing = []
    for card, option_card, option_values in CHECKED_FILE_CARDS:
        if option_card is not None and _option(cards, option_card) not in option_values:
            continue
        path = cards.get(card, '')
        if not path or not (control_file.parent / path).is_file():
            missing.append(MissingInputFile(card=card, path=path))
    return missing
