# NavigationUpdater v1.1.0

This release covers all changes since **v1.0.8** (including **v1.0.9** and **v1.1.0**), expanding regional coverage to 15 regions, introducing an integrated regional Display Audio (`D2V` / Gen2V) resources panel and API, and hardening Display Audio downloads, software version matching, and VIN lookups.

## What's New

### Regional Display Audio (`D2V`) Resources Panel & API
- **New API endpoint** `GET /api/display-audio/resources?brand=...&region=...` (and embedded `resources` payload in `GET /api/display-audio/models`) returning curated links filtered by brand and region.
- **Official portals & TSB resources** for all regions, including direct links to regional `update.*.com` portals, factory service/TSB portals (Hyundai Europe GSW, Kia Europe Hotline/KGIS, Genesis Europe Service, Hyundai Global GSW, North America TechInfo, OEMDTC), and local manufacturer portals (`NZ`, `ME`, `BR`, `MX`, `IN`, `ID`, `SG`, `JP`, `RU`, `TR`).
- **Regional communities & technical guides**, highlighting local owner forums and D2V guides (such as HyundaiBoard.de, Kia-Motors.pl, CarWiki.de, Clube HB20, Team-BHP, SerayaMotor, MyCarForum, Minkara, Drive2.ru, Hyundai/Kia Club Türkiye, 4PDA, XDA, Menaco, and Reddit).
- **Integrated Web UI experience:**
  - Automatically displays an inline resources panel in Display Audio mode when the selected region has no public Display Audio packages (e.g., Europe `EUR.D2V`).
  - Added a **Regional / D2V Resources** modal button directly in the Display Audio banner.
  - Added one-click shortcuts to switch to official public Display Audio catalogs (`US`, `CA`, `AU`, `KR`) with a cross-region flashing caution note.

### Expanded Regional Support (15 Regions)
- Added **New Zealand (`NZ`)**, **Middle East (`ME`)**, **Mexico (`MX`)**, and **Singapore (`SG`)** to the backend and UI region selector (`EU`, `US`, `CA`, `KR`, `AU`, `NZ`, `ME`, `BR`, `MX`, `IN`, `ID`, `SG`, `JP`, `RU`, `TR`).
- Fixed regional Release Notes (`/api/notices`) by automatically using the region-specific language codes required by the HMG API (`E1` for `IN`/`ID`/`SG`, `TR` for `TR`, `JA` for `JP`, `KO` for `KR`, and `EN` by default), while still allowing explicit `lang` overrides.

### Display Audio & Software Matching Improvements
- **Resumable download retries:** Display Audio ZIP downloads now automatically retry up to 3 times with HTTP `Range` resume on transient network failures.
- **Unified SW Version matching:** `GET /api/models/match` now matches both Navigation and Display Audio models (exact match, substring, or 3-segment version prefix).
- **Expanded head unit generation detection:** Added recognition for `ccIC`, `ccIC27`, `Pleos Connect`, `Premium Gen6`, `Premium Gen5`, `Gen5`, `Harman DIS2`, `Premium Gen1`, `Gen3`, and additional `Gen5W` / `Gen1 / Gen2` platform codes.
- **Localized legacy notice detection:** Expanded Display Audio notice title matching to recognize Russian, Korean, Japanese, Turkish, and Portuguese titles alongside English.

### VIN Lookup & UI Enhancements
- **VIN region guard:** Validated VIN lookup against supported official regions (`US`, `CA`, `EU`, `KR`, `AU`) with a clear error message for unsupported regions.
- **Cleaner VIN error messages:** Normalized Korean-language `4413` "not found" responses for non-KR regions into a clear English message and stripped HTML formatting artifacts.
- **Find in List action:** VIN search results without a direct Display Audio download link now provide a **Find in List** button that switches to Navigation mode and filters the model table automatically.
- **Documentation & UI hints:** Clarified USB formatting instructions (`exFAT` with `.ver` for Navigation vs. `FAT32` without `.ver` for Display Audio) and updated `README.md` endpoint documentation.

### Tests & Maintenance
- Added unit and API tests covering new regions, regional notice language codes, extended generation inference, Display Audio SW version matching, resumable retry downloads, localized notices, VIN error handling, and regional Display Audio resource filtering.
- Bumped application version to `1.1.0`.

> **Full Changelog**: https://github.com/aaratushnyak/NavigationUpdater/compare/v1.0.8...v1.1.0
