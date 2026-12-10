import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import audit from '../../docs/retail-evidence/dataset-audit.json'
import sql from '../../docs/retail-evidence/sql-comparison.json'
import evidence from '../../docs/retail-round2-evidence/summary.json'
import { DataTable } from './business'

const fixed = value => Number(value).toFixed(2)
const percent = value => (Number(value) * 100).toFixed(1) + '%'
const scan = result => [...result.analyze.matchAll(/actual time=.*? rows=(\d+)/g)].at(-1)?.[1]

export function Performance() {
  const { deep_offset: offset, keyset } = sql.results
  const direct = evidence.cache['ranking/50/A']
  const final = evidence.cache['ranking/50/D']
  const full = audit.datasets.find(item => item.manifest.profile === 'full')
  return <div className="space-y-4">
    <Card className="border-border-default"><CardHeader><CardTitle>公开历史数据与 MySQL 深分页</CardTitle></CardHeader>
      <CardContent className="space-y-4">
        <p className="text-sm text-text-secondary">UCI Online Retail II · 全量档去重交易 {full.actual.line.toLocaleString('zh-CN')} 条。页深 20,000，每页 25 条，结果集合一致。</p>
        <DataTable rows={[
          { 指标: '客户端 P95（ms）', OFFSET: fixed(offset.p95_ms), 游标: fixed(keyset.p95_ms) },
          { 指标: '索引实际扫描行数', OFFSET: scan(offset), 游标: scan(keyset) },
        ]} />
        <details><summary className="cursor-pointer text-sm">查看 MySQL 实际执行计划</summary>
          <pre className="json mt-2">{offset.analyze + '\n' + keyset.analyze}</pre></details>
      </CardContent></Card>
    <Card className="border-border-default"><CardHeader><CardTitle>销售排行 · 50 并发</CardTitle></CardHeader>
      <CardContent className="space-y-4"><p className="text-sm text-text-secondary">ERP 第二轮独立实验。A 为基线，D 为缓存及连接池联合配置。取独立重复的中位数。</p>
        <DataTable rows={[
          { 指标: '完成吞吐（请求／秒）', A: fixed(direct.qps_median), D: fixed(final.qps_median) },
          { 指标: 'HTTP P95（ms）', A: fixed(direct.http_p95_median_ms), D: fixed(final.http_p95_median_ms) },
        ]} /><p className="text-sm">D 相对 A 的吞吐提升 {percent(final.qps_median / direct.qps_median - 1)}。</p>
      </CardContent></Card>
    <Card className="border-border-default"><CardHeader><CardTitle>零售政策检索</CardTitle></CardHeader>
      <CardContent className="space-y-4"><p className="text-sm text-text-secondary">政策题库第二轮结果。Recall@5 只统计有相关证据的问题，负题有返回片段独立计数。</p>
        <DataTable rows={Object.entries(evidence.retail_retrieval).map(([strategy, row]) => ({
          策略: strategy, 'Recall@5': percent(row.recall5), 有证据题: row.relevant_cases,
          负题返回候选: row.negative_nonempty + ' / ' + row.negative_cases, 'P95（ms）': fixed(row.p95_ms),
        }))} />
        <p className="text-xs text-text-secondary">归档于 <code>docs/retail-evidence</code> 与 <code>docs/retail-round2-evidence</code>。</p>
      </CardContent></Card>
  </div>
}
