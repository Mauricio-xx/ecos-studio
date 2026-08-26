import type { EccRuntimeEvent } from '@ecos-studio/shared'

/**
 * Shared normalizers for legacy-flow runtimes (ecc-fe, LibreLane). Both drive the
 * simple `flow.run`/`flow.run_step` API and emit the same `runtime.event` legacy
 * envelope; only the eventId namespace differs. Keeping one implementation means a
 * new legacy backend is a launch resolver + a prefix, not a copy of this logic.
 */

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function firstMessage(value: unknown): string | undefined {
  if (typeof value === 'string' && value.trim()) return value
  if (!Array.isArray(value)) return undefined
  const message = value.find((item) => typeof item === 'string' && item.trim())
  return typeof message === 'string' ? message : undefined
}

function stringValue(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() ? value : undefined
}

/** cmd -> legacy flow method. Identical for every legacy-flow backend. */
export function legacyCommandMethod(command: unknown): string | null {
  if (command === 'rtl2gds') return 'flow.run'
  if (command === 'run_step') return 'flow.run_step'
  return null
}

export function legacyRuntimeEventFromNotification(
  notificationMethod: string,
  params: unknown,
  commandMethod: (command: unknown) => string | null = legacyCommandMethod,
): EccRuntimeEvent | null {
  if (notificationMethod !== 'runtime.event') return null
  const payload = asRecord(params)
  if (!payload || payload.type !== 'event') return null

  const data = asRecord(payload.data) ?? {}
  const method = commandMethod(payload.cmd)
  const phase = typeof payload.phase === 'string' ? payload.phase : ''
  if (!method || !phase) return null

  const normalizedData =
    phase === 'subflow.stage'
      ? {
          ...data,
          runtimeProtocolType: 'subflow.stage',
          subflowPeakMemory: data.peak_memory_mb,
          subflowRuntime: data.runtime,
          subflowStep: data.subflow_step,
        }
      : data

  return {
    data: normalizedData,
    message: firstMessage(payload.message),
    method,
    phase,
    step: typeof normalizedData.step === 'string' ? normalizedData.step : undefined,
    type: 'operation.progress',
    workspaceDirectory:
      typeof normalizedData.directory === 'string' ? normalizedData.directory : undefined,
  }
}

function protocolTypeForLegacyProgress(
  event: Extract<EccRuntimeEvent, { type: 'operation.progress' }>,
): 'step.started' | 'step.completed' | 'subflow.stage' | null {
  if (event.phase === 'started') return 'step.started'
  if (event.phase === 'subflow.stage') return 'subflow.stage'
  if (event.phase === 'completed' || event.phase === 'failed') return 'step.completed'

  const state = stringValue(event.data?.state)?.toLowerCase()
  return state &&
    [
      'success',
      'succeeded',
      'complete',
      'completed',
      'failed',
      'failure',
      'error',
      'invalid',
      'incomplete',
    ].includes(state)
    ? 'step.completed'
    : null
}

/**
 * Convert a legacy progress stream to the protocol the backend renderer consumes.
 * Placed at the runtime boundary so no renderer feature needs to know which
 * sidecar produced the event. Each backend gets its own eventId prefix + sequence.
 */
export function createLegacyRuntimeEventNormalizer(
  eventIdPrefix: string,
): (event: EccRuntimeEvent) => EccRuntimeEvent {
  let sequence = 0
  return (event) => {
    if (event.type !== 'operation.progress') return event

    const protocolType = protocolTypeForLegacyProgress(event)
    const operationId = event.operationId
    const workspaceHandle = event.workspaceHandle
    if (!protocolType || !operationId || !workspaceHandle) return event

    const data = event.data ?? {}
    const step = stringValue(data.step) ?? stringValue(event.step)
    const rawState = stringValue(data.state)
    const state =
      rawState ??
      (protocolType === 'step.started'
        ? 'Ongoing'
        : event.phase === 'failed'
          ? 'Incomplete'
          : undefined)
    const subflowStep = stringValue(data.subflowStep) ?? stringValue(data.subflow_step)
    const subflowRuntime = stringValue(data.subflowRuntime) ?? stringValue(data.runtime)
    const subflowPeakMemory =
      typeof data.subflowPeakMemory === 'number'
        ? data.subflowPeakMemory
        : typeof data.peak_memory_mb === 'number'
          ? data.peak_memory_mb
          : undefined
    const nextSequence = ++sequence
    const payload: Record<string, unknown> = {
      ...data,
      ...(step ? { step } : {}),
      ...(state ? { state } : {}),
      ...(subflowStep ? { subflowStep } : {}),
      ...(subflowRuntime ? { subflowRuntime } : {}),
      ...(subflowPeakMemory !== undefined ? { subflowPeakMemory } : {}),
    }

    return {
      event: {
        eventId: `${eventIdPrefix}-${operationId}-${nextSequence}`,
        kind: event.method === 'flow.run' ? 'flow' : 'step',
        operationId,
        origin: 'gui',
        payload,
        sequence: nextSequence,
        timestamp: Date.now(),
        type: protocolType,
        workspaceId: workspaceHandle,
      },
      type: 'runtime.protocol',
      ...(event.workspaceDirectory
        ? { workspaceDirectory: event.workspaceDirectory }
        : {}),
      workspaceHandle,
    }
  }
}
