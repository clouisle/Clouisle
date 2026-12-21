import { copyFile, mkdir, rm } from 'node:fs/promises'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontendDir = resolve(fileURLToPath(new URL('..', import.meta.url)))
const sourceDir = resolve(frontendDir, 'node_modules/@embedpdf/viewer/dist')
const targetDir = resolve(frontendDir, 'public/embedpdf')
const legacyTargetDir = resolve(frontendDir, 'public/pdfium')
const assets = ['embedpdf.wasm', 'embedpdf-worker.js', 'encoder-worker.js']

await rm(legacyTargetDir, { recursive: true, force: true })
await mkdir(targetDir, { recursive: true })

for (const asset of assets) {
  const source = resolve(sourceDir, asset)
  const target = resolve(targetDir, asset)
  await copyFile(source, target)
  console.log(`[copy-pdfium-wasm] ${source} -> ${target}`)
}
