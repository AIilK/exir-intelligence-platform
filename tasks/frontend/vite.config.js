import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/postcss'

const here = path.dirname(fileURLToPath(import.meta.url))

export default defineConfig({
  plugins: [react()],
  css: {
    postcss: {
      plugins: [tailwind()],
    },
  },
  resolve: {
    alias: {
      '@': path.join(here, 'src'),
    },
  },
  server: {
    port: 5201,
    proxy: {
      '/api/tasks': {
        target: process.env.TASKS_API || 'http://127.0.0.1:8030',
        changeOrigin: true,
      },
    },
  },
})
