/** Block the service-only feed before Vite or the static server dispatches proxies. */
export function proxyAllowed(url, isolated = false) {
  let path
  try {
    path = (url || '/').split('?')[0]
    for (let i = 0; i < 4 && path.includes('%'); i += 1) {
      const decoded = decodeURIComponent(path)
      if (decoded === path) break
      path = decoded
    }
    if (path.includes('%')) return false
    path = new URL(path.replace(/\\/g, '/').replace(/\/+/g, '/'), 'http://127.0.0.1').pathname
  } catch {
    return false
  }
  if (/^\/api\/internal\/p02(?:\/|$)/i.test(path)) return false
  if (isolated && /^(?:\/api(?:\/|$)|\/__reconciliation_proxy)/i.test(path)) {
    return /^\/api\/v1\/(?:auth|p02)(?:\/|$)/.test(path)
  }
  return true
}

export function p02ProxyBoundary(isolated) {
  const install = ({ middlewares }) => {
    middlewares.use((req, res, next) => {
      if (!proxyAllowed(req.url, isolated)) {
        res.writeHead(404).end()
        return
      }
      next()
    })
  }
  return { name: 'exir-p02-proxy-boundary', configureServer: install, configurePreviewServer: install }
}

