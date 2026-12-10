import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ArrowRight, BarChart3, BookOpen, Building2, Database, FileText, History, LogOut, MessageSquare, Plug, Plus, Search, ShieldCheck } from 'lucide-react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Textarea } from '@/components/ui/textarea'
import { ReferenceDocumentList } from '@/components/next-message-item/reference-document-list'
import { Business, Documents, McpTools } from './business'
import { Performance } from './performance'
import { basic, request, streamAnswer } from './api'
import './style.css'

const pages = { chat: ['企业问答', MessageSquare], documents: ['知识库文档', BookOpen],
  business: ['零售业务数据', Database], mcp: ['MCP 工具', Plug], performance: ['历史评测', BarChart3] }
const roleName = { ADMIN: '管理员', FINANCE: '财务', WAREHOUSE: '仓储', EMPLOYEE: '员工' }
const demoRoles = ['ADMIN', 'EMPLOYEE', 'FINANCE', 'WAREHOUSE']
const loopbackHosts = new Set(['127.0.0.1', 'localhost', '[::1]'])
const modes = { knowledge: '知识库问答', auto: '知识库 + ERP', data: '业务问答' }
const historyPath = id => '/api/conversations/' + encodeURIComponent(id) + '/messages'

function Login({ onLogin }) {
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const [localDemo, setLocalDemo] = useState(false)
  const usernameInput = useRef(null)
  const passwordInput = useRef(null)

  useEffect(() => {
    if (!loopbackHosts.has(window.location.hostname)) return

    const lookup = new AbortController()
    fetch('/__demo_status', { cache: 'no-store', credentials: 'omit', signal: lookup.signal })
      .then(response => response.ok ? response.json() : null)
      .then(status => {
        if (status?.app === 'erp-knowledge-workbench' && !lookup.signal.aborted) {
          setLocalDemo(loopbackHosts.has(new URL(status.backend).hostname))
        }
      })
      .catch(() => {})
    return () => lookup.abort()
  }, [])

  function selectDemoAccount(role) {
    const username = role.toLowerCase()
    if (usernameInput.current.value !== username) passwordInput.current.value = ''
    usernameInput.current.value = username
    setError('')
    passwordInput.current.focus()
  }

  async function signin(event) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const auth = basic(values.get('username').trim(), values.get('password'))
    setError(''); setPending(true)
    try {
      const [actor, dataset, bases] = await Promise.all([
        request('/api/retail/me', auth), request('/api/retail/dataset', auth), request('/api/knowledge-bases', auth),
      ])
      onLogin({ auth, actor, dataset, bases: bases.data || [] })
    } catch (failure) { setError(failure.message) }
    finally { setPending(false) }
  }
  return <div className="grid min-h-svh bg-bg-base lg:grid-cols-[0.9fr_1.1fr]">
    <section className="flex flex-col justify-center bg-[#172d4b] p-8 text-white sm:p-14 lg:p-16">
      <div className="mb-7 grid size-12 place-items-center rounded-xl border border-white/25"><Building2 size={24} /></div>
      <h1 className="max-w-xl text-3xl font-semibold tracking-tight sm:text-5xl">企业知识库与 ERP</h1>
      <p className="mt-5 max-w-md text-sm leading-7 text-blue-100/85 sm:text-base">查阅企业资料和引用证据，查询历史销售、销售订单与仿真库存。</p>
    </section>
    <main className="grid place-items-center p-6 sm:p-12">
      <Card className="w-full max-w-sm border-border-default"><CardHeader><CardTitle className="text-2xl">登录工作台</CardTitle>
        <p className="mt-1 text-sm text-text-secondary">使用本地 ERP 角色账号</p></CardHeader>
        <CardContent><form id="signin" className="space-y-4" onSubmit={signin}>
          <label className="field">账号<input ref={usernameInput} name="username" required autoComplete="username" /></label>
          <label className="field">密码<input ref={passwordInput} name="password" type="password" required autoComplete="current-password" /></label>
          {error && <p role="alert" className="error">{error}</p>}
          <Button variant="accent" type="submit" size="lg" loading={pending} className="w-full">登录<ArrowRight /></Button>
        </form>
        {localDemo && <section aria-labelledby="demo-accounts" className="mt-4 space-y-2 border-t border-border-default pt-4">
          <h2 id="demo-accounts" className="text-sm font-medium">本机演示账号</h2>
          <div className="grid grid-cols-2 gap-2">
            {demoRoles.map(role => <Button key={role} type="button" variant="outline" disabled={pending}
              onClick={() => selectDemoAccount(role)}>{roleName[role]} · {role.toLowerCase()}</Button>)}
          </div>
          <p className="text-xs leading-relaxed text-text-secondary">
            选择角色填入用户名。密码见项目目录 <code>.local/retail.env</code> 对应的 <code>RETAIL_*_PASSWORD</code>。
          </p>
        </section>}
        </CardContent>
      </Card>
    </main>
  </div>
}

function Message({ message }) {
  const isUser = message.role === 'user'
  let calls
  try { calls = typeof message.toolCalls === 'string' ? JSON.parse(message.toolCalls) : message.toolCalls }
  catch { calls = message.toolCalls }
  return <article className={isUser ? 'ml-auto max-w-[85%] rounded-2xl bg-[#eaf1ff] px-4 py-3' : 'space-y-3 overflow-hidden rounded-xl border border-border-default bg-bg-base p-4 sm:p-5'}>
    <p className="text-xs font-semibold text-text-secondary">{isUser ? '你' : '助手' + (message.model ? ' · ' + message.model : '')}</p>
    <div className="answer"><Markdown remarkPlugins={[remarkGfm]}>{message.content || (message.streaming ? '等待模型返回…' : '')}</Markdown></div>
    {message.errorMessage && <p className="error" role="alert">{message.errorMessage}</p>}
    {message.citations?.length > 0 && <div className="space-y-2"><p className="text-sm font-medium">引用证据</p><ReferenceDocumentList list={message.citations} /></div>}
    {message.toolCallsCount > 0 && <details className="rounded-lg border border-border-default p-3"><summary className="cursor-pointer text-sm font-medium">
      Function Calling · {message.toolCallsCount} 次</summary><pre className="json mt-2">{JSON.stringify(calls, null, 2)}</pre></details>}
    {message.chart && <details><summary className="cursor-pointer text-sm">回答关联的图表数据</summary><pre className="json">{JSON.stringify(message.chart, null, 2)}</pre></details>}
  </article>
}

function Chat({ auth, bases, selected, setSelected, refreshHistory, newIndex }) {
  const [messages, setMessages] = useState([])
  const [question, setQuestion] = useState('')
  const [mode, setMode] = useState('knowledge')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const controller = useRef(null)
  const skipHistory = useRef(null)
  const liveEnd = useRef(null)
  useEffect(() => {
    if (selected && skipHistory.current === selected) { skipHistory.current = null; return }
    let live = true
    setMessages([]); setError(''); setQuestion(''); setBusy(false)
    if (selected) request(historyPath(selected), auth).then(result => { if (live) setMessages(result.messages) })
      .catch(failure => { if (live) setError(failure.message) })
    return () => { live = false; controller.current?.abort(); controller.current = null }
  }, [selected, auth, newIndex])
  useEffect(() => {
    if (busy) liveEnd.current?.scrollIntoView({ block: 'nearest' })
  }, [messages, busy])
  async function submit(event) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const text = question.trim()
    if (!text) return
    const search = event.nativeEvent.submitter?.value === 'search'
    const params = new URLSearchParams({ question: text, mode })
    if (values.get('base')) params.set('knowledgeBaseId', values.get('base'))
    if (!search && selected) params.set('conversationId', selected)
    const thread = messages
    const user = { role: 'user', content: text, messageId: crypto.randomUUID() }
    const assistant = { role: 'assistant', content: '', streaming: true, messageId: crypto.randomUUID() }
    const abort = new AbortController()
    controller.current = abort
    setBusy(true); setError(''); setMessages([...thread, user, assistant])
    function update(changes) {
      if (controller.current === abort) setMessages([...thread, user, { ...assistant, ...changes }])
    }
    try {
      if (search) {
        params.set('query', text)
        params.set('topK', '5')
        const result = await request('/api/search?' + params, auth, { signal: abort.signal })
        const citations = result.results || []
        update({ content: `检索到 ${citations.length} 个资料片段。`, citations, streaming: false })
        return
      }
      const result = await streamAnswer(params, auth, abort.signal, content => update({ content }))
      update({ content: result.text, citations: result.citations, chart: result.chart, streaming: false })
      if (result.id && controller.current === abort) {
        try {
          const persisted = await request(historyPath(result.id), auth, { signal: abort.signal })
          if (persisted.messages?.at(-1)?.role === 'assistant' && controller.current === abort) setMessages(persisted.messages)
        } catch (failure) { if (!abort.signal.aborted) setError('回答已接收，读取持久化工具记录失败。' + failure.message) }
        if (controller.current === abort && result.id !== selected) { skipHistory.current = result.id; setSelected(result.id) }
        refreshHistory()
      }
    } catch (failure) {
      if (controller.current === abort) {
        setMessages(items => items.map(item => item.messageId === assistant.messageId
          ? { ...item, streaming: false, errorMessage: abort.signal.aborted ? '已停止接收' : failure.message } : item))
      }
    } finally {
      if (controller.current === abort) { setBusy(false); controller.current = null }
    }
  }
  return <div className="mx-auto flex min-h-[calc(100svh-8rem)] max-w-4xl flex-col gap-4">
    {messages.length === 0 && <div className="py-8 sm:pt-14"><h2 className="text-2xl font-semibold">发起企业问答</h2>
      <p className="mt-2 text-sm text-text-secondary">选择可访问的知识库，使用检索或流式问答。</p></div>}
    {error && <p role="alert" className="error">{error}</p>}
    <section className="space-y-3" aria-label="对话消息">{messages.map((message, index) =>
      <Message key={message.messageId || index} message={message} />)}<div ref={liveEnd} /></section>
    <form className="sticky bottom-0 mt-auto space-y-3 rounded-2xl border border-border-default bg-bg-base p-4 shadow-sm" onSubmit={submit}>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="field">问答模式<select value={mode} onChange={event => setMode(event.target.value)} disabled={busy}>
          {Object.entries(modes).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        <label className="field">知识库<select name="base" disabled={busy || mode === 'data'}>
          <option value="">当前角色默认库</option>{bases.map(item => <option key={item.knowledgeBaseId} value={item.knowledgeBaseId}>{item.name}</option>)}</select></label>
      </div>
      <label className="field">问题<Textarea className="min-h-20 rounded-lg border border-border-default p-3" rows={3}
        required maxLength={1000} value={question} onChange={event => setQuestion(event.target.value)} disabled={busy}
        placeholder="例如，库存低于补货阈值时，仓库应该如何处理？" /></label>
      <div className="flex flex-wrap items-center gap-2">
        <Button value="ask" type="submit" variant="accent" size="lg" disabled={busy}>流式问答<ArrowRight /></Button>
        <Button value="search" type="submit" variant="outline" size="lg" disabled={busy}><Search />仅检索引用</Button>
        {busy && <Button type="button" variant="ghost" onClick={() => controller.current?.abort()}>停止接收</Button>}
      </div>
    </form>
  </div>
}

function Workbench({ account, signout }) {
  const [page, setPage] = useState('chat')
  const [history, setHistory] = useState([])
  const [selected, setSelected] = useState(null)
  const [newIndex, setNewIndex] = useState(0)
  const [revision, setRevision] = useState(0)
  const { actor, auth, dataset, bases } = account
  useEffect(() => {
    let live = true
    request('/api/conversations?size=20', auth).then(result => { if (live) setHistory(result.data || []) }).catch(() => {})
    return () => { live = false }
  }, [auth, revision])
  function newChat() { setSelected(null); setPage('chat'); setNewIndex(value => value + 1) }
  return <div className="grid min-h-svh bg-[#f6f8fc] md:grid-cols-[230px_minmax(0,1fr)]">
    <aside className="flex flex-col border-r border-border-default bg-bg-base md:sticky md:top-0 md:h-svh">
      <header className="flex items-center gap-3 px-5 py-5"><div className="grid size-9 place-items-center rounded-lg bg-[#1d3a64] text-white"><Building2 size={18} /></div>
        <div><p className="font-semibold">企业知识库与 ERP</p><p className="text-xs text-text-secondary">零售经营工作台</p></div></header>
      <div className="px-3"><Button className="w-full" variant="accent" size="lg" onClick={newChat}><Plus />新建问答</Button></div>
      <nav aria-label="应用导航" className="grid gap-1 px-3 py-4 max-md:grid-cols-2">
        {Object.entries(pages).map(([key, [label, Icon]]) => <button key={key} onClick={() => setPage(key)} aria-current={page === key ? 'page' : undefined}
          className={'nav-entry ' + (page === key ? 'bg-[#eaf1ff] font-medium text-[#1e4f9c]' : 'text-text-secondary hover:bg-bg-card')}><Icon size={17} />{label}</button>)}
      </nav>
      <div className="hidden min-h-0 flex-1 overflow-auto border-t border-border-default p-3 md:block">
        <p className="flex items-center gap-2 px-2 py-2 text-xs font-medium text-text-secondary"><History size={14} />会话记录</p>
        {history.map(item => <button key={item.conversationId} onClick={() => { setSelected(item.conversationId); setPage('chat') }}
          className={'nav-entry w-full ' + (selected === item.conversationId ? 'bg-bg-card' : 'hover:bg-bg-card')} title={item.title}>
          <FileText className="shrink-0" size={15} /><span className="truncate">{item.title || '未命名会话'}</span></button>)}
        {!history.length && <p className="px-2 py-1 text-xs text-text-secondary">暂无会话记录</p>}
      </div>
    </aside>
    <main className="min-w-0">
      <header className="flex min-h-16 flex-wrap items-center justify-between gap-2 border-b border-border-default bg-bg-base px-5 sm:px-8">
        <h1 className="font-semibold">{pages[page][0]}</h1>
        <div className="flex items-center gap-3 text-sm text-text-secondary"><ShieldCheck size={16} />
          <span>{actor.username} · {roleName[actor.role] || actor.role}{actor.warehouse && ' · ' + actor.warehouse + ' 号仓'}</span>
          <Button variant="ghost" onClick={signout}><LogOut />退出</Button></div>
      </header>
      <div className="mx-auto max-w-7xl p-4 sm:p-7">
        {page === 'chat' && <Chat auth={auth} bases={bases} selected={selected} setSelected={setSelected}
          refreshHistory={() => setRevision(value => value + 1)} newIndex={newIndex} />}
        {page === 'business' && <Business auth={auth} dataset={dataset} actor={actor} />}
        {page === 'documents' && <Documents auth={auth} bases={bases} actor={actor} />}
        {page === 'mcp' && <McpTools auth={auth} actor={actor} />}
        {page === 'performance' && <Performance />}
      </div>
    </main>
  </div>
}

function App() {
  const [account, setAccount] = useState(null)
  return account ? <Workbench account={account} signout={() => setAccount(null)} /> : <Login onLogin={setAccount} />
}
createRoot(document.getElementById('root')).render(<App />)
