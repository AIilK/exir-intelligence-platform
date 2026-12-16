import { readFileSync } from 'node:fs'
import assert from 'node:assert/strict'
import test from 'node:test'
import { proxyAllowed } from '../build/p02-proxy.js'

const source = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')

test('service-only route is denied ahead of both Unified proxies', () => {
  for (const uri of ['/api/internal/p02', '/api/internal/p02/order?scope=k:11', '/api/internal/%70%30%32/order',
    '/api/v1/../internal/p02/order', '/api/internal%2fp02/order']) {
    assert.equal(proxyAllowed(uri), false)
  }
  assert.equal(proxyAllowed('/api/hybrid'), true)
  assert.equal(proxyAllowed('/api/v1/p02/config'), true)
  assert.match(source('../server.mjs'), /if \(!proxyAllowed\(url, isolated\)\)/)
  assert.match(source('../vite.config.js'), /p02ProxyBoundary\(isolated\)/)
})

test('evaluation proxy exposes only local auth and P02 APIs', () => {
  assert.equal(proxyAllowed('/api/v1/auth/login', true), true)
  assert.equal(proxyAllowed('/api/v1/p02/cases?kind=order', true), true)
  assert.equal(proxyAllowed('/api/v1/whatsapp', true), false)
  assert.equal(proxyAllowed('/api/rk_sales', true), false)
  assert.equal(proxyAllowed('/__reconciliation_proxy', true), false)
})

test('workspace actually mounts and notifications belong to the shared shell', () => {
  const routes = source('../src/main.jsx')
  const shell = source('../src/Shell.jsx')
  assert.match(routes, /path="operations\/hybrid" element=\{page\(HybridOperations\)\}/)
  assert.match(shell, /useP02Shell\(session.profile.user\)/)
  assert.match(shell, /<P02Notices/)
  assert.match(shell, /<AlarmBell/)
  assert.match(shell, /if \(path === '\/operations\/hybrid'\) return Boolean\(p02\?\.config\)/)
})

test('ending a session drops legacy responses and older failures cannot erase new entries', async () => {
  const moduleSource = source('../src/data.js').split('const TTL = ')[1].split('/**')[0]
  const target = new EventTarget()
  const pending = []
  const fetchJson = () => new Promise((resolve, reject) => pending.push({ resolve, reject }))
  const loadJson = new Function('window', 'fetchJson',
    'const TTL = ' + moduleSource.replace('export function ', 'function ') + '\nreturn loadJson')(target, fetchJson)
  const first = loadJson('/api/v1/test')
  assert.equal(loadJson('/api/v1/test'), first)
  target.dispatchEvent(new Event('exir:session-ended'))
  const next = loadJson('/api/v1/test')
  assert.notEqual(first, next)
  pending[0].reject(new Error('old session'))
  await assert.rejects(first)
  assert.equal(loadJson('/api/v1/test'), next)
  pending[1].resolve({ safe: true })
  assert.deepEqual(await next, { safe: true })
})

