import type { DesignTool } from './workspace.ts'

/**
 * Capability profile of a design runtime. Replaces spreading binary
 * `=== 'frontend'` / `=== 'backend'` checks across the renderer and main process:
 * features branch on a capability, not on a tool name. Adding a runtime becomes a
 * single entry in {@link DESIGN_RUNTIME_PROFILES} instead of edits in every switch.
 */
export interface DesignRuntimeProfile {
  /** Which flow-execution IPC surface the runtime speaks. */
  flowApi: 'legacy' | 'operations'
  /** Which workspace UI surface to mount for this runtime. */
  surface: 'pnr' | 'frontend'
  /** Whether the runtime supports interactive layout editing. */
  supportsLayoutEdit: boolean
  /** Whether the runtime produces ECC-shaped signoff artifacts. */
  supportsSignoff: boolean
}

const DESIGN_RUNTIME_PROFILES: Record<DesignTool, DesignRuntimeProfile> = {
  // ECC: the native RTL-to-GDS engine, rich operation protocol, full surface.
  backend: {
    flowApi: 'operations',
    surface: 'pnr',
    supportsLayoutEdit: true,
    supportsSignoff: true,
  },
  // ECC-FE: frontend compiler, legacy flow API, its own surface.
  frontend: {
    flowApi: 'legacy',
    surface: 'frontend',
    supportsLayoutEdit: false,
    supportsSignoff: false,
  },
  // LibreLane: IHP flow backend. Legacy transport like frontend, PnR surface like
  // backend, but no ECC layout-edit or signoff artifacts (yet).
  librelane: {
    flowApi: 'legacy',
    surface: 'pnr',
    supportsLayoutEdit: false,
    supportsSignoff: false,
  },
}

/** Default runtime when a workspace has no explicit design tool recorded. */
export const DEFAULT_DESIGN_TOOL: DesignTool = 'backend'

export function profileFor(tool: DesignTool | undefined | null): DesignRuntimeProfile {
  return (
    DESIGN_RUNTIME_PROFILES[tool ?? DEFAULT_DESIGN_TOOL] ??
    DESIGN_RUNTIME_PROFILES.backend
  )
}
