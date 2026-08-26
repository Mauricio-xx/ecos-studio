# ecos-librelane-runtime (de-risk stage)

LibreLane flow backend for ECOS Studio (IHP PDKs). Planned as a third
`DesignTool = 'librelane'`, sibling of the `frontend` runtime, on the renderer legacy
flow path. Full plan: `~/.claude/plans/quiero-ver-la-posibilidad-memoized-breeze.md`;
running notes: repo-root `SESSION_LOG.md` (gitignored).

Status: standalone de-risk + pre-GUI probes. No ECOS wiring yet.

Contents:
- `GUI-ARTIFACT-CONTRACT.md` — R1: exactly what the renderer reads from disk, and the
  minimal file set `workspace.create` must write. The design reference for the sidecar's
  on-disk mirror.
- `testdata/fake-workspace/home/*.json` — R1 fixtures: a librelane-shaped workspace using
  the 13 canonical ECC step names. Openable in the GUI to eyeball which panels render
  (full live open also needs the sidecar; see the contract's recognition caveat).
- `spikes/librelane_driver.py` — Stage 0b: builds the flow like the CLI, runs step slices
  via `flow.start(tag, frm, to)`, emits JSONL step events by diffing the run dir. Graduates
  to the sidecar core. Needs a python with `librelane` importable (nix devshell / venv).
- `spikes/stub_sidecar.py` + `spikes/conformance_harness.mjs` — R4: clean-room Python
  sidecar speaking the ECC wire protocol + a self-contained Node harness that replicates
  `eccRpc/{transport,jsonRpcClient}.ts` framing and drives the GUI call sequence (8/8 PASS).
  Graduates to the Stage 2a conformance test.
