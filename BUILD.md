# Public build guide

Copyright (c) 2026 Ethan Quay / 阙华庭（Quehuating）.

This repository includes the Python EXE packaging code, the native host DLL builders, the host API boundary, and the generic compatibility layer. Real algorithm sources, formal headers, firmware projects, vehicle data, and calibration inputs are intentionally supplied by the user in a separately authorized engineering workspace.

## EXE package

Prepare the Python dependencies in `src/requirements.txt`, then run from the repository root.

```sh
PYTHONPATH=src:src/core python3 -B src/build/build_gui_exe.py --output-root .public-studio
```

The packager includes the application modules, public board tools, optional A2L template files, and a verified host DLL manifest when an active host build exists. It does not bundle a real firmware project or vehicle data.

## Host DLL build

The builders consume a separately authorized embedded project. The project must provide the formal source tree, its Makefile source list, required headers, and the public interfaces referenced by `src/src/host_api.c` or `src/src/host_api_v2.c`.

```sh
PYTHONPATH=src:src/core python3 -B src/build/build.py --repo /path/to/authorized/project
PYTHONPATH=src:src/core python3 -B src/build/build_v2.py --repo /path/to/authorized/project
```

The builder performs source encoding normalization, content hashing, a reproducible host snapshot, GCC compilation, DLL linking, and manifest generation. It does not decrypt protected files, modify the input project, or claim MCU or vehicle validation.

## Native boundary

- `src/src/host_api.c` provides the first host simulation boundary.
- `src/src/host_api_v2.c` provides the extended replay and snapshot boundary.
- `src/current_host/` contains the current project host adapter.
- `src/compat/` contains host-only compatibility shims.
- `src/build/` contains the EXE, DLL, catalog, snapshot, release, and synchronization builders.

A successful host DLL build still depends on the external algorithm project and its legal build inputs. The public repository contains the construction logic and interface code. It does not include private algorithm implementations or real platform data.
