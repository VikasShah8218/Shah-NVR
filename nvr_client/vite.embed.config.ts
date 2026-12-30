// The map page for the desktop app (docs/DESKTOP_MAP_PLAN.md D5): the same map code, built into
// nvr_desktop/ui/map_embed/ and served there by the app (custom nvrmap: scheme). `npm run build:embed`.
import path from 'node:path'
import { defineConfig, mergeConfig } from 'vite'
import base from './vite.config.ts'

export default mergeConfig(base, defineConfig({
  base: './',
  build: {
    outDir: path.resolve(import.meta.dirname, '../nvr_desktop/ui/map_embed'),
    emptyOutDir: true,
    chunkSizeWarningLimit: 2500,
    rollupOptions: { input: path.resolve(import.meta.dirname, 'map-embed.html') },
  },
}))
