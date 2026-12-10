'use strict';

const byId = id => document.getElementById(id);
const business = byId('business');
const chat = byId('chat');
let authorization;
let orderCursor;
let orderFilters;

async function request(path) {
  const response = await fetch(path, {
    cache: 'no-store',
    headers: { Authorization: authorization, 'X-ERP-Request': '1' }
  });
  const result = await response.json();
  if (!response.ok || result.success === false) {
    throw new Error(result.errMsg || ({401: '账号或密码错误', 403: '当前角色无访问权限'}[response.status])
      || '请求失败（' + response.status + '）');
  }
  return result.success === true ? result.data : result;
}

function addText(parent, tag, value) {
  const node = document.createElement(tag);
  node.textContent = value ?? '';
  parent.append(node);
  return node;
}

function table(parent, rows) {
  if (!rows.length) {
    addText(parent, 'p', '没有符合条件的记录。');
    return;
  }
  const table = parent.appendChild(document.createElement('table'));
  const headings = Object.keys(rows[0]);
  const head = table.createTHead().insertRow();
  headings.forEach(header => addText(head, 'th', header));
  const body = table.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    headings.forEach(key => addText(tr, 'td', row[key]));
  }
}

function synchronizeFields() {
  const type = business.elements.kind.value;
  byId('product-fields').hidden = !['product', 'sku-sales'].includes(type);
  byId('date-fields').hidden = !['sales', 'orders', 'sku-sales', 'sales-ranking'].includes(type);
  byId('warehouse-fields').hidden = !['inventory', 'purchases'].includes(type);
  byId('next').hidden = true;
}

async function businessQuery(nextPage) {
  const values = new FormData(business);
  const type = values.get('kind');
  const output = byId('business-result');
  const next = byId('next');
  if (nextPage && (!orderCursor || !orderFilters || type !== 'orders')) return;
  next.hidden = true;
  output.textContent = '查询中…';
  try {
    let path = type;
    if (type === 'product') path = 'products/' + encodeURIComponent(values.get('sku'));
    if (['sales', 'orders', 'sku-sales', 'sales-ranking'].includes(type)) {
      const params = nextPage ? new URLSearchParams(orderFilters)
        : new URLSearchParams({from: values.get('from'), until: values.get('until'), limit: '15'});
      if (nextPage) {
        params.set('cursorDate', orderCursor.date);
        params.set('cursorId', orderCursor.id);
      } else if (type === 'orders') {
        orderFilters = params.toString();
      }
      if (type === 'sku-sales' || type === 'sales-ranking') {
        path = 'sales/products';
        if (type === 'sku-sales') params.set('sku', values.get('sku'));
      }
      path += '?' + params;
    }
    if (type === 'inventory' || type === 'purchases') {
      path += '?' + new URLSearchParams({warehouse: values.get('warehouse'), low: 'true', limit: '15'});
    }

    const result = await request('/api/retail/' + path);
    output.replaceChildren();
    if (type === 'orders') {
      table(output, result.orders);
      orderCursor = result.next;
      next.hidden = !orderCursor;
    } else if (type === 'sales') {
      addText(output, 'p', '净销售额 ' + result.netSales + ' ' + result.currency
        + ' · 净销量 ' + result.netUnits + ' · 发票数 ' + result.invoices);
      table(output, result.days);
    } else if (type === 'sku-sales' || type === 'sales-ranking') {
      addText(output, 'p', '货币 ' + result.currency);
      table(output, result.rows);
    } else {
      table(output, Array.isArray(result) ? result : [result]);
    }
  } catch (error) {
    output.textContent = error.message;
  }
}

byId('signin').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const values = new FormData(form);
  const bytes = new TextEncoder().encode(values.get('username') + ':' + values.get('password'));
  authorization = 'Basic ' + btoa(String.fromCharCode(...bytes));
  byId('status').textContent = '正在登录…';
  try {
    const identity = await request('/api/retail/me');
    const dataset = await request('/api/retail/dataset');
    const bases = await request('/api/knowledge-bases');
    byId('identity').textContent = identity.username + ' · ' + identity.role
      + (identity.warehouse ? ' · 仓库 ' + identity.warehouse : '');
    byId('provenance').textContent = dataset.profile + ' 档 · 交易来源 ' + dataset.source + ' · 库存与采购为仿真';
    const scale = byId('scale');
    scale.replaceChildren();
    for (const [key, label] of Object.entries({
      raw_rows: '原始交易行', line_rows: '去重后明细', order_rows: '发票', product_rows: '商品',
      customer_rows: '有标识客户', activeDocuments: '可管理文档'
    })) {
      if (dataset[key] == null) continue;
      const item = scale.appendChild(document.createElement('div'));
      addText(item, 'dt', label);
      addText(item, 'dd', Number(dataset[key]).toLocaleString('zh-CN'));
    }
    chat.elements.knowledgeBaseId.replaceChildren();
    for (const base of bases.data) {
      const option = addText(chat.elements.knowledgeBaseId, 'option', base.name);
      option.value = base.knowledgeBaseId;
    }
    if (identity.role === 'ADMIN') {
      const stats = await request('/api/retail/cache');
      byId('cache-stats').textContent = '当前进程商品缓存 · 命中 ' + stats.hits
        + ' · 未命中 ' + stats.misses + ' · 访问失败 ' + stats.failures;
      byId('cache-stats').hidden = false;
    }
    form.reset();
    form.hidden = true;
    byId('workbench').hidden = false;
    byId('logout').hidden = false;
    byId('status').textContent = '';
  } catch (error) {
    authorization = undefined;
    byId('status').textContent = error.message;
  }
});

byId('logout').addEventListener('click', () => location.reload());
business.elements.kind.addEventListener('change', synchronizeFields);
business.addEventListener('submit', event => { event.preventDefault(); businessQuery(false); });
byId('next').addEventListener('click', () => businessQuery(true));

chat.addEventListener('submit', async event => {
  event.preventDefault();
  const ask = event.submitter?.value !== 'search';
  const values = new FormData(chat);
  const params = new URLSearchParams(values);
  if (!ask) {
    params.set('query', params.get('question'));
    params.set('topK', '5');
  }
  const output = byId('answer');
  const citations = byId('citations');
  citations.replaceChildren();
  output.textContent = ask ? '正在等待模型…' : '正在检索…';
  try {
    const result = await request('/api/' + (ask ? 'ask' : 'search') + '?' + params);
    const sources = result.citations || result.results || [];
    output.textContent = ask ? result.answer : ('检索到 ' + sources.length + ' 个资料片段');
    for (const source of sources) {
      addText(citations, 'li', [source.sourceName || source.source, source.excerpt || source.text,
        source.chunkIndex == null ? '' : '片段 ' + source.chunkIndex].filter(Boolean).join(' · '));
    }
  } catch (error) {
    output.textContent = error.message;
  }
});
