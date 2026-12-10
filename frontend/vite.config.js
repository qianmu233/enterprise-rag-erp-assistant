import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { localMcp } from './mcp-local.js'

const target = process.env.DEMO_BACKEND_URL || 'http://127.0.0.1:28088'
const proxy = Object.fromEntries(["/api"].map(path => [path, { target }]))

const status = {
  name: 'local-demo-status',
  configurePreviewServer(server) {
    server.middlewares.use('/__demo_status', (_request, response) => {
      response.setHeader('Content-Type', 'application/json')
      response.setHeader('Cache-Control', 'no-store')
      response.end(JSON.stringify({ app: 'erp-knowledge-workbench', backend: new URL(target).origin }))
    })
  },
}

export default defineConfig({
  plugins: [react(), tailwindcss(), status, {
    name: 'local-erp-mcp-client',
    configureServer(server) { server.middlewares.use(localMcp(target, 5172)) },
    configurePreviewServer(server) { server.middlewares.use(localMcp(target, 5172)) },
  }],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: { host: '127.0.0.1', port: 5172, strictPort: true, proxy },
  preview: { host: '127.0.0.1', port: 5172, strictPort: true, proxy },
})
