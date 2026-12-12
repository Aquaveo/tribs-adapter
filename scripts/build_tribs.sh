#!/usr/bin/env bash
# Build the tRIBS binaries bundled in tribs_adapter/tribs: tRIBS (serial) and tRIBSpar (MPI).
#
# Run it on the oldest system the binaries must run on. That is the fhmb-condor worker image, which is
# Ubuntu 22.04 with OpenMPI 4.1 from apt: a binary runs on the glibc it was built against or newer, and
# tRIBSpar needs the libmpi.so.40 of OpenMPI 4. The "Build tRIBS" workflow runs this script in an
# ubuntu:22.04 container; the bundled binaries are that workflow's artifact.
#
# Needs: git, gcc and g++ (C99 and C++17), CMake >= 3.20, Ninja or Make, and OpenMPI with its compiler
# wrappers (apt: build-essential cmake ninja-build git libopenmpi-dev openmpi-bin). METIS is in the tRIBS
# source tree. GDAL is left out, so grids are read as ASCII only.
#
# Usage: scripts/build_tribs.sh [work dir]     -> <work dir>/bin/tRIBS and <work dir>/bin/tRIBSpar
set -euo pipefail

TRIBS_REPO="https://github.com/tRIBS-Model/tRIBS.git"
TRIBS_TAG="v6.0.1"
# The tag has been moved upstream before, so the commit is checked as well.
TRIBS_COMMIT="d0df29e050f0ee3a559fb6e8739dba49029f480a"
TRIBS_BANNER="tRIBS Version 6.0.1, Fall 2026"

WORK="${1:-$PWD/tribs-build}"
GENERATOR="$(command -v ninja >/dev/null && echo Ninja || echo 'Unix Makefiles')"
# libstdc++ and libgcc are linked in, so the binaries do not depend on the build machine's compiler version.
LINK_FLAGS="-static-libstdc++ -static-libgcc -Wl,--as-needed"
# tRIBS uses MPI's C interface only. Without this, mpi.h also declares OpenMPI's C++ bindings, and their inline
# code makes tRIBSpar need libmpi_cxx, which OpenMPI 5 and conda-forge's OpenMPI 4 do not have.
CXX_FLAGS="-DOMPI_SKIP_MPICXX"

mkdir -p "$WORK/bin"
if [ ! -d "$WORK/src" ]; then
    git clone --depth 1 --branch "$TRIBS_TAG" "$TRIBS_REPO" "$WORK/src"
fi
actual_commit="$(git -C "$WORK/src" rev-parse HEAD)"
if [ "$actual_commit" != "$TRIBS_COMMIT" ]; then
    echo "error: $WORK/src is at $actual_commit, expected $TRIBS_COMMIT for $TRIBS_TAG." >&2
    echo "       Either the tag was moved upstream or the work dir holds an older checkout (delete it)." >&2
    exit 1
fi

build() {  # build <build dir> <extra cmake options...>
    local build_dir="$1"
    shift
    cmake -S "$WORK/src" -B "$build_dir" -G "$GENERATOR" -DCMAKE_BUILD_TYPE=Release \
        -DWITH_GDAL=OFF -DCMAKE_CXX_FLAGS="$CXX_FLAGS" -DCMAKE_EXE_LINKER_FLAGS="$LINK_FLAGS" "$@"
    cmake --build "$build_dir" -j "$(nproc)"
}

build "$WORK/build-serial"
build "$WORK/build-parallel" -Dparallel=ON
cp "$WORK/build-serial/tRIBS" "$WORK/build-parallel/tRIBSpar" "$WORK/bin/"
strip "$WORK/bin/tRIBS" "$WORK/bin/tRIBSpar"

# Check what was built: the version, and that each binary needs exactly the libraries it is meant to.
SYSTEM_LIBS='libc\.so\.6|libm\.so\.6|libpthread\.so\.0|ld-linux-x86-64\.so\.2'

check() {  # check <binary name> <regex of the libraries it may need>
    local exe="$WORK/bin/$1" allowed="$2" banner needed unexpected
    # Run without a control file, tRIBS prints its banner and exits with an error.
    banner="$(timeout 60 "$exe" 2>&1 || true)"
    if ! grep -qF "$TRIBS_BANNER" <<<"$banner"; then
        echo "error: $1 does not print '$TRIBS_BANNER'" >&2
        exit 1
    fi
    needed="$(objdump -p "$exe" | awk '$1 == "NEEDED" {print $2}')"
    unexpected="$(grep -vxE "$allowed" <<<"$needed" || true)"
    if [ -n "$unexpected" ]; then
        echo "error: $1 needs a library it should not:" $unexpected >&2
        exit 1
    fi
    echo "== $1: $(grep -F 'tRIBS Version' <<<"$banner" | head -n 1 | xargs)"
    echo "   needs:" $needed
    echo "   newest glibc symbols: $(objdump -T "$exe" | grep -o 'GLIBC_[0-9.]*' | sort -uV | tail -n 1)"
}

check tRIBS "$SYSTEM_LIBS"
check tRIBSpar "$SYSTEM_LIBS|libmpi\.so\.40"
if ! objdump -p "$WORK/bin/tRIBSpar" | grep -qF 'libmpi.so.40'; then
    echo "error: tRIBSpar is not linked against libmpi.so.40 (OpenMPI 4)" >&2
    exit 1
fi
sha256sum "$WORK/bin/tRIBS" "$WORK/bin/tRIBSpar"
