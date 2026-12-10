import { useState } from 'react'
import { Database, PackageSearch, PlugZap } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { ListPageCard } from '@/components/list-page-card'
import { mcp, request } from './api'

const queries = { sales: '销售额与趋势', 'sales-ranking': '销售排行', orders: '销售订单',
  inventory: '库存预警', product: '商品资料', 'sku-sales': '商品销售', purchases: '采购订单' }
const labels = { date: '日期', netSales: '净销售额', netUnits: '净销量', invoices: '发票数',
  currency: '币种', warehouse_id: '仓库', on_hand: '现存量', reorder_point: '补货阈值',
  onHand: '现存量', reorderPoint: '补货阈值', netGbp: '净额（GBP）', invoice: '发票', units: '销量',
  name: '名称', line_rows: '去重明细', order_rows: '发票', product_rows: '商品', customer_rows: '有标识客户' }

export function DataTable({ rows }) {
  if (!rows.length) return <p className="py-6 text-center text-sm text-text-secondary">暂无符合条件的记录</p>
  const columns = [...new Set(rows.flatMap(Object.keys))]
  return <div className="overflow-auto rounded-lg border border-border-default"><table className="w-full text-left text-sm">
    <thead className="bg-bg-card"><tr>{columns.map(key => <th className="px-3 py-2 font-medium" key={key}>{labels[key] || key}</th>)}</tr></thead>
    <tbody className="divide-y divide-border-default">{rows.map((row, index) => <tr key={row.id || row.sku + ':' + index}>
      {columns.map(key => <td className="break-words px-3 py-2 align-top tabular-nums" key={key}>
        {row[key] == null ? '—' : typeof row[key] === 'object' ? JSON.stringify(row[key]) : String(row[key])}</td>)}</tr>)}</tbody>
  </table></div>
}

export function Business({ auth, dataset, actor }) {
  const [kind, setKind] = useState('sales')
  const [report, setReport] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const date = ['sales', 'orders', 'sku-sales', 'sales-ranking'].includes(kind)
  const sku = ['product', 'sku-sales'].includes(kind)
  const warehouse = ['inventory', 'purchases'].includes(kind)
  async function query(values, next) {
    setLoading(true)
    setError('')
    try {
      let path = kind
      let filters = new URLSearchParams()
      if (date) filters = new URLSearchParams({ from: values.get('from'), until: values.get('until'), limit: '15' })
      if (next) { filters.set('cursorDate', next.date); filters.set('cursorId', next.id) }
      if (kind === 'product') path = 'products/' + encodeURIComponent(values.get('sku').trim())
      if (kind === 'sku-sales' || kind === 'sales-ranking') {
        path = 'sales/products'
        if (sku) filters.set('sku', values.get('sku').trim())
      }
      if (warehouse) filters = new URLSearchParams({ warehouse: values.get('warehouse'), low: 'true', limit: '15' })
      const result = await request('/api/retail/' + path + (filters.size ? '?' + filters : ''), auth)
      setReport({ result, values })
    } catch (failure) { setReport(null); setError(failure.message) }
    finally { setLoading(false) }
  }
  const result = report?.result
  const rows = result ? result.days || result.orders || result.rows || (Array.isArray(result) ? result : [result]) : []
  return <div className="space-y-4">
    <Card className="border-border-default"><CardHeader><CardTitle className="flex items-center gap-2"><Database size={18} />业务数据来源</CardTitle></CardHeader>
      <CardContent className="space-y-3"><p className="text-sm text-text-secondary">{dataset.profile} 档 · {dataset.source || dataset.dataset_id || 'Online Retail II'}。交易是公开历史数据，库存与采购采用仿真数据。</p>
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">{['line_rows', 'order_rows', 'product_rows', 'customer_rows'].map(key =>
          <div key={key}><dt className="text-sm text-text-secondary">{labels[key]}</dt><dd className="text-2xl font-semibold tabular-nums">{dataset[key]?.toLocaleString('zh-CN') ?? '—'}</dd></div>)}</dl>
      </CardContent></Card>
    <ListPageCard className="min-h-0"><CardHeader><CardTitle>零售业务查询</CardTitle></CardHeader>
      <CardContent className="space-y-4">
        <form className="flex flex-wrap items-end gap-3" onSubmit={event => { event.preventDefault(); query(new FormData(event.currentTarget)) }}>
          <label className="field">查询类型<select value={kind} disabled={loading} onChange={event => { setKind(event.target.value); setReport(null); setError('') }}>
            {Object.entries(queries).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
          {date && <><label className="field">起始日<input required type="date" name="from" defaultValue="2011-10-01" /></label>
            <label className="field">结束日（不含）<input required type="date" name="until" defaultValue="2011-10-27" /></label></>}
          {sku && <label className="field">商品编码<input name="sku" defaultValue="85123A" required maxLength={32} /></label>}
          {warehouse && <label className="field">仓库编号<input type="number" name="warehouse" min="1" max="3" required defaultValue={actor.warehouse || 1} /></label>}
          <Button type="submit" variant="accent" size="lg" loading={loading}><PackageSearch />查询</Button>
        </form>
        {error && <p role="alert" className="error">{error}</p>}
        {result && <>
          {result.netSales != null && <p className="text-lg font-semibold">净销售额 {result.netSales} {result.currency} · {result.netUnits} 件 · {result.invoices} 张发票</p>}
          <p className="text-sm text-text-secondary">{warehouse ? '来源 · ERP 仓储仿真' : '来源 · Java ERP / MySQL 历史交易'}</p>
          <DataTable rows={rows} />
          {result.next && <Button variant="outline" disabled={loading} onClick={() => query(report.values, result.next)}>下一页</Button>}
        </>}
      </CardContent>
    </ListPageCard>
  </div>
}

export function McpTools({ auth, actor }) {
  const [session, setSession] = useState(null)
  const [selected, setSelected] = useState('')
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const tool = session?.tools.find(item => item.name === selected)
  async function discover() {
    setLoading(true); setError(''); setResult(null); setSession(null)
    try {
      const result = await mcp(auth, 'initialize', { protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'erp-workbench', version: '1.0' } })
      await mcp(auth, 'notifications/initialized', undefined, result.protocolVersion)
      const catalog = await mcp(auth, 'tools/list', {}, result.protocolVersion)
      setSession({ protocol: result.protocolVersion, info: result.serverInfo, tools: catalog.tools })
      setSelected(catalog.tools[0]?.name || '')
    } catch (failure) { setError(failure.message) }
    finally { setLoading(false) }
  }
  async function invoke(event) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const args = Object.fromEntries(Object.entries(tool.inputSchema.properties || {}).flatMap(([name, spec]) => {
      const value = String(values.get(name) || '').trim()
      return value ? [[name, spec.type === 'integer' ? Number(value) : value]] : []
    }))
    setLoading(true); setError(''); setResult(null)
    try {
      const reply = await mcp(auth, 'tools/call', { name: tool.name, arguments: args }, session.protocol)
      setResult({ arguments: args, ...reply })
    } catch (failure) { setError(failure.message) }
    finally { setLoading(false) }
  }
  const suggested = { from: '2011-10-01', until: '2011-10-04', sku: '85123A', warehouse: String(actor.warehouse || 1), limit: '5' }
  return <div className="space-y-4">
    <Card className="border-border-default"><CardHeader><CardTitle className="flex items-center gap-2"><PlugZap size={18} />Java ERP MCP 服务</CardTitle></CardHeader>
      <CardContent className="space-y-4">
        <p className="text-sm text-text-secondary">使用当前登录角色初始化连接、动态发现并执行只读工具。</p>
        <Button variant="accent" size="lg" loading={loading} onClick={discover}>连接并发现工具</Button>
        {error && <p className="error" role="alert">{error}</p>}
        {session && <><p role="status" className="text-sm text-emerald-800">连接成功 · {session.info?.name} · 协议 {session.protocol}</p>
          <label className="field max-w-lg">工具<select value={selected} onChange={event => { setSelected(event.target.value); setResult(null) }}>
            {session.tools.map(item => <option key={item.name}>{item.name}</option>)}</select></label></>}
        {tool && <><p className="text-sm">{tool.description}</p>
          <form className="flex flex-wrap items-end gap-3" key={tool.name} onSubmit={invoke}>
            {Object.entries(tool.inputSchema.properties || {}).map(([key, spec]) => <label className="field" key={key}>
              {key}<input name={key} required={tool.inputSchema.required?.includes(key)} type={spec.type === 'integer' ? 'number' : 'text'}
                min={spec.minimum} max={spec.maximum} maxLength={spec.maxLength} defaultValue={suggested[key] || ''} /></label>)}
            <Button size="lg" variant="outline" type="submit" loading={loading}>执行只读调用</Button>
          </form></>}
        {result && <div className="space-y-2"><p role="status" className={result.isError ? 'error' : 'text-sm text-emerald-800'}>
          {result.isError ? '工具返回错误或拒绝访问' : '工具调用成功'}</p>
          <pre className="json">{JSON.stringify(result, null, 2)}</pre></div>}
      </CardContent></Card>
  </div>
}

export function Documents({ auth, bases, actor }) {
  const [items, setItems] = useState(null)
  const [selected, select] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  async function load(id, form) {
    setLoading(true); setError(''); setNote('')
    try {
      const path = '/api/knowledge-bases/' + encodeURIComponent(id) + '/documents'
      if (form) { await request(path, auth, { method: 'POST', body: form }); setNote('文档已导入') }
      const result = await request(path, auth)
      setItems(result.data || result.documents || [])
    } catch (failure) { setItems(null); setError(failure.message) }
    finally { setLoading(false) }
  }
  return <ListPageCard><CardHeader><CardTitle>知识库文档</CardTitle></CardHeader><CardContent className="space-y-4">
    <label className="field max-w-lg">知识库<select disabled={loading} value={selected} onChange={event => {
      select(event.target.value); setItems(null); if (event.target.value) load(event.target.value)
    }}><option value="">选择知识库</option>{bases.map(base => <option key={base.knowledgeBaseId} value={base.knowledgeBaseId}>{base.name}</option>)}</select></label>
    {actor.role === 'ADMIN' && selected && <form className="flex flex-wrap items-end gap-2" onSubmit={event => {
      event.preventDefault(); load(selected, new FormData(event.currentTarget))
    }}><label className="field">导入资料<input type="file" name="file" required /></label><Button variant="outline" size="lg" loading={loading} type="submit">导入</Button></form>}
    {loading && <p role="status">读取文档中…</p>}{note && <p role="status">{note}</p>}
    {error && <p role="alert" className="error">{error}</p>}{items && <DataTable rows={items} />}
  </CardContent></ListPageCard>
}
