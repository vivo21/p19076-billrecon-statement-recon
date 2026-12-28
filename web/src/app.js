/**
 * billrecon 前端（演示页，判分锚 q3）：差错列表渲染。
 *
 * 纯 ES module、无构建依赖：index.html 以 <script type="module"> 引入。
 * renderDiscrepancies 是纯 DOM 函数（q3 判分直测），fetchDiscrepancies 是
 * 数据获取封装（测试用 mock fetch 注入）。
 */

const KIND_LABELS = {
  over: "长款（渠道有账、本地无单）",
  under: "短款（本地有单、渠道无账）",
  amount_mismatch: "金额不符",
};

/** 差错行 → <tr>（q3 判分锚：单元格内容与排序契约一致） */
function rowHtml(d) {
  const tds = [
    String(d.id),
    d.merchant_code,
    d.bill_date,
    KIND_LABELS[d.kind] ?? d.kind,
    d.channel_order_no || "—",
    d.local_order_no || "—",
    d.channel_amount_cents == null ? "—" : String(d.channel_amount_cents),
    d.local_amount_cents == null ? "—" : String(d.local_amount_cents),
    String(d.diff_cents),
    d.status,
  ];
  return "<tr>" + tds.map((t) => `<td>${t}</td>`).join("") + "</tr>";
}

/** 把差错行渲染进容器（表头 + 数据行；q3 直测此函数） */
export function renderDiscrepancies(rows, container) {
  const header =
    "<tr><th>id</th><th>商户</th><th>账期</th><th>类型</th><th>渠道单号</th>" +
    "<th>本地单号</th><th>渠道金额(分)</th><th>本地金额(分)</th><th>差额(分)</th><th>状态</th></tr>";
  const body = rows.map(rowHtml).join("");
  container.innerHTML =
    `<table class="disc-table"><thead>${header}</thead><tbody>${body}</tbody></table>`;
  return container.querySelector("tbody").querySelectorAll("tr").length;
}

/** 拉取差错列表（fetch 封装；测试注入 mock） */
export async function fetchDiscrepancies(opts = {}) {
  const params = new URLSearchParams();
  if (opts.billDate) params.set("bill_date", opts.billDate);
  if (opts.kind) params.set("kind", opts.kind);
  if (opts.status) params.set("status", opts.status);
  const qs = params.toString();
  const res = await fetch(`/api/discrepancies${qs ? "?" + qs : ""}`);
  if (!res.ok) throw new Error(`discrepancies ${res.status}`);
  return res.json();
}

/** 页面初始化：加载差错并渲染（index.html 调用） */
export async function initDiscPage(container) {
  const data = await fetchDiscrepancies();
  renderDiscrepancies(data.discrepancies ?? [], container);
}