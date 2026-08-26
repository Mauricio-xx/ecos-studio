# GUI-visible artifact contract (R1 de-risk)

What the ECOS renderer reads from a workspace directory on disk, so the LibreLane
sidecar's `workspace.create` can write a directory the existing GUI renders WITHOUT
renderer changes. Evidence paths are under `ecos/gui/`.

## Recognition (hard gate)
`projectScopeService.ts:12,172-197`: a directory is an openable ECOS workspace iff it has a
`home/` subdir containing files `home/flow.json` AND `home/parameters.json`. No content
validation at this stage. Nothing else is required for recognition.

Caveat: `useWorkspace.openProject` (`useWorkspace.ts:796-938`) also calls the sidecar
`load_workspace` RPC and requires `response === 'success'`; otherwise "Failed to Open Project"
even though disk recognition passed. So a full live open depends on the LibreLane sidecar
(Stage 2). Idle snapshot/dashboards read from disk when the sidecar is not active.

## flow.json step schema (mandatory fields)
`workspaceSnapshotLoader.ts:38-55`, `workspaceResourceService.ts:967-979`, `useFlowStages.ts:71-87`:
each `steps[]` entry MUST have `name` (string) and `tool` (string) or it is dropped from the
idle snapshot. Other fields: `state` (Success|Incomplete|Invalid|Ongoing|Unstart, default
Unstart), `runtime` (string), `'peak memory (mb)'` (number), `info` (object).

## Minimal file set to write (recognition + sidebar + step grid/timeline + Home tiles)
1. `home/flow.json` — `{steps:[{name,tool,state,runtime,'peak memory (mb)',info}, ...]}`, names
   = the 13 canonical ECC steps (Synth,Floor,Fanout,Place,CTS,Legal,Route,DRC,LVS,Filler,RCX,STA,Harden).
2. `home/parameters.json` — `Design`, `Top module`, `PDK` (drive index/tech/step-dir naming + summary),
   plus `Clock`, `Frequency max [MHz]`, `Core.Utilitization` (summary tiles).
3. `home/home.json` — `flow` (abs path to home/flow.json) for the Home flow-log panel; `layout`,
   `metrics`, `checklist` optional. Can be `{}` and Home still loads with empty widgets.
4. `home/pdk.json` — only for project QoR baseline / branch-to-new-workspace; minimal stub is safe.

Reusing the 13 canonical names → `STEP_METADATA` gives correct labels/icons/sidebar/routes with
ZERO renderer change. Non-canonical names still render but with a generic icon and no route.
Fixtures live in `testdata/fake-workspace/`.

## Panels that stay blank/error for a LibreLane workspace (R1 risk checklist)
1. Chip Viewer (HIGHEST) — needs ECC layout set `${design}_${step}.def.gz` + `_db` (ECC IDB) +
   `.gds` + `.png` + schema-v1 `output/geometry/geometry.manifest` (newer than sources) + native
   `ecc`/`chip-viewer-native` binaries (`chipViewerService.ts:721-732,1467-1565`). LibreLane emits
   DEF/GDS but not the ECC `_db` IDB nor the manifest → viewer throws. Decision (Stage 4): write an
   ECC-format converter, teach the viewer to open a plain GDS/DEF, or open LibreLane GDS in external
   KLayout. Gate the affordance on `profile.supportsLayoutEdit`/a viewer capability.
2. All QoR surfaces — require `analysis/qor_metrics.json` with `schema_version === 3`
   (`projectQorTrend.ts:1057-1059`). LibreLane metrics.json differs → empty/`unavailable`. Later:
   translate LibreLane State metrics into schema-v3.
3. Signoff readiness/groups — derived from schema-v3 QoR + `sta.step.json` `signoff_metrics.corners`
   → `unavailable` without them.
4. Deep step dashboards + flow insights — need ECC feature files (`<step>.db.json/.step.json/.map.json`,
   `qor_summary.json`, `timing_paths.json`, `*_statis.csv`). Absent → blank cards, no crash.
5. Step config editors — resolve only for tool `ecc`/`dreamplace`/frontend vs `config/*_ecc.json`
   (`stepConfigResourceMap.ts:14-70`). Use `tool:"ecc"` + write `config/<step>_ecc.json` to expose.
6. Tech panel — needs `${design}_view/manifest.json`. Home thumbnails need PNGs. Project dashboards
   need parent `project.json` + schema-v3 QoR.

## Works with just the 4 files + 13 ECC names (no R1 blockers)
Recognition/open, sidebar flow stages, step grid + timeline (labels/icons/state), Home summary tiles
(status, step counts, current step, total runtime, PDK, top module, frequency, core util), Home
flow-log panel headers.
