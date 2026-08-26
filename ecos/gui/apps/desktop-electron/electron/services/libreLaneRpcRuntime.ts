import { existsSync } from 'node:fs'
import { dirname, isAbsolute, join, resolve } from 'node:path'
import type { EccRuntimeEvent } from '@ecos-studio/shared'
import type { EccRpcSidecarLaunch } from './eccRpc/sidecarProcess'
import {
  createLegacyRuntimeEventNormalizer,
  legacyRuntimeEventFromNotification,
} from './legacyRuntimeEvent'

export interface LibreLaneRpcLaunchResolverOptions {
  env?: NodeJS.ProcessEnv
  runtimeRootSearchRoots?: string[]
}

/** Map a LibreLane sidecar `runtime.event` notification to the shared renderer event. */
export function libreLaneRuntimeEventFromNotification(
  notificationMethod: string,
  params: unknown,
): EccRuntimeEvent | null {
  return legacyRuntimeEventFromNotification(notificationMethod, params)
}

const normalizeLibreLaneEvent = createLegacyRuntimeEventNormalizer('librelane-legacy')

/**
 * Convert the LibreLane legacy progress stream to the protocol the backend
 * renderer consumes. Same boundary role as the ecc-fe normalizer.
 */
export function normalizeLibreLaneRuntimeEvent(event: EccRuntimeEvent): EccRuntimeEvent {
  return normalizeLibreLaneEvent(event)
}

const RUNTIME_PACKAGE = 'ecos_librelane_runtime'

function isRuntimeRoot(candidate: string): boolean {
  return existsSync(join(candidate, RUNTIME_PACKAGE, '__main__.py'))
}

/**
 * Locate the `ecos/librelane-runtime` package root (the directory that CONTAINS
 * the `ecos_librelane_runtime` package). Honors ECOS_LIBRELANE_RUNTIME_ROOT, then
 * probes the given search roots and a few of their parents (dev checkout layout).
 */
export function resolveLibreLaneRuntimeRoot(
  options: { env?: NodeJS.ProcessEnv; searchRoots?: string[] } = {},
): string | null {
  const env = options.env ?? process.env
  const explicit = env.ECOS_LIBRELANE_RUNTIME_ROOT?.trim()
  if (explicit) {
    const abs = isAbsolute(explicit) ? explicit : resolve(explicit)
    if (isRuntimeRoot(abs)) return abs
  }
  const roots = options.searchRoots ?? [process.cwd()]
  for (const base of roots) {
    if (!base) continue
    const candidates = [
      base,
      join(base, 'ecos', 'librelane-runtime'),
      join(base, 'librelane-runtime'),
    ]
    let cursor = resolve(base)
    for (let depth = 0; depth < 6; depth += 1) {
      candidates.push(join(cursor, 'ecos', 'librelane-runtime'))
      const parent = dirname(cursor)
      if (parent === cursor) break
      cursor = parent
    }
    for (const candidate of candidates) {
      if (isRuntimeRoot(candidate)) return candidate
    }
  }
  return null
}

function isPythonCommand(command: string): boolean {
  const basename =
    command
      .split(/[\\/]/)
      .pop()
      ?.toLowerCase()
      .replace(/\.exe$/, '') ?? ''
  return basename === 'python' || /^python\d+(\.\d+)?$/.test(basename)
}

function resolvePythonInterpreter(env: NodeJS.ProcessEnv): string {
  const configured = env.ECOS_LIBRELANE_PYTHON?.trim()
  if (configured && (existsSync(configured) || !isAbsolute(configured))) return configured
  return process.platform === 'win32' ? 'python' : 'python3'
}

// ECOS injects its bundled EDA tools via these env vars; scrub them so LibreLane's
// own tools (from the nix devshell / venv behind ECOS_LIBRELANE_PYTHON) are used
// instead of the shipped ecc toolchain. Packaging refines this list later (R3).
const SCRUBBED_TOOL_ENV = [
  'ECOS_YOSYS',
  'ECOS_OPENROAD',
  'ECOS_MAGIC',
  'ECOS_KLAYOUT',
  'ECOS_NETGEN',
  'ECOS_OPENROAD_EXE',
  'YOSYS_CMD',
  'OPENROAD_EXE',
]

function libreLaneEnvironment(
  env: NodeJS.ProcessEnv,
  runtimeRoot: string | null,
  usePythonPath: boolean,
): NodeJS.ProcessEnv {
  const result: NodeJS.ProcessEnv = { ...env }
  for (const key of SCRUBBED_TOOL_ENV) delete result[key]
  if (runtimeRoot && usePythonPath) {
    const separator = process.platform === 'win32' ? ';' : ':'
    const current = env.PYTHONPATH ?? ''
    result.PYTHONPATH = current ? `${runtimeRoot}${separator}${current}` : runtimeRoot
  }
  return result
}

/**
 * Launch resolver for the LibreLane sidecar: run the runtime package as a module
 * (`<python> -m ecos_librelane_runtime rpc serve --stdio`) with a PYTHONPATH that
 * makes it importable, and a scrubbed tool env.
 */
export function createLibreLaneRpcLaunchResolver(
  options: LibreLaneRpcLaunchResolverOptions = {},
): (env: NodeJS.ProcessEnv) => EccRpcSidecarLaunch {
  const runtimeRoot = resolveLibreLaneRuntimeRoot({
    env: options.env,
    searchRoots: options.runtimeRootSearchRoots,
  })

  return (env) => {
    const command = resolvePythonInterpreter(env)
    const usePythonPath = isPythonCommand(command)
    const args = ['-m', RUNTIME_PACKAGE, 'rpc', 'serve', '--stdio']
    return {
      args,
      command,
      env: libreLaneEnvironment(env, runtimeRoot, usePythonPath),
    }
  }
}
