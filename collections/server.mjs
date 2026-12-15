// Standalone production web + proxy server for Receivables Collections (port 5190)
// Proxies /api/collections/* -> http://127.0.0.1:8020 and serves collections/frontend/dist
import http from 'node:http'
import fs from 'node:fs'
import path from 'node:path'
import zlib from 'node:zlib'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const DIST = path.join(here, 'frontend', 'dist')
const PORT = Number(process.env.COLLECTIONS_PORT || 5190)
const HOST = process.env.COLLECTIONS_HOST || '0.0.0.0'
const COLLECTIONS_API = new URL(process.env.COLLECTIONS_API || 'http://127.0.0.1:8020')

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
  '.ttf': 'font/ttf',
}
const COMPRESSIBLE = new Set(['.html', '.js', '.mjs', '.css', '.json', '.svg'])

const cache = new Map()
function load(file) {
  const stat = fs.statSync(file)
  const hit = cache.get(file)
  if (hit && hit.mtime === stat.mtimeMs) return hit
  const ext = path.extname(file).toLowerCase()
  const raw = fs.readFileSync(file)
  const entry = { mtime: stat.mtimeMs, ext, raw, type: TYPES[ext] || 'application/octet-stream' }
  if (COMPRESSIBLE.has(ext) && raw.length > 1024) {
    entry.br = zlib.brotliCompressSync(raw, { params: { [zlib.constants.BROTLI_PARAM_QUALITY]: 9 } })
    entry.gz = zlib.gzipSync(raw, { level: 9 })
  }
  cache.set(file, entry)
  return entry
}

function sendFile(req, res, file, cacheControl) {
  const e = load(file)
  const accept = String(req.headers['accept-encoding'] || '')
  let body = e.raw
  const headers = { 'Content-Type': e.type, 'Cache-Control': cacheControl, Vary: 'Accept-Encoding' }
  if (e.br && /\bbr\b/.test(accept)) {
    body = e.br
    headers['Content-Encoding'] = 'br'
  } else if (e.gz && /\bgzip\b/.test(accept)) {
    body = e.gz
    headers['Content-Encoding'] = 'gzip'
  }
  headers['Content-Length'] = body.length
  res.writeHead(200, headers)
  res.end(req.method === 'HEAD' ? undefined : body)
}

function serveStatic(req, res) {
  let pathname
  try {
    pathname = decodeURIComponent(new URL(req.url, 'http://x').pathname)
  } catch {
    res.writeHead(400).end()
    return
  }
  const file = path.join(DIST, path.normalize(pathname))
  if (!file.startsWith(DIST + path.sep) && file !== DIST) {
    res.writeHead(403).end()
    return
  }
  if (pathname !== '/' && fs.existsSync(file) && fs.statSync(file).isFile()) {
    const immutable = pathname.startsWith('/assets/')
    sendFile(req, res, file, immutable ? 'public, max-age=31536000, immutable' : 'no-cache')
    return
  }
  const index = path.join(DIST, 'index.html')
  if (!fs.existsSync(index)) {
    res.writeHead(503, { 'Content-Type': 'text/plain; charset=utf-8' }).end('dist/index.html not found - run vite build first.')
    return
  }
  sendFile(req, res, index, 'no-store, no-cache, must-revalidate')
}

function proxy(req, res, target) {
  const headers = { ...req.headers, host: target.host }
  const upstream = http.request(
    { hostname: target.hostname, port: target.port || 80, method: req.method, path: req.url, headers },
    (up) => {
      res.writeHead(up.statusCode || 502, up.headers)
      up.pipe(res)
    },
  )
  upstream.on('error', (err) => {
    if (!res.headersSent) res.writeHead(502, { 'Content-Type': 'application/json; charset=utf-8' })
    res.end(JSON.stringify({ detail: 'بک‌اند وصول در دسترس نیست', error: err.message }))
  })
  req.pipe(upstream)
}

const server = http.createServer((req, res) => {
  const url = req.url || '/'
  if (url === '/api/collections' || url.startsWith('/api/collections/')) {
    proxy(req, res, COLLECTIONS_API)
    return
  }
  serveStatic(req, res)
})

server.listen(PORT, HOST, () => {
  console.log(`Collections server listening on http://${HOST}:${PORT} -> API ${COLLECTIONS_API.href}`)
})
