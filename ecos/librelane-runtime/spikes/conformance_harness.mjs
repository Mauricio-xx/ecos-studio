// R4 conformance harness (self-contained, no repo deps). Replicates the exact
// framing + client behavior of ecos/gui/.../eccRpc/{transport,jsonRpcClient}.ts
// and drives the GUI call sequence against the clean-room Python stub sidecar.
// Proves a from-scratch LibreLane sidecar satisfies the ECOS wire contract.
import { spawn } from 'node:child_process'

const STUB = process.argv[2]

function encodeFrame(obj) {
  const body = Buffer.from(JSON.stringify(obj), 'utf8')
  return Buffer.concat([Buffer.from(`Content-Length: ${body.byteLength}\r\n\r\n`, 'ascii'), body])
}

class Decoder {
  constructor() { this.buf = Buffer.alloc(0) }
  feed(chunk) {
    this.buf = Buffer.concat([this.buf, chunk])
    const out = []
    while (this.buf.byteLength > 0) {
      const sep = this.buf.indexOf(Buffer.from('\r\n\r\n', 'ascii'))
      if (sep === -1) break
      const header = this.buf.subarray(0, sep).toString('ascii')
      const m = /^content-length:\s*(\d+)$/im.exec(header)
      if (!m) throw new Error('missing content-length')
      const start = sep + 4, end = start + Number(m[1])
      if (this.buf.byteLength < end) break
      out.push(this.buf.subarray(start, end).toString('utf8'))
      this.buf = this.buf.subarray(end)
    }
    return out
  }
}

const child = spawn('python3', [STUB], { stdio: ['pipe', 'pipe', 'pipe'] })
child.stderr.on('data', (d) => process.stderr.write(d))

const decoder = new Decoder()
const pending = new Map()
const notifications = []
let nextId = 1

child.stdout.on('data', (chunk) => {
  for (const msg of decoder.feed(chunk)) {
    const p = JSON.parse(msg)
    if (p.id === undefined || p.id === null) { notifications.push(p); continue }
    const r = pending.get(p.id)
    if (!r) continue
    pending.delete(p.id)
    if (p.error) r.reject(new Error(`${p.error.code}: ${p.error.message}`))
    else r.resolve(p.result)
  }
})

function call(method, params) {
  const id = nextId++
  const req = { id, jsonrpc: '2.0', method }
  if (params !== undefined) req.params = params
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject })
    child.stdin.write(encodeFrame(req))
    setTimeout(() => { if (pending.delete(id)) reject(new Error(`timeout ${method}`)) }, 5000)
  })
}

const checks = []
const assert = (name, cond, detail = '') => { checks.push({ name, ok: !!cond, detail }); }

async function main() {
  const hello = await call('rpc.hello', { version: 1 })
  assert('rpc.hello returns version 1', hello?.version === 1, JSON.stringify(hello))

  const created = await call('workspace.create', { directory: '/tmp/ws_ll', pdk: 'ihp-sg13g2', pdkRoot: '/x', parameters: {} })
  assert('workspace.create returns directory+workspaceId', created?.directory === '/tmp/ws_ll' && !!created?.workspaceId, JSON.stringify(created))

  const closed = await call('workspace.close', { workspaceId: created.workspaceId })
  assert('workspace.close ok', closed?.ok === true, JSON.stringify(closed))

  const opened = await call('workspace.open', { directory: '/tmp/ws_ll' })
  assert('workspace.open re-binds (lazy open)', opened?.workspaceId === 'ws-1', JSON.stringify(opened))

  const home = await call('workspace.home', { workspaceId: opened.workspaceId, directory: '/tmp/ws_ll' })
  assert('workspace.home returns path', typeof home?.path === 'string' && home.path.endsWith('home.json'), JSON.stringify(home))

  const before = notifications.length
  const step = await call('flow.run_step', { workspaceId: opened.workspaceId, step: 'Synth', rerun: false })
  assert('flow.run_step returns {state,step}', step?.state === 'Success' && step?.step === 'Synth', JSON.stringify(step))
  const evs = notifications.slice(before).filter((n) => n.method === 'runtime.event')
  assert('flow.run_step streamed runtime.event notifications', evs.length >= 2, `got ${evs.length}`)
  assert('events carry legacy envelope (cmd/phase/data.step)',
    evs[0]?.params?.cmd === 'run_step' && evs[0]?.params?.phase === 'started' && evs[0]?.params?.data?.step === 'Synth',
    JSON.stringify(evs[0]?.params))

  await call('rpc.shutdown')
}

main().then(() => {
  const fail = checks.filter((c) => !c.ok)
  for (const c of checks) console.log(`${c.ok ? 'PASS' : 'FAIL'}  ${c.name}${c.ok ? '' : '  <- ' + c.detail}`)
  console.log(`\n${checks.length - fail.length}/${checks.length} checks passed`)
  try { child.kill() } catch {}
  process.exit(fail.length ? 1 : 0)
}).catch((e) => { console.error('HARNESS ERROR:', e); try { child.kill() } catch {}; process.exit(2) })
