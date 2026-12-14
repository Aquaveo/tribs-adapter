"""Option values of the tRIBS 6 input file (*.in). The 5.x values are in tribs_adapter.io.legacy.options."""
from enum import IntEnum


class OptMeshInput(IntEnum):
    """Options for OPTMESHINPUT"""
    tMesh = 1
    points = 2


class OptRainSource(IntEnum):
    """Options for RAINSOURCE"""
    grids = 1
    rainGauges = 2


class OptRainDistribution(IntEnum):
    """Options for RAINDISTRIBUTION"""
    spatiallyDistributed = 0
    meanArealPrecip = 1


class OptEvapTrans(IntEnum):
    """Options for OPTEVAPOTRANS"""
    inactive = 0
    penmanMonteith = 1
    panEvaporation = 2


class OptSnow(IntEnum):
    """Options for OPTSNOW"""
    inactive = 0
    singleLayer = 1


class OptHillAlbedo(IntEnum):
    """Options for HILLALBOPT"""
    snow = 0
    landuse = 1
    dynamic = 2


class OptRadShelt(IntEnum):
    """Options for OPTRADSHELT"""
    local = 0
    remoteDiffuse = 1
    remoteEntire = 2
    noSheltering = 3


class OptIntercept(IntEnum):
    """Options for OPTINTERCEPT"""
    inactive = 0
    canopyWaterBalance = 1


class OptLanduse(IntEnum):
    """Options for OPTLANDUSE"""
    static = 0
    dynamic = 1
    staticGrids = 2


class OptLuInterp(IntEnum):
    """Options for OPTLUINTERP"""
    constant = 0
    linear = 1


class OptGFlux(IntEnum):
    """Options for GFLUXOPTION"""
    inactive = 0
    tempGradient = 1
    forceRestore = 2


class OptMetData(IntEnum):
    """Options for METDATAOPTION"""
    inactive = 0
    stations = 1
    hydroMetGrid = 2


class OptBedrock(IntEnum):
    """Options for OPTBEDROCK"""
    uniform = 0
    gridded = 1


class OptGroundwater(IntEnum):
    """Options for OPTGROUNDWATER"""
    moduleOff = 0
    moduleOn = 1


class OptWidthInterpolation(IntEnum):
    """Options for WIDTHINTERPOLATION"""
    measuredAndObservered = 0
    measuredOnly = 1


class OptGwFile(IntEnum):
    """Options for OPTGWFILE"""
    grid = 0
    voronoi = 1


class OptRunon(IntEnum):
    """Options for OPTRUNON"""
    noRunon = 0
    runon = 1


class OptSoilType(IntEnum):
    """Options for OPTSOILTYPE"""
    tabular = 0
    gridded = 1


class OptReservoir(IntEnum):
    """Options for OPTRESERVOIR"""
    inactive = 0
    active = 1


class OptPercolation(IntEnum):
    """Options for OPTPERCOLATION. tRIBS 6 lists a Green-Ampt method (3) as in development and exits on it."""
    inactive = 0
    constantLoss = 1
    constantLossTransient = 2


class OptRestartMode(IntEnum):
    """Options for RESTARTMODE"""
    inactive = 0
    writeOnly = 1
    readOnly = 2
    readAndWrite = 3


class OptParallelMode(IntEnum):
    """Options for PARALLELMODE"""
    serial = 0
    parallel = 1
    partitionOnly = 2


class OptGraph(IntEnum):
    """Options for GRAPHOPTION: how tRIBS partitions the reaches when no GRAPHFILE exists."""
    surfaceFlow = 0
    surfaceSubsurfaceFlow = 1
    surfaceSubsurfaceFlowHeadwaters = 2


class OptSpatial(IntEnum):
    """Options for OPTSPATIAL"""
    spatialoutputOff = 0
    spatialoutputOn = 1
