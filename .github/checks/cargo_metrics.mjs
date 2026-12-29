// Private build observations only. Parse Cargo's summary cells, never run the report's scripts.
// Cargo 1.99.1: src/compiler/timings/report.rs (5f94df47). Machine samples are not process RSS.
import { availableParallelism, cpus, freemem, totalmem } from 'node:os'
import { existsSync, lstatSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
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

export function reports(dir) {
  const result = []
  if (!lstatSync(dir).isDirectory()) return result
  for (const name of readdirSync(dir).sort()) {
    if (!/^cargo-timing-[\w.-]+\.html$/.test(name)) continue
    const file = join(dir, name)
    const stat = lstatSync(file)
    if (!stat.isFile() || stat.size > 32 * 1024 * 1024) continue
    const row = parse(readFileSync(file, 'utf8'))
    if (row) result.push(row)
    if (result.length === 8) break
  }
  return result
}

function ticks() {
  const list = cpus()
  return { total: list.reduce((n, c) => n + Object.values(c.times).reduce((a,b) => a+b, 0), 0),
    idle: list.reduce((n, c) => n + c.times.idle, 0) }
}

async function observe(dir, dest) {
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
  writeFileSync(dest, JSON.stringify(data), { flag: 'wx', mode: 0o600 })
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) await observe(...process.argv.slice(2))
