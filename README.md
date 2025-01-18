# EthanQuay Studio

Copyright (c) 2026 Ethan Quay / 阙华庭（Quehuating）.

A desktop engineering workbench for local analysis, replay, visualization, and AI-assisted workflows. The public source repository is [EthanQuay-Studio](https://github.com/Ethan-Quay/EthanQuay-Studio).

## License

This source export uses the custom [EthanQuay Source-Available Non-Commercial License 1.0](LICENSE), identifier `LicenseRef-EthanQuay-SANCL-1.0`.

The license allows private personal use by a natural person. It prohibits company internal research and development, employer or client work, commercial evaluation, proof of concept, benchmarking, procurement review, integration, staging, production, cloud hosting, paid support, consulting, monetized distribution, and every other use that benefits a commercial or organized entity. These prohibitions apply even when the use is free, internal, temporary, experimental, or non-production.

Any company, organization, institution, government body, nonprofit, employee, contractor, consultant, or customer requires a separate written license from Ethan Quay / 阙华庭（Quehuating）.

This is source-available software. It is not an OSI-approved open-source license.

## Public export boundary

This export contains source code and general-purpose tests from a larger private workspace. Private project history, credentials, runtime state, vehicle data, build outputs, native host fixtures, and environment-specific records were intentionally excluded. Example identifiers in source and tests are placeholders.

## Layout

- `src/` contains the application modules.
- `src/core/` contains process, runtime, project, and debugging services.
- `src/qt_ui/` contains the Qt user interface.
- `src/analysis/`, `src/replay/`, and `src/capture/` contain local data workflows.
- `src/tests/` contains application tests that do not require private project inputs.

## Running locally

Use a supported Python environment with the dependencies listed in `src/requirements.txt`. The workbench is designed for local use and does not upload project data by itself. Configure any external model or relay endpoint explicitly through the application settings.

The included examples are synthetic. Real vehicle, firmware, company, user, and workstation identifiers are not part of this export.

## EXE and DLL build sources

The public export includes the EXE packager, DLL builders, native host boundaries, current-host adapter, compatibility shims, and public A2L template. Read [BUILD.md](BUILD.md) for the build commands and the external input boundary.

The public repository contains construction logic and host interface code. Formal algorithm sources, firmware projects, real vehicle data, calibration assets, and target-specific headers remain external inputs supplied by the user in a separately authorized environment.
