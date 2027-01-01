// Private build observations only. Parse Cargo's summary cells and JSON, never run the report's scripts.
// Cargo 1.99.1: src/compiler/timings/report.rs (5f94df47). Machine samples are not process RSS.
import { availableParallelism, cpus, freemem, totalmem } from 'node:os'
import { existsSync, lstatSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { execFile } from 'node:child_process'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { setTimeout as delay } from 'node:timers/promises'

export function parse(html) {
  const count = html.match(/<td>Max concurrency:<\/td>\s*<td>(\d+) \(jobs=(\d+) ncpu=([^<]*)\)<\/td>/)
  const fresh = html.match(/<td>Fresh units:<\/td>\s*<td>(\d+)<\/td>/)
  const dirty = html.match(/<td>Dirty units:<\/td>\s*<td>(\d+)<\/td>/)
  const time = html.match(/<td>Total time:<\/td>\s*<td>(\d+(?:\.\d+)?)s/)
  if (!time || !count || /class="error-text"/.test(html)) return null
  return { seconds: Number(time[1]), jobs: Number(count[2]), maxConcurrency: Number(count[1]),
    fresh: fresh ? Number(fresh[1]) : null, dirty: dirty ? Number(dirty[1]) : null }
}

// Cargo 0.101.0 (3acc79c0c), compiler/timings/report.rs and ops/cargo_report/{timings,util}.rs.
// Units are centisecond-rounded wall intervals, not CPU, linker or LTO measurements.
function span(intervals) {
  let end = 0, ticks = 0
  for (const [a, b] of intervals.sort((x, y) => x[0] - y[0])) {
    ticks += Math.max(0, b - Math.max(a, end))
    end = Math.max(b, end)
  }
  return ticks
}

function units(html, seconds) {
  const marker = /^const UNIT_DATA = /gm
  const start = marker.exec(html)
  if (!start || marker.test(html)) return null
  const offset = start.index + start[0].length
  const end = html.indexOf('];', offset)
  if (end < 0) return null
  let rows
  try { rows = JSON.parse(html.slice(offset, end + 1)) } catch { return null }
  if (!Array.isArray(rows)) return null
  const bins = new Map(), rest = []
  for (const row of rows) {
    const { target, start, duration } = row ?? {}
    if (typeof target !== 'string' || !Number.isFinite(start) || !Number.isFinite(duration) ||
        start < 0 || duration < 0 || start + duration > seconds + 0.1) return null
    const a = Math.round(start * 100), b = a + Math.round(duration * 100)
    if (/^ [^\s"]+ "bin"$/.test(target)) {
      if (bins.has(target) || bins.size === 2) return null
      bins.set(target, [a, b])
    } else rest.push([a, b])
  }
  if (!bins.size) return null
  const terminal = [...bins.values()]
  const other = span(rest), only = span([...rest, ...terminal]) - other
  return { bins, other: other / 100, overlap: (span(terminal) - only) / 100, binOnly: only / 100 }
}

export function reports(dir) {
  const result = [], details = []
  if (!lstatSync(dir).isDirectory()) return result
  for (const name of readdirSync(dir).sort()) {
    if (!/^cargo-timing-[\w.-]+\.html$/.test(name)) continue
    const file = join(dir, name)
    const stat = lstatSync(file)
    if (!stat.isFile() || stat.size > 32 * 1024 * 1024) continue
    const html = readFileSync(file, 'utf8'), row = parse(html)
    if (row) {
      result.push(row)
      details.push(units(html, row.seconds))
    }
    if (result.length === 8) break
  }
  // A split build can put each bin in a different report. Use the same anonymous
  // lexical slots across this batch only. Never serialize a target or a graph.
  const names = [...new Set(details.flatMap(d => d ? [...d.bins.keys()] : []))].sort()
  return result.map((row, i) => {
    const d = details[i]
    if (!d || names.length > 2) return { ...row, unitSeconds: null }
    const duration = name => {
      const pair = d.bins.get(name)
      return pair ? (pair[1] - pair[0]) / 100 : null
    }
    return { ...row, unitSeconds: { bin1: duration(names[0]), bin2: duration(names[1]),
      other: d.other, overlap: d.overlap, binOnly: d.binOnly } }
  })
}

function ticks() {
  const list = cpus()
  return { total: list.reduce((n, c) => n + Object.values(c.times).reduce((a,b) => a+b, 0), 0),
    idle: list.reduce((n, c) => n + c.times.idle, 0) }
}

function linkObserver(python, dir) {
  const script = fileURLToPath(new URL('./worker_links.py', import.meta.url))
  let child
  const result = new Promise(resolve => {
    child = execFile(python, ['-IB', script, join(dir, 'done')], { maxBuffer: 256, windowsHide: true }, (err, stdout) => {
      if (!err) {
        try {
          const { count, wallMs, longestMs } = JSON.parse(stdout)
          if ([count, wallMs, longestMs].every(n => Number.isSafeInteger(n) && n > 0) && longestMs <= wallMs && wallMs <= 21600000)
            return resolve({ count, wallMs, longestMs })
        } catch {}
      }
      resolve(null)
    })
  }).catch(() => null)
  return async () => {
    const timer = setTimeout(() => child?.kill(), 1000)
    try { return await result } finally { clearTimeout(timer) }
  }
}

async function observe(dir, dest, python) {
  const links = python ? linkObserver(python, dir) : null
  const begin = ticks(), started = performance.now()
  let low = freemem(), samples = 1
  while (!existsSync(join(dir, 'done'))) {
    if (performance.now() - started > 360 * 60 * 1000) return
    await delay(500)
    low = Math.min(low, freemem())
    samples++
  }
  const end = ticks(), total = end.total - begin.total, idle = end.idle - begin.idle
  const data = { cpus: availableParallelism(), totalBytes: totalmem(), minFreeBytes: low, samples,
    busyPercent: total > 0 && idle >= 0 && idle <= total ? Math.round(100 * (1 - idle / total)) : null,
    peakRssBytes: null, reports: reports(dir) }
  // The sealed receiver accepts at most 1 KiB. Prefer keeping all of the old summaries.
  if (Buffer.byteLength(JSON.stringify(data)) > 1024) {
    for (const row of data.reports) delete row.unitSeconds
    while (data.reports.length && Buffer.byteLength(JSON.stringify(data)) > 1024) data.reports.pop()
  }
  const linker = links && await links()
  if (linker && Buffer.byteLength(JSON.stringify({ ...data, observedLinkers: linker })) <= 1024)
    data.observedLinkers = linker
  writeFileSync(dest, JSON.stringify(data), { flag: 'wx', mode: 0o600 })
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) await observe(...process.argv.slice(2))
