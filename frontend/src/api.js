export function basic(username, password) {
  return 'Basic ' + btoa(String.fromCharCode(...new TextEncoder().encode(username + ':' + password)))
}

export async function request(path, auth, options = {}) {
  const response = await fetch(path, { cache: 'no-store', redirect: 'error', ...options,
    headers: { Authorization: auth, 'X-ERP-Request': '1', ...options.headers } })
  if (response.status === 401) throw new Error('账号或密码错误，或认证已失效')
  if (response.status === 403) throw new Error('当前角色没有访问此资源的权限')
  if (response.ok && options.headers?.Accept === 'text/event-stream'
      && response.headers.get('content-type')?.includes('text/event-stream')) return response
  const result = await response.json().catch(() => ({}))
  if (!response.ok || result.success === false) throw new Error(result.errMsg || result.message || `请求失败（${response.status}）`)
  return result.success === true ? result.data : result
}

// Ported from the existing workbench's typed SSE decoder. Keep CRLF across network fragments.
export async function streamAnswer(params, auth, signal, onDelta) {
  const response = await request('/api/ask/stream?' + params, auth, { signal, headers: { Accept: 'text/event-stream' } })
  if (!(response instanceof Response)) throw new Error('服务未返回 SSE 数据流')
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  const state = { id: response.headers.get('X-Conversation-Id'), text: '', citations: [], chart: null, done: false }
  let buffer = ''
  try {
    while (!state.done) {
      const { done, value } = await reader.read()
      buffer += value || ''
      let separator
      while ((separator = /\r?\n\r?\n/.exec(buffer)) !== null) {
        const eventLines = buffer.slice(0, separator.index).split(/\r?\n/)
        buffer = buffer.slice(separator.index + separator[0].length)
        const event = eventLines.find(line => line.startsWith('event:'))?.slice(6).trim()
        const data = eventLines.filter(line => line.startsWith('data:')).map(line => line.slice(5).replace(/^ /, '')).join('\n')
        if (!data) continue
        const payload = JSON.parse(data)
        if (event === 'delta') { state.text += payload.text || ''; onDelta(state.text) }
        if (event === 'citations') state.citations = payload.citations || []
        if (event === 'chart') state.chart = payload.chart
        if (event === 'error') throw new Error(payload.message || '问答服务返回错误')
        if (event === 'done') { state.done = true; break }
      }
      if (done && !state.done) throw new Error('服务连接提前结束')
    }
    return state
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

export async function mcp(auth, method, params, protocol) {
  const notification = method === 'notifications/initialized'
  const response = await fetch('/local-mcp', {
    method: 'POST', credentials: 'omit', redirect: 'error', cache: 'no-store',
    headers: { Authorization: auth, 'X-ERP-Request': '1', 'Content-Type': 'application/json',
      ...(protocol ? { 'MCP-Protocol-Version': protocol } : {}) },
    body: JSON.stringify({ jsonrpc: '2.0', ...(notification ? {} : { id: crypto.randomUUID() }), method, params }),
    signal: AbortSignal.timeout(15000),
  })
  if (notification && response.ok) return
  if (!response.ok) throw new Error(({401: '登录已失效', 403: '当前角色无权访问 MCP 服务',
    404: 'Java ERP MCP 未启用'})[response.status] || `MCP 请求失败（${response.status}）`)
  const payload = await response.text()
  const data = response.headers.get('content-type')?.includes('text/event-stream') ?
    payload.split(/\r?\n/).find(line => line.startsWith('data:'))?.slice(5) : payload
  const result = JSON.parse(data)
  if (result.error) throw new Error(result.error.message || 'MCP 协议错误')
  return result.result
}
