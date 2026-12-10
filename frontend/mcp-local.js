const methods = new Set(['initialize', 'notifications/initialized', 'tools/list', 'tools/call'])
const tools = new Set(['query_sales', 'query_inventory', 'query_orders', 'query_sales_rank'])
const maxBytes = 8192

// The Java MCP endpoint stays restricted to direct local clients. This controller
// is the local browser app's client, with a fixed destination and no ambient login.
export function localMcp(target, port) {
  const endpoint = new URL('/api/retail/mcp', target)
  const origin = 'http://127.0.0.1:' + port
  if (endpoint.protocol !== 'http:' || endpoint.hostname !== '127.0.0.1') {
    throw new Error('ERP MCP requires a loopback HTTP backend')
  }

  return async function handle(req, res, next) {
    if (req.url !== '/local-mcp') return next()
    res.setHeader('Cache-Control', 'no-store')
    if (req.method !== 'POST' || req.socket.remoteAddress !== '127.0.0.1'
        || req.headers.host !== '127.0.0.1:' + port || req.headers.origin !== origin
        || req.headers['x-erp-request'] !== '1' || req.headers['content-type'] !== 'application/json'
        || !/^Basic [A-Za-z0-9+/=]+$/.test(req.headers.authorization || '')) {
      res.writeHead(403).end()
      return
    }
    try {
      const chunks = []
      let length = 0
      for await (const chunk of req.iterator({ destroyOnReturn: false })) {
        length += chunk.length
        if (length > maxBytes) { res.writeHead(413, { Connection: 'close' }).end(); return }
        chunks.push(chunk)
      }
      const body = Buffer.concat(chunks)
      const call = JSON.parse(body)
      if (call?.jsonrpc !== '2.0' || !methods.has(call.method)
          || (call.method === 'tools/call' && !tools.has(call.params?.name))) {
        res.writeHead(400).end()
        return
      }
      const headers = { Authorization: req.headers.authorization, 'X-ERP-Request': '1',
        'Content-Type': 'application/json', Accept: 'application/json, text/event-stream' }
      const protocol = req.headers['mcp-protocol-version']
      if (typeof protocol === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(protocol)) headers['MCP-Protocol-Version'] = protocol
      const result = await fetch(endpoint, { method: 'POST', headers, body, redirect: 'error', signal: AbortSignal.timeout(12000) })
      res.writeHead(result.status, { 'Content-Type': result.headers.get('content-type') || 'text/plain; charset=utf-8',
        'X-Content-Type-Options': 'nosniff' })
      res.end(Buffer.from(await result.arrayBuffer()))
    } catch (failure) {
      if (res.headersSent) res.end()
      else res.writeHead(failure instanceof SyntaxError ? 400 : 502).end()
    }
  }
}
