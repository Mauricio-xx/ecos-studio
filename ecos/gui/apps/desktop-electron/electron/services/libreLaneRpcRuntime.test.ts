import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'

import {
  createLibreLaneRpcLaunchResolver,
  libreLaneRuntimeEventFromNotification,
  normalizeLibreLaneRuntimeEvent,
  resolveLibreLaneRuntimeRoot,
} from './libreLaneRpcRuntime'

const roots: string[] = []

function createRuntimeRoot(): string {
  const root = mkdtempSync(join(tmpdir(), 'librelane-runtime-'))
  roots.push(root)
  mkdirSync(join(root, 'ecos_librelane_runtime'))
  writeFileSync(join(root, 'ecos_librelane_runtime', '__main__.py'), '# entrypoint\n')
  return root
}

describe('createLibreLaneRpcLaunchResolver', () => {
  afterEach(() => {
    for (const root of roots.splice(0)) rmSync(root, { force: true, recursive: true })
  })

  it('runs the runtime package as a module with a scrubbed tool env', () => {
    const root = createRuntimeRoot()
    const resolveLaunch = createLibreLaneRpcLaunchResolver({
      env: { ECOS_LIBRELANE_RUNTIME_ROOT: root },
    })

    const launch = resolveLaunch({
      ECOS_LIBRELANE_PYTHON: 'python3',
      ECOS_OPENROAD: '/shipped/openroad',
      PYTHONPATH: '/existing',
    })

    expect(launch.command).toBe('python3')
    expect(launch.args).toEqual([
      '-m',
      'ecos_librelane_runtime',
      'rpc',
      'serve',
      '--stdio',
    ])
    expect(launch.env?.PYTHONPATH).toContain(root)
    expect(launch.env?.PYTHONPATH).toContain('/existing')
    // Shipped ecc tools must not shadow LibreLane's own toolchain.
    expect(launch.env?.ECOS_OPENROAD).toBeUndefined()
  })

  it('falls back to python3 when no interpreter is configured', () => {
    const resolveLaunch = createLibreLaneRpcLaunchResolver()
    const launch = resolveLaunch({})
    expect(launch.command).toBe('python3')
    expect(launch.args[0]).toBe('-m')
  })

  it('resolves the runtime root from ECOS_LIBRELANE_RUNTIME_ROOT', () => {
    const root = createRuntimeRoot()
    expect(
      resolveLibreLaneRuntimeRoot({ env: { ECOS_LIBRELANE_RUNTIME_ROOT: root } }),
    ).toBe(root)
  })
})

describe('libreLaneRuntimeEventFromNotification', () => {
  it('maps a full-flow completed step to the shared renderer event', () => {
    expect(
      libreLaneRuntimeEventFromNotification('runtime.event', {
        cmd: 'rtl2gds',
        data: {
          directory: '/work/ll',
          state: 'Success',
          step: 'Synth',
          workspaceId: 'ws-ll-1',
        },
        message: ['Synth completed'],
        phase: 'completed',
        type: 'event',
      }),
    ).toMatchObject({
      method: 'flow.run',
      phase: 'completed',
      step: 'Synth',
      type: 'operation.progress',
      workspaceDirectory: '/work/ll',
    })
  })

  it('normalizes a run_step subflow stage', () => {
    const event = libreLaneRuntimeEventFromNotification('runtime.event', {
      cmd: 'run_step',
      data: {
        directory: '/work/ll',
        peak_memory_mb: 812,
        runtime: '00:00:42',
        step: 'Synth',
        subflow_step: 'Yosys.Synthesis',
      },
      phase: 'subflow.stage',
      type: 'event',
    })
    expect(event).toMatchObject({
      data: {
        subflowPeakMemory: 812,
        subflowRuntime: '00:00:42',
        subflowStep: 'Yosys.Synthesis',
      },
      method: 'flow.run_step',
      phase: 'subflow.stage',
      step: 'Synth',
    })
  })

  it('ignores unrelated notifications', () => {
    expect(libreLaneRuntimeEventFromNotification('rpc.log', {})).toBeNull()
  })
})

describe('normalizeLibreLaneRuntimeEvent', () => {
  it('converts step boundaries into the standard protocol shape with a librelane eventId', () => {
    const normalized = normalizeLibreLaneRuntimeEvent({
      data: { directory: '/work/ll', state: 'Success', step: 'Synth' },
      method: 'flow.run',
      operationId: 'll-op-1',
      phase: 'completed',
      step: 'Synth',
      type: 'operation.progress',
      workspaceDirectory: '/work/ll',
      workspaceHandle: 'ws-ll-1',
    })

    expect(normalized.type).toBe('runtime.protocol')
    if (normalized.type !== 'runtime.protocol') return
    expect(normalized.event).toMatchObject({
      kind: 'flow',
      operationId: 'll-op-1',
      type: 'step.completed',
      workspaceId: 'ws-ll-1',
    })
    expect(String(normalized.event.eventId)).toContain('librelane-legacy')
  })
})
