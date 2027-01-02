// Copies the web build (dist/) into central's web folder, so central serves it (docs/WEB_APP_SERVING_PLAN.md).
// Usage: npm run build:cm   (or: node scripts/copy-to-cm.mjs [target folder])
import fs from 'node:fs'
import path from 'node:path'

const here = path.resolve(import.meta.dirname, '..')
const source = path.join(here, 'dist')
const target = path.resolve(process.argv[2] ?? path.join(here, '../central_manager/web'))

if (!fs.existsSync(path.join(source, 'index.html'))) {
  console.error(`No build in ${source}: run "npm run build" first`)
  process.exit(1)
}
// Only ever empty a folder that holds a web build (or nothing): never a wrong path given by mistake
if (fs.existsSync(target)) {
  const entries = fs.readdirSync(target)
  if (entries.length && !entries.includes('index.html')) {
    console.error(`${target} is not empty and holds no index.html: not touching it`)
    process.exit(1)
  }
  fs.rmSync(target, { recursive: true, force: true })
}
fs.cpSync(source, target, { recursive: true })
const count = fs.readdirSync(target, { recursive: true }).length
console.log(`Web app copied to ${target} (${count} entries). Central serves it at http://<central>:8000/ (no restart).`)
