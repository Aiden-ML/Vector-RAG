const emptyMessages = new Set([
  'No data in this time range',
  '所选时段暂无数据',
  'Nothing traced by evaluators in this time range',
  '所选时段暂无评测器追踪',
  'No LLM span errors in this time range',
  '所选时段内没有模型调用错误',
  'No tool span errors in this time range',
  '所选时段内没有工具调用错误',
]);

/** 只折叠 Phoenix 已确认无数据的图表。保留延迟加载和错误提示，切换项目后重新判断。 */
export function syncDashboardPanels(doc: Document) {
  if (!/^\/phoenix\/dashboards(?:\/|$)/.test(doc.location.pathname)) return;
  const rows = new Set<HTMLElement>();
  for (const panel of doc.querySelectorAll<HTMLElement>('main .deferred-chart-panel')) {
    const row = panel.parentElement;
    if (!row) continue;
    const status = panel.querySelector('[role="status"]')?.textContent?.trim();
    const empty = !!status && emptyMessages.has(status);
    // 仅隐藏卡片内容，保留 Phoenix 的组件和订阅，确保新数据到达后能够恢复。
    panel.classList.toggle('vector-empty-chart', empty);
    rows.add(row);
  }
  for (const row of rows) {
    const panels = row.querySelectorAll('.deferred-chart-panel');
    row.classList.toggle(
      'vector-empty-row',
      Array.from(panels).every((panel) => panel.classList.contains('vector-empty-chart')),
    );
  }
}
