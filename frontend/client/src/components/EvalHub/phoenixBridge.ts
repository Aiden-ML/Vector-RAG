/**
 * Same-origin bridge for embedding Arize Phoenix inside Vector / VectorRAG Evaluation Hub:
 * 1. Hides Phoenix's native left sidebar & native Ask PXI top-nav trigger while preserving Phoenix's
 *    full native interactive AI Assistant drawer.
 * 2. Intercepts ALL `/settings` & `Assistant settings` clicks inside Phoenix and redirects them
 *    directly into our main Vector Settings dialog (`tab: 'evalAssistant'`).
 * 3. Replaces Phoenix's `.pxi-animated-glyph` brand icon (next to New Chat) with our main Vector Logo SVG.
 * 4. Dynamically docks Phoenix's time-range controls inline via ResizeObserver (zero overlap in zh & en).
 * 5. Provides comprehensive reversible zh-Hans <-> en localization across all 4 eval views + Assistant panel.
 */

const STYLE_ELEMENT_ID = 'vector-phoenix-unified-skin';
const ORIGINAL_TEXT_MAP = new WeakMap<Text, string>();
const DOCK_RESIZE_OBSERVERS = new WeakMap<HTMLElement, ResizeObserver>();
const SETTINGS_INTERCEPTORS = new WeakMap<Document, EventListener>();

const VECTOR_LOGO_DARK_SVG =
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">` +
  `<rect x="2" y="2" width="96" height="96" rx="22" fill="#132640" stroke="#385576" stroke-width="1.2"/>` +
  `<g fill="none" stroke="#AABDD5" stroke-width="6.5" stroke-linecap="round">` +
  `<path d="M 36 29 L 57 23"/><path d="M 27 44 L 73 30"/>` +
  `<path d="M 27 70 L 74 56"/><path d="M 41 78 L 64 71"/>` +
  `</g><path d="M 23 58 L 79 41" fill="none" stroke="#6EEDDE" stroke-linecap="round" stroke-width="8"/>` +
  `</svg>`;

const VECTOR_LOGO_LIGHT_SVG =
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">` +
  `<rect x="2" y="2" width="96" height="96" rx="22" fill="#F5F0E7" stroke="#DACFC2" stroke-width="1.2"/>` +
  `<g fill="none" stroke="#687895" stroke-width="6.5" stroke-linecap="round">` +
  `<path d="M 36 29 L 57 23"/><path d="M 27 44 L 73 30"/>` +
  `<path d="M 27 70 L 74 56"/><path d="M 41 78 L 64 71"/>` +
  `</g><path d="M 23 58 L 79 41" fill="none" stroke="#214FCB" stroke-linecap="round" stroke-width="8"/>` +
  `</svg>`;

const EXACT_ZH_DICT: Record<string, string> = {
  // Top-level & sub-nav
  Projects: '项目列表',
  Project: '项目',
  Tracing: '链路追踪',
  Spans: '调用节点',
  Traces: '完整链路',
  Sessions: '会话记录',
  Metrics: '指标统计',
  Config: '配置',
  Dashboards: '指标大盘',
  Dashboard: '指标大盘',
  'Datasets & Experiments': '评测集与实验',
  Datasets: '评测数据集',
  Dataset: '评测数据集',
  Experiments: '对比实验',
  Experiment: '对比实验',
  Evaluators: '评测器',
  Evaluator: '评测器',
  'Built-in': '内置',
  'Built-in Evaluators': '内置评测器',
  'LLM Evaluators': '模型评测器',
  'Code Evaluators': '代码评测器',
  'Evaluators score playground experiment task outputs using dataset examples as context':
    '评测器使用评测集中的样本作为上下文，对实验输出评分。',
  'Get started with your first evaluator by creating a dataset and adding evaluators to it.':
    '先打开一个评测集，再进入该评测集的「评测器」选项卡添加模型或规则评测器。',
  Custom: '自定义',
  // Overview & metrics
  Traffic: '调用流量',
  'Spans by status': '节点状态分布',
  'Project Info': '项目信息',
  Stats: '核心统计',
  'Total Traces': '总链路数',
  'Total Spans': '总节点数',
  'Total Cost': '总费用',
  'Total Tokens': '总 Token',
  'Latency P50': 'P50 延迟',
  'Latency P99': 'P99 延迟',
  'Latency P95': 'P95 延迟',
  'Span Annotations': '评测打分汇总',
  'Trace Annotations': '链路打分汇总',
  'Error Rate': '错误率',
  'Error Count': '报错次数',
  'Token Usage': 'Token 用量',
  'Traces Over Time': '链路趋势',
  'Trace Count': '链路数',
  'Annotation Scores': '评测得分趋势',
  Cost: '调用费用',
  // Toolbars & buttons
  Charts: '图表',
  Columns: '列设置',
  Search: '搜索',
  Filter: '筛选',
  Refresh: '刷新',
  Export: '导出',
  Delete: '删除',
  Save: '保存',
  Cancel: '取消',
  Create: '创建',
  Edit: '编辑',
  Clear: '清空',
  Close: '关闭',
  Copy: '复制',
  Run: '运行',
  'New Project': '新建项目',
  'New Dataset': '新建评测集',
  'Create Dataset': '创建评测集',
  'New Dashboard': '新建大盘',
  'New Evaluator': '新建评测器',
  'Create Evaluator': '新建评测器',
  'Add Dataset': '添加评测集',
  'Upload Dataset': '上传评测集',
  'Empty Dataset': '空评测集',
  'Run Experiment': '运行实验',
  'Compare Experiments': '对比实验',
  // Time ranges & calendar popover
  'Last 15 Min': '近 15 分钟',
  'Last 15 Minutes': '近 15 分钟',
  'Last Hour': '近 1 小时',
  'Last 6 Hours': '近 6 小时',
  'Last 12 Hours': '近 12 小时',
  'Last 24 Hours': '近 24 小时',
  'Last Day': '近 1 天',
  'Last 7 Days': '近 7 天',
  'Last 30 Days': '近 30 天',
  'Last Month': '近 30 天',
  'Last 90 Days': '近 90 天',
  'All Time': '全部时间',
  'Pick from a calendar': '自定义日期范围',
  Relative: '相对时间',
  // Table headers & details
  Name: '名称',
  name: '名称',
  Status: '状态',
  status: '状态',
  Kind: '类型',
  kind: '类型',
  Input: '输入',
  input: '输入',
  Output: '输出',
  output: '输出',
  Latency: '耗时',
  latency: '耗时',
  Tokens: 'Token 消耗',
  'Total tokens': 'Token 消耗',
  'Start Time': '开始时间',
  'End Time': '结束时间',
  'Created At': '创建时间',
  'created at': '创建时间',
  'Created By': '创建人',
  'created by': '创建人',
  'Updated At': '更新时间',
  'Last Updated': '最后更新',
  'last updated': '最后更新',
  'Last Updated By': '更新人',
  'last updated by': '更新人',
  'Last updated': '最近更新于',
  Description: '描述',
  description: '描述',
  Labels: '标签',
  labels: '标签',
  Examples: '样本数',
  examples: '样本数',
  experiments: '实验数',
  evaluators: '评测器',
  metadata: '元数据',
  Playground: '调试台',
  'Dataset Name': '评测集名称',
  Splits: '分组',
  Versions: '版本',
  Version: '版本',
  'Total Runs': '实验次数',
  'Last Run': '最近运行',
  Template: '评分模板',
  Model: '模型',
  model: '模型',
  'Optimization Direction': '优化方向',
  Maximize: '越高越好',
  Minimize: '越低越好',
  Metadata: '元数据',
  Attributes: '属性明细',
  Annotations: '评测标注',
  Events: '事件',
  Info: '详情',
  Summary: '摘要',
  Details: '明细',
  Feedback: '反馈',
  Score: '得分',
  Label: '标签',
  Explanation: '归因说明',
  // Dashboards, Evaluators & Empty states
  'Select project': '选择项目',
  'No project selected': '未选择项目',
  'Select a project above to view its dashboard.': '请在上方选择一个项目以查看指标大盘。',
  'Select a project to view its dashboards.': '请选择一个项目以查看指标大盘。',
  'No traces uploaded yet.': '暂无链路数据',
  'No Data': '暂无数据',
  'No spans found': '暂无调用节点记录',
  'No traces found': '暂无链路记录',
  'No sessions found': '暂无会话记录',
  'No datasets': '暂无评测集',
  'No datasets found': '暂无评测集',
  'No dashboards': '暂无指标大盘',
  'No evaluators': '暂无评测器',
  'No evaluators found': '暂无评测器',
  'No experiments': '暂无对比实验',
  'Use AI to assess correctness, relevance, and tone': '使用大模型评估回答准确性、相关性与表达质量',
  'Deterministic checks like exact_match, contains, and regex':
    '基于确定性规则的精准匹配、包含校验与正则检查',
  'View Datasets': '查看评测集',
  'Project evaluators': '项目评测器',
  'Dataset evaluators': '评测集评测器',
  'All evaluators': '全部评测器',
  'Project evaluators across all projects': '所有项目的评测器',
  'Project and dataset evaluators': '项目与评测集评测器',
  'Search evaluators or projects': '搜索评测器或项目',
  'Search evaluators, projects, or datasets': '搜索评测器、项目或评测集',
  'Add evaluators to a project to score its spans, traces, and sessions as they arrive.':
    '在项目中添加评测器，自动为新产生的调用节点、链路和会话评分。',
  'Add evaluators to a project to score live traces, or to a dataset to score experiments.':
    '在项目中添加评测器可对实时链路评分，在评测集中添加评测器可对实验评分。',
  'Add evaluator': '添加评测器',
  'Add Dataset Example': '添加样本',
  'Add Example Manually': '手动添加样本',
  'Add Example': '添加样本',
  'Queue actions': '队列操作',
  'Find critical issues': '填入关键问题排查请求',
  'Filter to errors': '填入筛选错误链路的请求',
  'Search this project': '填入项目搜索模板',
  'In queue': '排队中',
  'Added per hour': '每小时新增',
  'Completed per hour': '每小时完成',
  'Net per hour': '每小时净增',
  'Oldest wait': '最长等待时间',
  'Evaluation cost': '评测成本',
  'Added vs completed': '新增与完成任务量',
  'Queue size': '队列长度',
  'Lag p95 by project': '各项目排队延迟 P95',
  'No evaluations in this time range': '当前时段暂无评测',
  'Nothing in queue in this time range': '当前时段暂无排队任务',
  'No completed evaluations in this time range': '当前时段暂无已完成评测',
  Documentation: '使用文档',
  'New Chat': '新建对话',
  'New chat': '新建对话',
  'Chat History': '历史对话',
  History: '历史记录',
  'Manual Approval': '手动确认',
  'Auto Approve': '自动批准',
  'Edit Approvals': '变更权限',
  'VectorRAG 助手 asks before applying edits': '执行变更前先向你确认',
  'Edits are applied without asking': '自动执行变更，无需逐条确认',
  'Send a message': '发送消息',
  'Meet VectorRAG 助手, your VectorRAG assistant': 'VectorRAG 评测助手',
  'Meet PXI, your Phoenix assistant': 'VectorRAG 评测助手',
  'Ask questions about VectorRAG, get help with tracing, datasets, evaluations, and more.':
    '做你所想　如你所愿',
  'Ask questions about Phoenix, get help with tracing, datasets, evaluations, and more.':
    '做你所想　如你所愿',
  // Model Picker Menu localization
  Current: '当前模型',
  Recent: '最近使用',
  Recommended: '推荐模型',
  'No models match': '未找到匹配模型',
  'Choose a provider': '选择模型厂商',
  'Add key': '去配置',
  Unavailable: '不可用',
  'Select model': '选择模型',
  Models: '模型列表',
  // Native Phoenix /settings/agents 5 tabs (General / Tools / Permissions / Tracing & privacy / Chats & data)
  General: '常规',
  Tools: '工具',
  Permissions: '权限',
  'Tracing & privacy': '追踪与隐私',
  'Chats & data': '会话与数据',
  'Assistant settings': '评测助手设置',
  'Configure Phoenix Intelligence and personal assistant preferences.':
    '管理评测助手的常规、工具、权限、追踪与会话数据。',
  'Configure VectorRAG Intelligence and personal assistant preferences.':
    '管理评测助手的常规、工具、权限、追踪与会话数据。',
  'Default Model': '默认模型',
  'Assistant Enabled': '启用评测助手',
  'Enable Assistant': '启用评测助手',
  'Tool Approval': '工具审批策略',
  'Session Retention': '会话保留周期',
  'Trace Recording': '链路追踪记录',
  'Save session traces': '保存助手会话追踪',
  'Attach your email to session traces': '会话追踪关联账户信息',
  'Turn on temporary chat': '开启临时会话',
  'Turn off temporary chat': '关闭临时会话',
  'Temporary chat': '临时会话',
  'Switch assistant to floating panel': '切换为悬浮窗口',
  'Pin assistant to side': '固定到右侧边栏',
  'Close assistant': '关闭评测助手',
  'Edit session title': '编辑会话标题',
  'Delete session': '删除会话',
  'No sessions yet': '暂无历史会话',
  // Native /settings/agents 5 tabs — complete Chinese localization
  system: '系统',
  System: '系统',
  personal: '个人',
  days: '天',
  chats: '条会话',
  Remove: '移除',
  Replace: '替换',
  Overview: '概览',
  Assistant: '评测助手',
  'Where and how the assistant appears in this browser.':
    '控制评测助手在当前浏览器中的展示与默认行为。',
  'Use assistant': '启用评测助手',
  'Shows the assistant in this browser.': '在当前浏览器中显示评测助手。',
  'The default model for new chats. Providers and credentials are managed in AI Providers.':
    '在助手输入框下方选择已配置的模型，模型和密钥在「设置 → 模型」中统一管理。',
  'This model has not been verified with the assistant and may fail or behave poorly.':
    '该模型尚未经过评测助手专项验证，部分复杂工具调用可能不稳定。',
  'Floating assistant button': '悬浮助手按钮',
  'Shows the assistant as a draggable floating button instead of pinning it to the top navigation bar.':
    '将评测助手显示为可拖拽悬浮按钮，而非固定在顶栏右侧。',
  'Start new chats as temporary': '新建对话默认启用临时模式',
  'New chats default to temporary mode and are not saved to your history. You can still toggle each chat before sending its first message.':
    '新会话默认不写入历史记录；发送首条消息前仍可随时手动切换。',
  'Personal settings apply only to this browser.': '个人设置仅对当前浏览器生效。',
  'System settings control which options are available.': '部分开关受系统级策略统一管控。',
  'Settings marked': '标有',
  'apply to everyone using this VectorRAG instance and can be changed only by admins.':
    '的配置对所有成员生效，仅管理员可修改。',
  'apply to everyone using this Phoenix instance and can be changed only by admins.':
    '的配置对所有成员生效，仅管理员可修改。',
  'Disabled by system settings. You can enable it for all users under the Permissions tab.':
    '已由系统设置禁用，可在「权限」标签中为全体成员开启。',
  'GitHub tools off': 'GitHub 工具已关闭',
  'GitHub token saved': 'GitHub 令牌已保存',
  'No GitHub token': '未配置 GitHub 令牌',
  Access: '访问控制',
  'Assistant access': '评测助手开关',
  'Who can use the assistant on this VectorRAG instance.':
    '控制哪些成员可在当前 VectorRAG 实例中使用评测助手。',
  'Who can use the assistant on this Phoenix instance.':
    '控制哪些成员可在当前 VectorRAG 实例中使用评测助手。',
  'Controls whether users can open the assistant. When off, the assistant is hidden for everyone and personal settings are unavailable.':
    '控制是否开放评测助手入口；关闭后所有成员均隐藏助手入口。',
  'Edit approvals': '变更审批策略',
  'How the assistant applies edits to prompts, datasets, annotations, and other VectorRAG resources. You can also change this from the chat prompt input (Ctrl+T).':
    '控制评测助手修改提示词、评测集、标注等资源时的确认方式，也可在对话输入框按 Ctrl+T 快速切换。',
  'How the assistant applies edits to prompts, datasets, annotations, and other Phoenix resources. You can also change this from the chat prompt input (Ctrl+T).':
    '控制评测助手修改提示词、评测集、标注等资源时的确认方式，也可在对话输入框按 Ctrl+T 快速切换。',
  'VectorRAG 助手 asks before applying edits. Each proposed change is shown as a diff you can accept or reject.':
    '每次修改前都会弹窗展示差异对比（Diff），由你决定接受或拒绝。',
  'PXI asks before applying edits. Each proposed change is shown as a diff you can accept or reject.':
    '每次修改前都会弹窗展示差异对比（Diff），由你决定接受或拒绝。',
  'Edits are applied without asking. Changes are still visible in the chat and can be rewound.':
    '直接应用变更无需逐次确认，所有改动仍会在对话中展示且支持回退。',
  'Bypass Approval': '自动放行',
  Capabilities: '扩展能力',
  'What the assistant is allowed to do while working on your behalf.':
    '控制评测助手在协助分析时可调用的工具范围。',
  'Web search': '联网检索',
  Subagents: '子智能体委派',
  Connections: '外部连接',
  'Credentials the assistant uses to act on external services as you.':
    '评测助手访问外部服务时使用的授权凭证。',
  'GitHub tools': 'GitHub 工具',
  'Lets the assistant search and file GitHub issues. Users authenticate with their own personal access token, with an optional shared workspace token as a fallback.':
    '允许助手检索与提交 GitHub Issue，支持个人令牌或工作区共享令牌。',
  'Workspace token': '工作区共享令牌',
  'Replace workspace token': '替换工作区令牌',
  'Trace saving': '链路追踪保存',
  'Traces stored inside this VectorRAG instance.': '保存在当前 VectorRAG 实例中的助手调用记录。',
  'Traces stored inside this Phoenix instance.': '保存在当前 VectorRAG 实例中的助手调用记录。',
  'Allow saving traces': '允许保存追踪记录',
  'Allows users to store assistant session traces in this VectorRAG instance.':
    '允许成员将评测助手的会话链路保存到本实例中。',
  'Allows users to store assistant session traces in this Phoenix instance.':
    '允许成员将评测助手的会话链路保存到本实例中。',
  'Trace export': '远程追踪导出',
  'Traces sent to the remote collector configured for this deployment.':
    '将追踪数据发送至已配置的远程采集器。',
  'Allow exporting traces': '允许远程导出追踪',
  'Allows users to export assistant session traces to the configured remote collector.':
    '允许成员将评测助手会话追踪导出到远程采集器。',
  Attribution: '用户归属标记',
  'How recorded traces are tied back to you.': '控制追踪记录与当前账户的关联方式。',
  'Session traces are unredacted and include prompts, replies, tool calls, tool results, and any VectorRAG data the assistant read.':
    '会话追踪包含完整提示词、回复、工具调用与读取的数据，请按合规要求开启。',
  'Session traces are unredacted and include prompts, replies, tool calls, tool results, and any Phoenix data the assistant read.':
    '会话追踪包含完整提示词、回复、工具调用与读取的数据，请按合规要求开启。',
  Retention: '会话保留策略',
  "Applies to every user's saved chats on this VectorRAG instance.":
    '对当前 VectorRAG 实例中所有成员的已保存会话生效。',
  "Applies to every user's saved chats on this Phoenix instance.":
    '对当前 VectorRAG 实例中所有成员的已保存会话生效。',
  'Delete idle chats': '自动清理闲置会话',
  "Deletes each user's saved chats after the specified number of days without activity.":
    '超过指定天数的不活跃会话将被自动清理。',
  'Limit saved chats per user': '限制单用户最大会话数',
  "Keeps each user's saved chats under the specified limit; the least recently used chats are deleted on an hourly cadence.":
    '超过上限后按小时自动清理最久未使用的历史会话。',
  'Saved chats': '已保存会话',
  'Before you use the assistant': '使用评测助手前请确认',
  Acknowledge: '确认并开始使用',
  'Disabled by system settings.': '已由系统设置统一管控。',
  'These settings apply only to this browser.': '以下偏好仅对当前浏览器生效。',
  'The assistant can make mistakes, so use it with care. Review how your session traces are handled below — you can change these settings anytime.':
    '评测助手回复可能存在偏差，请结合真实指标核对。以下为当前会话追踪说明，你可随时在设置中修改。',
  'Stores full, unredacted traces in the assistant_agent project, visible to anyone with access to that project.':
    '将完整调用过程记录到 assistant_agent 项目，供有权限成员审计排查。',
  'Tags session traces with your VectorRAG account email so sessions can be filtered by user. Applies only when you are signed in and trace saving or export is on.':
    '开启追踪保存或导出时，为会话打上当前账户标识，便于按成员筛选。',
  'Tags session traces with your Phoenix account email so sessions can be filtered by user. Applies only when you are signed in and trace saving or export is on.':
    '开启追踪保存或导出时，为会话打上当前账户标识，便于按成员筛选。',
  // Branding
  PHOENIX: 'VectorRAG',
  Phoenix: 'VectorRAG',
  'Arize Phoenix': 'VectorRAG',
  'Ask PXI': 'VectorRAG 助手',
  PXI: 'VectorRAG 助手',
};

const PLACEHOLDER_ZH_DICT: Record<string, string> = {
  'Search projects by name': '按名称搜索项目',
  'Search datasets by name': '按名称搜索评测集',
  'Search datasets': '搜索评测集',
  'Search evaluators': '搜索评测器',
  'Search dashboards': '搜索指标大盘',
  'Send a message': '输入评测问题，或让助手分析当前链路…',
  'Ask anything...': '输入评测问题，或让助手分析当前链路…',
  'Ask a question...': '输入评测问题，或让助手分析当前链路…',
  'Type a message...': '输入评测问题…',
  'Search models...': '搜索模型…',
  'Search models': '搜索模型…',
  'Filter models...': '搜索模型…',
  'Search, or type any model name': '搜索或输入任意模型名称…',
};

const ARIA_LABEL_ZH_DICT: Record<string, string> = {
  'New chat': '新建对话',
  'Assistant settings': '助手设置',
  'Switch assistant to floating panel': '切换为悬浮窗口',
  'Pin assistant to side': '固定到右侧边栏',
  'Close assistant': '关闭评测助手',
  'Edit session title': '编辑会话标题',
  Sessions: '历史会话',
  'Grid view': '卡片视图',
  'Table view': '列表视图',
  'Search the web': '联网搜索',
  'Web search': '联网搜索',
};

function readParentThemeTokens(isDark: boolean) {
  const rootStyle = window.getComputedStyle(document.documentElement);
  const pick = (name: string, fallback: string) => {
    const raw = rootStyle.getPropertyValue(name).trim();
    if (!raw) return fallback;
    if (/^\d+\s+\d+\s+\d+$/.test(raw)) {
      return `rgb(${raw})`;
    }
    return raw;
  };

  if (isDark) {
    return {
      canvas: pick('--surface-canvas', '#111214'),
      primary: pick('--surface-primary', '#17181b'),
      secondary: pick('--surface-secondary', '#1e2024'),
      hover: pick('--surface-hover', '#26292f'),
      border: pick('--border-light', 'rgba(255, 255, 255, 0.08)'),
      borderMed: pick('--border-medium', 'rgba(255, 255, 255, 0.14)'),
      textPrimary: pick('--text-primary', '#f4f4f5'),
      textSecondary: pick('--text-secondary', '#a1a1aa'),
      accent: '#6EEDDE',
    };
  }

  return {
    canvas: pick('--surface-canvas', '#f8fafc'),
    primary: pick('--surface-primary', '#ffffff'),
    secondary: pick('--surface-secondary', '#f1f5f9'),
    hover: pick('--surface-hover', '#e2e8f0'),
    border: pick('--border-light', 'rgba(15, 23, 42, 0.09)'),
    borderMed: pick('--border-medium', 'rgba(15, 23, 42, 0.16)'),
    textPrimary: pick('--text-primary', '#0f172a'),
    textSecondary: pick('--text-secondary', '#475569'),
    accent: '#0d9488',
  };
}

export function buildPhoenixUnifiedCss(
  isDark: boolean,
  options?: { settingsEmbedMode?: boolean },
): string {
  const t = readParentThemeTokens(isDark);
  const logoDataUri = `data:image/svg+xml,${encodeURIComponent(
    isDark ? VECTOR_LOGO_DARK_SVG : VECTOR_LOGO_LIGHT_SVG,
  )}`;

  const settingsEmbedRules = options?.settingsEmbedMode
    ? `
/* === Seamless borderless embedding inside main Settings -> Eval Assistant modal === */
:root,
html,
body,
#root,
[data-testid="application-viewport"],
[data-testid="content"] {
  background-color: ${t.primary} !important;
  --px-background-color: ${t.primary} !important;
  --ac-global-color-grey-50: ${t.primary} !important;
}
[data-testid="application-top-navigation"] {
  display: none !important;
}
[data-testid="application-viewport"] {
  grid-template-rows: 0px minmax(0, 1fr) !important;
  min-width: 0 !important;
}
[data-has-pinned-rail="true"] {
  min-width: 0 !important;
}
[data-has-pinned-rail="true"] [role="separator"],
[data-has-pinned-rail="true"] [role="complementary"],
[data-has-pinned-rail="true"] [data-panel]:not(:first-child) {
  display: none !important;
  flex: 0 0 0px !important;
  width: 0 !important;
  min-width: 0 !important;
}
[data-has-pinned-rail="true"] [data-panel]:first-child {
  flex: 1 1 100% !important;
  width: 100% !important;
  max-width: 100% !important;
}
/* Hide Phoenix's outer 11-tab Settings bar; keep ONLY the 5 inner Assistant Settings tabs! */
[role="tablist"][aria-label="Settings"] {
  display: none !important;
}
[data-testid="content"] .tabs__pane-container > div[role="tabpanel"] {
  padding: 4px 6px 20px !important;
}
/* Hide duplicate H2 "Assistant settings" row (including orphan info icon) since main Settings section already titles it */
[data-testid="content"] div:has(> h2):first-child,
[data-testid="content"] h2:first-of-type {
  display: none !important;
}
`
    : '';

  return `
/* === 1. Remove Phoenix native left sidebar & native Ask PXI trigger === */
[data-testid="application-side-navigation"] {
  display: none !important;
  width: 0 !important;
  min-width: 0 !important;
  overflow: hidden !important;
}

[data-testid="application-viewport"] {
  grid-template-columns: 0px minmax(0, 1fr) !important;
  background-color: ${t.canvas} !important;
}

[data-testid="application-viewport"][data-vector-topnav="hidden"],
[data-testid="application-viewport"][data-vector-topnav="tablist"],
[data-testid="application-viewport"][data-vector-topnav="projects-toolbar"] {
  grid-template-rows: 0px minmax(0, 1fr) !important;
}

[data-testid="application-top-navigation-page-controls"] > button:first-child {
  display: none !important;
}

.top-navbar__assistant-control {
  position: fixed !important;
  width: 1px !important;
  height: 1px !important;
  overflow: hidden !important;
  opacity: 0 !important;
  pointer-events: none !important;
}

/* === 2. Replace Phoenix PXI brand glyph with Vector Logo === */
.pxi-animated-glyph {
  width: 22px !important;
  height: 22px !important;
  border-radius: 6px !important;
  background-image: url("${logoDataUri}") !important;
  background-size: contain !important;
  background-repeat: no-repeat !important;
  background-position: center !important;
}

.pxi-animated-glyph__mark {
  display: none !important;
}

/* === 2a. Unify Right-Side Evaluation Assistant Panel with Main Vector UI === */
.chat__input button[aria-label^="Model:"],
.chat__input button[data-vector-orig-aria="Select model"],
section[aria-label$=" credentials"],
[data-testid="content"] [role="tabpanel"] button[aria-label^="Model:"] {
  display: none !important;
}

[role="complementary"] {
  background-color: ${t.canvas} !important;
}

.agent-chat-panel__header {
  background-color: ${t.canvas} !important;
  border-bottom: 1px solid ${t.border} !important;
  padding: 10px 14px !important;
}

.agent-chat-panel__header button,
.agent-chat-panel__header a {
  border-radius: 8px !important;
}

/* Empty Hero: match main Landing screen (crisp Vector logo on top, ZERO blue glow, title + motto) */
.chat__empty-hero {
  display: flex !important;
  flex-direction: column !important;
  align-items: center !important;
  justify-content: center !important;
  padding-top: 56px !important;
  gap: 0 !important;
}

.chat__empty-glyph {
  position: static !important;
  transform: none !important;
  width: 48px !important;
  height: 48px !important;
  min-width: 48px !important;
  min-height: 48px !important;
  margin: 0 auto 14px !important;
  border-radius: 13px !important;
  background-image: url("${logoDataUri}") !important;
  background-size: contain !important;
  background-repeat: no-repeat !important;
  background-position: center !important;
  filter: none !important;
  box-shadow: none !important;
}

.chat__empty-glyph > * {
  display: none !important;
}

.chat__empty-copy {
  position: static !important;
  transform: none !important;
  margin-top: 0 !important;
  display: flex !important;
  flex-direction: column !important;
  align-items: center !important;
  gap: 6px !important;
}

.chat__empty-title {
  font-size: 17px !important;
  font-weight: 600 !important;
  color: ${t.textPrimary} !important;
  letter-spacing: 0.01em !important;
  margin: 0 !important;
}

.chat__empty-subtext {
  font-size: 13px !important;
  color: ${t.textSecondary} !important;
  opacity: 0.82 !important;
  margin: 0 !important;
  letter-spacing: 0.04em !important;
}

/* Composer Card: match main chat rounded-2xl dark surface & clean send button */
.chat__input {
  padding: 0 14px 12px !important;
  background: transparent !important;
}

.chat__input > div:first-child,
.chat__input form {
  border-radius: 18px !important;
  background-color: ${t.primary} !important;
  border: 1px solid ${t.borderMed} !important;
  box-shadow: 0 6px 24px rgba(0, 0, 0, 0.22) !important;
  transition: border-color 150ms ease !important;
}

.chat__input > div:first-child:focus-within,
.chat__input form:focus-within {
  border-color: rgba(110, 237, 222, 0.45) !important;
}

/* Circular clean send button */
.chat__input button[type="submit"],
.chat__input button[aria-label*="Send"],
.chat__input button[aria-label*="发送"] {
  border-radius: 9999px !important;
  width: 30px !important;
  height: 30px !important;
}


/* Unified Dark Popover for Model Picker & Menus */
.react-aria-Popover {
  border-radius: 14px !important;
  background-color: ${t.primary} !important;
  border: 1px solid ${t.borderMed} !important;
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.48) !important;
  overflow: hidden !important;
}

.react-aria-Popover [role="menuitem"] {
  border-radius: 8px !important;
  margin: 1px 4px !important;
}

.react-aria-Popover [role="menuitem"][data-focused="true"],
.react-aria-Popover [role="menuitem"]:hover {
  background-color: ${t.hover} !important;
}

.chat__input-meta {
  padding: 6px 4px 0 !important;
  font-size: 11px !important;
  color: ${t.textSecondary} !important;
}

/* === 2b. Make right-side Assistant Panel drag-resize handle clearly grabbable & responsive === */
[data-has-pinned-rail="true"] [role="separator"],
[data-panel-group-direction="horizontal"] > [role="separator"],
[data-separator] {
  width: 6px !important;
  min-width: 6px !important;
  cursor: col-resize !important;
  background-color: transparent !important;
  position: relative !important;
  z-index: 40 !important;
  transition: background-color 150ms ease !important;
}

[data-has-pinned-rail="true"] [role="separator"]::after,
[data-panel-group-direction="horizontal"] > [role="separator"]::after,
[data-separator]::after {
  content: "" !important;
  position: absolute !important;
  top: 0 !important;
  bottom: 0 !important;
  left: 2px !important;
  width: 2px !important;
  background-color: ${t.border} !important;
  transition: background-color 150ms ease !important;
}

[data-has-pinned-rail="true"] [role="separator"]:hover::after,
[data-has-pinned-rail="true"] [role="separator"][data-resize-handle-active]::after,
[data-panel-group-direction="horizontal"] > [role="separator"]:hover::after,
[data-separator]:hover::after {
  background-color: ${t.accent} !important;
}

${settingsEmbedRules}

/* === 3. Smart docking for Phoenix inner top bar === */
[data-testid="application-top-navigation"][data-vector-dock="hidden"] {
  display: none !important;
}

[data-testid="application-top-navigation"][data-vector-dock="tablist"] {
  position: absolute !important;
  top: 4px !important;
  right: 16px !important;
  left: auto !important;
  z-index: 25 !important;
  width: auto !important;
  height: 36px !important;
  min-height: 0 !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  pointer-events: none !important;
  display: flex !important;
  align-items: center !important;
}

[data-testid="application-top-navigation"][data-vector-dock="tablist"] nav.top-navbar {
  height: 36px !important;
  min-height: 0 !important;
  padding: 0 !important;
  border: none !important;
  background: transparent !important;
  width: auto !important;
}

[data-testid="application-top-navigation"][data-vector-dock="tablist"] ol,
[data-testid="application-top-navigation"][data-vector-dock="tablist"] ul {
  display: none !important;
}

[data-testid="application-top-navigation"][data-vector-dock="tablist"] [data-testid="top-nav-actions"],
[data-testid="application-top-navigation"][data-vector-dock="tablist"] [data-testid="top-nav-actions"] * {
  pointer-events: auto !important;
}

[data-testid="application-viewport"][data-vector-topnav="tablist"] [data-testid="content"] .tabs > div[role="tablist"] {
  padding-right: var(--vector-tablist-dock-width, 380px) !important;
  min-height: 44px !important;
  align-items: center !important;
}

[data-testid="application-top-navigation"][data-vector-dock="projects-toolbar"] {
  position: absolute !important;
  top: var(--vector-dock-top, 16px) !important;
  right: 16px !important;
  left: auto !important;
  z-index: 25 !important;
  width: auto !important;
  height: 38px !important;
  min-height: 0 !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  pointer-events: none !important;
  display: flex !important;
  align-items: center !important;
}

[data-testid="application-top-navigation"][data-vector-dock="projects-toolbar"] nav.top-navbar {
  height: 38px !important;
  min-height: 0 !important;
  padding: 0 !important;
  border: none !important;
  background: transparent !important;
  width: auto !important;
}

[data-testid="application-top-navigation"][data-vector-dock="projects-toolbar"] ol,
[data-testid="application-top-navigation"][data-vector-dock="projects-toolbar"] ul {
  display: none !important;
}

[data-testid="application-top-navigation"][data-vector-dock="projects-toolbar"] [data-testid="top-nav-actions"],
[data-testid="application-top-navigation"][data-vector-dock="projects-toolbar"] [data-testid="top-nav-actions"] * {
  pointer-events: auto !important;
}

[data-vector-projects-toolbar-row="true"] {
  padding-right: var(--vector-dock-width, 208px) !important;
  box-sizing: border-box !important;
}

[data-testid="application-top-navigation"][data-vector-dock="inline"] {
  background-color: ${t.canvas} !important;
  border-bottom: 1px solid ${t.border} !important;
}

[data-testid="application-top-navigation"][data-vector-dock="inline"] ol > li:first-child,
[data-testid="application-top-navigation"][data-vector-dock="inline"] ul > li:first-child {
  display: none !important;
}

/* === 4. Unify colors & typography with Vector design system === */
:root,
html,
body,
[data-theme="dark"],
[data-theme="light"] {
  --ac-global-color-grey-50: ${t.canvas} !important;
  --ac-global-color-grey-75: ${t.primary} !important;
  --ac-global-color-grey-100: ${t.primary} !important;
  --ac-global-color-grey-200: ${t.secondary} !important;
  --ac-global-color-grey-300: ${t.hover} !important;
  --ac-global-color-primary: ${t.accent} !important;
  --ac-global-border-color-default: ${t.border} !important;
  --ac-global-border-color-dark: ${t.borderMed} !important;
  --px-background-color: ${t.canvas} !important;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif !important;
}

html,
body,
#root,
[data-testid="content"] {
  background-color: ${t.canvas} !important;
  color: ${t.textPrimary} !important;
}

[role="tab"][aria-selected="true"]::after,
[role="tab"][data-selected="true"]::after {
  background-color: ${t.accent} !important;
}

[role="tab"][aria-selected="true"],
[role="tab"][data-selected="true"] {
  color: ${t.textPrimary} !important;
}

::-webkit-scrollbar {
  width: 6px;
  height: 6px;
}
::-webkit-scrollbar-track {
  background: transparent;
}
::-webkit-scrollbar-thumb {
  background: ${t.borderMed};
  border-radius: 999px;
}
`;
}

function translateTextValue(original: string, isZh: boolean): string {
  const rawCollapsed = original.trim().replace(/\s+/g, ' ');
  if (/^Meet[\s\S]+your[\s\S]+assistant$/i.test(rawCollapsed)) {
    return isZh ? 'VectorRAG 评测助手' : 'VectorRAG Eval Assistant';
  }
  if (/^Ask questions about[\s\S]+get help with[\s\S]+tracing/i.test(rawCollapsed)) {
    return isZh ? '做你所想　如你所愿' : 'Build as you imagine · Achieve as you wish';
  }

  let value = original
    .replace(/\bArize Phoenix\b/gi, 'VectorRAG')
    .replace(/\bPHOENIX\b/g, 'VectorRAG')
    .replace(/\bPhoenix\b/g, 'VectorRAG')
    .replace(/\bAsk PXI\b/gi, isZh ? 'VectorRAG 助手' : 'VectorRAG Assistant')
    .replace(/\bPXI\b/g, isZh ? 'VectorRAG 助手' : 'VectorRAG Assistant');

  if (!isZh) return value;

  const trimmed = value.trim();
  if (!trimmed) return value;
  // Normalize embedded newlines & repeated spaces (e.g. Phoenix's "get help with \n tracing, datasets...")
  const collapsed = trimmed.replace(/\s+/g, ' ');

  if (EXACT_ZH_DICT[trimmed]) {
    return value.replace(trimmed, EXACT_ZH_DICT[trimmed]);
  }
  if (EXACT_ZH_DICT[collapsed]) {
    return EXACT_ZH_DICT[collapsed];
  }
  const evaluatorTab = /^(Project evaluators|Dataset evaluators|All evaluators) (\([\d,]+\))$/.exec(
    collapsed,
  );
  if (evaluatorTab) {
    return `${EXACT_ZH_DICT[evaluatorTab[1]]} ${evaluatorTab[2]}`;
  }
  if (/^Last (\d+) Days$/i.test(trimmed)) {
    return value.replace(trimmed, trimmed.replace(/^Last (\d+) Days$/i, '近 $1 天'));
  }
  if (/^Last (\d+) Hours$/i.test(trimmed)) {
    return value.replace(trimmed, trimmed.replace(/^Last (\d+) Hours$/i, '近 $1 小时'));
  }
  if (/^Last (\d+) Min(?:utes)?$/i.test(trimmed)) {
    return value.replace(trimmed, trimmed.replace(/^Last (\d+) Min(?:utes)?$/i, '近 $1 分钟'));
  }
  if (/^Last updated less than a minute ago$/i.test(trimmed)) {
    return value.replace(trimmed, '刚刚更新');
  }
  if (/^Last updated (?:about )?(\d+) minutes? ago$/i.test(trimmed)) {
    return value.replace(
      trimmed,
      trimmed.replace(/^Last updated (?:about )?(\d+) minutes? ago$/i, '最近更新于 $1 分钟前'),
    );
  }
  if (/^Last updated (?:about )?(\d+) hours? ago$/i.test(trimmed)) {
    return value.replace(
      trimmed,
      trimmed.replace(/^Last updated (?:about )?(\d+) hours? ago$/i, '最近更新于约 $1 小时前'),
    );
  }
  if (/^Last updated (?:about )?(\d+) days? ago$/i.test(trimmed)) {
    return value.replace(
      trimmed,
      trimmed.replace(/^Last updated (?:about )?(\d+) days? ago$/i, '最近更新于 $1 天前'),
    );
  }
  if (/^less than a minute ago$/i.test(trimmed)) {
    return value.replace(trimmed, '刚刚');
  }
  if (/^(?:about )?(\d+) minutes? ago$/i.test(trimmed)) {
    return value.replace(
      trimmed,
      trimmed.replace(/^(?:about )?(\d+) minutes? ago$/i, '约 $1 分钟前'),
    );
  }
  if (/^(?:about )?(\d+) hours? ago$/i.test(trimmed)) {
    return value.replace(
      trimmed,
      trimmed.replace(/^(?:about )?(\d+) hours? ago$/i, '约 $1 小时前'),
    );
  }
  if (/^(?:about )?(\d+) days? ago$/i.test(trimmed)) {
    return value.replace(trimmed, trimmed.replace(/^(?:about )?(\d+) days? ago$/i, '约 $1 天前'));
  }
  if (/^Automate evaluation of your AI outputs/i.test(trimmed)) {
    return value.replace(trimmed, '通过模型与代码规则自动化评测你的 RAG 与 Agent 输出质量。');
  }
  if (/^([A-Za-z0-9 _-]+)\s+credentials are not configured$/i.test(trimmed)) {
    return value.replace(
      trimmed,
      trimmed.replace(/^([A-Za-z0-9 _-]+)\s+credentials are not configured$/i, '$1 密钥尚未配置'),
    );
  }
  if (/^Add server-side credentials for\s+.+/i.test(trimmed)) {
    return value.replace(trimmed, '请配置 Phoenix 的模型服务凭证，或切换到已配置的模型。');
  }
  if (/^Ask questions about[\s\S]+get help with[\s\S]+tracing/i.test(collapsed)) {
    return '做你所想　如你所愿';
  }
  if (/^Meet[\s\S]+your[\s\S]+assistant$/i.test(collapsed)) {
    return 'VectorRAG 评测助手';
  }
  if (/^Your key is stored locally/i.test(trimmed)) {
    return value.replace(
      trimmed,
      '密钥保存在本地浏览器中并覆盖服务端默认配置；建议在主「设置 → 模型」中统一管理。',
    );
  }
  if (/to use this model, or select a different model below/i.test(trimmed)) {
    return value.replace(trimmed, '请配置 Phoenix 的模型服务凭证，或切换到已配置的模型。');
  }
  if (/^Optional fallback for users without a personal token/i.test(collapsed)) {
    return '为未配置个人令牌的成员提供共享回退凭证（加密存储在服务端，永不回显）。';
  }
  if (/^A workspace token is configured\./i.test(collapsed)) {
    return '已配置工作区共享令牌；粘贴新令牌即可替换，已存密钥不会明文显示。';
  }
  if (/setting gates the personal setting below it/i.test(collapsed)) {
    return '标签代表系统级总开关：系统开关关闭时，下方的个人选项不可用。';
  }
  if (/^Web search (on|off)/i.test(collapsed)) {
    return collapsed
      .replace(/Web search on/gi, '联网检索已开')
      .replace(/Web search off/gi, '联网检索已关')
      .replace(/Subagents on/gi, '子智能体已开')
      .replace(/Subagents off/gi, '子智能体已关')
      .replace(/GitHub tools off/gi, 'GitHub 工具已关')
      .replace(/GitHub token saved/gi, 'GitHub 令牌已保存')
      .replace(/No GitHub token/gi, '未配 GitHub 令牌');
  }
  if (/^Assistant access (on|off)/i.test(collapsed)) {
    return collapsed
      .replace(/Assistant access on/gi, '助手已启用')
      .replace(/Assistant access off/gi, '助手已禁用')
      .replace(/Edits: manual approval/gi, '变更：手动确认')
      .replace(/Edits: bypass approval/gi, '变更：自动放行');
  }
  if (/^(Saving traces|Local traces|Export|Email|Traces)/i.test(collapsed)) {
    return collapsed
      .replace(/Saving traces on/gi, '追踪保存已开')
      .replace(/Saving traces off/gi, '追踪保存已关')
      .replace(/Email attached to traces/gi, '已关联账户邮箱')
      .replace(/Email not attached to traces/gi, '未关联账户邮箱')
      .replace(/Saving on/gi, '本地保存已开')
      .replace(/Saving off/gi, '本地保存已关')
      .replace(/Export on/gi, '远程导出已开')
      .replace(/Export off/gi, '远程导出已关')
      .replace(/Email on/gi, '关联账户已开')
      .replace(/Email off/gi, '关联账户已关');
  }
  if (/Idle chats deleted after|chat limit per user|No retention limits/i.test(collapsed)) {
    return collapsed
      .replace(/Idle chats deleted after (\d+) days?/gi, '闲置 $1 天后清理')
      .replace(/(\d+)-chat limit per user/gi, '单用户上限 $1 条')
      .replace(/No retention limits/gi, '不限保留周期');
  }
  if (/^Keep forever/i.test(collapsed)) {
    return '永久保留';
  }
  return value;
}

function isSkippableParent(node: Node | null): boolean {
  if (!node || node.nodeType !== Node.ELEMENT_NODE) return false;
  const el = node as HTMLElement;
  const tag = el.tagName;
  if (
    tag === 'SCRIPT' ||
    tag === 'STYLE' ||
    tag === 'CODE' ||
    tag === 'PRE' ||
    tag === 'TEXTAREA' ||
    tag === 'INPUT'
  ) {
    return true;
  }
  if (el.closest('pre, code, .cm-editor, .monaco-editor, [data-vector-model-portal="true"]')) {
    return true;
  }
  return false;
}

export function localizeSubtree(root: Node, isZh: boolean) {
  const processText = (textNode: Text) => {
    if (isSkippableParent(textNode.parentNode)) return;
    const raw = textNode.nodeValue ?? '';
    const trimmed = raw.trim();
    if (!trimmed || trimmed.length > 260) return;

    if (!ORIGINAL_TEXT_MAP.has(textNode)) {
      ORIGINAL_TEXT_MAP.set(textNode, raw);
    }
    const nextVal = translateTextValue(ORIGINAL_TEXT_MAP.get(textNode) ?? raw, isZh);
    if (textNode.nodeValue !== nextVal) {
      textNode.nodeValue = nextVal;
    }
  };

  if (root.nodeType === Node.TEXT_NODE) {
    processText(root as Text);
    return;
  }

  if (root.nodeType !== Node.ELEMENT_NODE) return;
  const doc = root.ownerDocument;
  if (!doc) return;

  const walker = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let current = walker.nextNode();
  while (current) {
    processText(current as Text);
    current = walker.nextNode();
  }

  const rootEl = root as HTMLElement;
  if (!rootEl.querySelectorAll) return;

  // Localize input/textarea placeholders reversibly
  rootEl.querySelectorAll('input[placeholder], textarea[placeholder]').forEach((inp) => {
    const el = inp as HTMLInputElement | HTMLTextAreaElement;
    const orig = el.getAttribute('data-vector-orig-placeholder') ?? el.placeholder;
    if (!el.hasAttribute('data-vector-orig-placeholder')) {
      el.setAttribute('data-vector-orig-placeholder', orig);
    }
    const nextPlaceholder = isZh ? (PLACEHOLDER_ZH_DICT[orig] ?? orig) : orig;
    if (el.placeholder !== nextPlaceholder) {
      el.placeholder = nextPlaceholder;
    }
  });

  // Localize button/link tooltips (aria-label & title) reversibly
  rootEl.querySelectorAll('[aria-label]').forEach((node) => {
    const el = node as HTMLElement;
    const orig = el.getAttribute('data-vector-orig-aria') ?? el.getAttribute('aria-label') ?? '';
    if (!orig) return;
    if (!el.hasAttribute('data-vector-orig-aria')) {
      el.setAttribute('data-vector-orig-aria', orig);
    }
    if (ARIA_LABEL_ZH_DICT[orig]) {
      const nextAria = isZh ? ARIA_LABEL_ZH_DICT[orig] : orig;
      if (el.getAttribute('aria-label') !== nextAria) {
        el.setAttribute('aria-label', nextAria);
      }
      if (el.getAttribute('title') && el.getAttribute('title') !== nextAria) {
        el.setAttribute('title', nextAria);
      }
    }
  });
}

/**
 * Intercepts all clicks targeting Phoenix's native Settings (`/settings/...`, `Assistant settings`)
 * and opens our unified main Settings dialog on the `evalAssistant` tab instead.
 */
export function installPhoenixSettingsInterceptor(
  doc: Document,
  onOpenEvalAssistantSettings: () => void,
) {
  const prev = SETTINGS_INTERCEPTORS.get(doc);
  if (prev) {
    doc.removeEventListener('click', prev, true);
  }

  const handler: EventListener = (event) => {
    const target = event.target as HTMLElement | null;
    if (!target) return;
    const interactive = target.closest('a, button') as HTMLElement | null;
    if (!interactive) return;

    const href = (interactive.getAttribute('href') || '').toLowerCase();
    const origAria = (
      interactive.getAttribute('data-vector-orig-aria') ||
      interactive.getAttribute('aria-label') ||
      ''
    ).toLowerCase();
    const text = (interactive.textContent || '').trim().toLowerCase();

    const isPhoenixSettingsLink =
      href.includes('/settings') ||
      origAria.includes('assistant settings') ||
      origAria.includes('助手设置') ||
      text === 'assistant settings' ||
      text === '助手设置';

    if (isPhoenixSettingsLink) {
      event.preventDefault();
      event.stopPropagation();
      event.stopImmediatePropagation();
      onOpenEvalAssistantSettings();
    }
  };

  doc.addEventListener('click', handler, true);
  SETTINGS_INTERCEPTORS.set(doc, handler);
}

export function syncPhoenixInnerTopbarDocking(doc: Document) {
  const viewport = doc.querySelector('[data-testid="application-viewport"]') as HTMLElement | null;
  const topNav = doc.querySelector(
    '[data-testid="application-top-navigation"]',
  ) as HTMLElement | null;
  const controls = doc.querySelector(
    '[data-testid="application-top-navigation-page-controls"]',
  ) as HTMLElement | null;
  if (!viewport || !topNav || !controls) return;

  const hasProjectTablist = Boolean(
    doc.querySelector('[data-testid="content"] .tabs > div[role="tablist"]'),
  );
  const searchProjectsInput = doc.querySelector(
    'input[aria-label="Search projects by name"]',
  ) as HTMLInputElement | null;
  const actionsSlot = controls.querySelector(
    '[data-testid="top-nav-actions"]',
  ) as HTMLElement | null;
  const hasActions = Boolean(
    (actionsSlot && actionsSlot.childElementCount > 0) ||
      controls.querySelector('[role="combobox"], input, [data-testid*="time"]'),
  );
  const crumbItems = controls.querySelectorAll('ol > li, ul > li');
  const hasSubCrumb = crumbItems.length > 1;

  let mode: 'hidden' | 'tablist' | 'projects-toolbar' | 'inline' = 'hidden';
  if (hasProjectTablist && hasActions) {
    mode = 'tablist';
  } else if (searchProjectsInput && hasActions) {
    mode = 'projects-toolbar';
  } else if (hasSubCrumb || hasActions) {
    mode = 'inline';
  }

  if (topNav.getAttribute('data-vector-dock') !== mode) {
    topNav.setAttribute('data-vector-dock', mode);
  }
  if (viewport.getAttribute('data-vector-topnav') !== mode) {
    viewport.setAttribute('data-vector-topnav', mode);
  }

  const syncMeasuredWidth = () => {
    const actionsEl =
      (controls.querySelector('[data-testid="top-nav-actions"]') as HTMLElement | null) ?? topNav;
    const dockW = Math.ceil(actionsEl.getBoundingClientRect().width);
    if (dockW <= 0) return;

    if (topNav.getAttribute('data-vector-dock') === 'projects-toolbar') {
      const rowEl = doc.querySelector(
        '[data-vector-projects-toolbar-row="true"]',
      ) as HTMLElement | null;
      if (rowEl) {
        rowEl.style.setProperty('--vector-dock-width', `${dockW + 14}px`);
      }
    } else if (topNav.getAttribute('data-vector-dock') === 'tablist') {
      viewport.style.setProperty('--vector-tablist-dock-width', `${dockW + 28}px`);
    }
  };

  if (mode === 'projects-toolbar' && searchProjectsInput) {
    let rowEl: HTMLElement | null = searchProjectsInput.parentElement;
    while (rowEl && rowEl !== doc.body) {
      if (rowEl.querySelector('[role="radiogroup"]')) {
        rowEl.setAttribute('data-vector-projects-toolbar-row', 'true');
        break;
      }
      rowEl = rowEl.parentElement;
    }
    const vpRect = viewport.getBoundingClientRect();
    const rowRect = (rowEl ?? searchProjectsInput).getBoundingClientRect();
    const relTop = Math.max(8, Math.round(rowRect.top - vpRect.top));
    topNav.style.setProperty('--vector-dock-top', `${relTop}px`);
    syncMeasuredWidth();
  } else if (mode === 'tablist') {
    syncMeasuredWidth();
  }

  const RO = doc.defaultView?.ResizeObserver ?? window.ResizeObserver;
  if (RO && !DOCK_RESIZE_OBSERVERS.has(topNav)) {
    const ro = new RO(() => syncMeasuredWidth());
    ro.observe(topNav);
    DOCK_RESIZE_OBSERVERS.set(topNav, ro);
  }
}

const PHOENIX_PREFERENCES_KEY = 'arize-phoenix-preferences';
const PHOENIX_EMBEDDED_ASSISTANT_KEY = 'arize-phoenix-assistant:/phoenix';

/** Set Phoenix's credential-free routing alias before the embedded app reads its preferences. */
export function preparePhoenixAssistantRouting() {
  try {
    const store = JSON.parse(window.localStorage.getItem(PHOENIX_EMBEDDED_ASSISTANT_KEY) || '{}');
    if (
      store.state?.defaultModelConfig?.modelName === 'Vector' &&
      store.state.defaultModelConfig.provider === 'OLLAMA' &&
      !store.state.defaultModelConfig.customProviderId
    ) {
      return;
    }
    window.localStorage.setItem(
      PHOENIX_EMBEDDED_ASSISTANT_KEY,
      JSON.stringify({
        ...store,
        version: 0,
        state: {
          ...store.state,
          defaultModelConfig: { provider: 'OLLAMA', modelName: 'Vector', invocationParameters: {} },
        },
      }),
    );
  } catch {
    // The server still enforces Vector routing when browser storage is unavailable.
  }
}

/** Read Phoenix's browser preference for the shared Vector toolbar button. */
export function isPhoenixAssistantEnabled(): boolean {
  try {
    const preferences = JSON.parse(window.localStorage.getItem(PHOENIX_PREFERENCES_KEY) ?? '{}');
    return preferences.state?.isAssistantAgentEnabled !== false;
  } catch {
    return true;
  }
}

/** Only refresh the dashboard for preferences written by the separate assistant settings iframe. */
export function isPhoenixAssistantSettingsChange(event: StorageEvent): boolean {
  return (
    event.url.startsWith(`${window.location.origin}/phoenix/settings/agents`) &&
    (event.key === PHOENIX_PREFERENCES_KEY ||
      event.key?.startsWith('arize-phoenix-assistant') === true)
  );
}

export function isPhoenixNativeAssistantOpen(doc: Document): boolean {
  const pinnedOpen = doc.querySelector('[data-has-pinned-rail="true"]');
  if (pinnedOpen) return true;
  const btn = doc.querySelector('.top-navbar__assistant-control button');
  if (btn?.getAttribute('aria-expanded') === 'true') return true;
  return false;
}

/** Mount Vector's shared model picker next to the native assistant toolbar controls. */
export function ensurePhoenixAssistantModelHost(doc: Document): HTMLElement | null {
  const modelTrigger = doc.querySelector(
    '.chat__input button[aria-label^="Model:"], .chat__input button[data-vector-orig-aria="Select model"]',
  );
  const toolbar = modelTrigger?.parentElement;
  if (!modelTrigger || !toolbar) return null;
  const existing = toolbar.querySelector<HTMLElement>(':scope > [data-vector-model-portal="true"]');
  if (existing) return existing;

  const host = doc.createElement('span');
  host.dataset.vectorModelPortal = 'true';
  host.style.display = 'inline-flex';
  modelTrigger.after(host);
  return host;
}

export function togglePhoenixNativeAssistant(win: Window, doc: Document): boolean {
  const isMac = /mac/i.test(win.navigator.platform || '');
  const ev = new (win as Window & typeof globalThis).KeyboardEvent('keydown', {
    key: 'i',
    code: 'KeyI',
    ctrlKey: !isMac,
    metaKey: isMac,
    bubbles: true,
    cancelable: true,
  });
  doc.dispatchEvent(ev);

  window.setTimeout(() => {
    const btn = doc.querySelector(
      '.top-navbar__assistant-control button',
    ) as HTMLButtonElement | null;
    if (btn && !isPhoenixNativeAssistantOpen(doc)) {
      btn.click();
    }
  }, 40);

  return true;
}

export function syncAssistantHeroCopy(doc: Document, isZh: boolean) {
  const titleEl = doc.querySelector('.chat__empty-title') as HTMLElement | null;
  const targetTitle = isZh ? 'VectorRAG 评测助手' : 'VectorRAG Eval Assistant';
  if (titleEl && titleEl.textContent !== targetTitle) {
    titleEl.textContent = targetTitle;
  }
  const subEl = doc.querySelector('.chat__empty-subtext') as HTMLElement | null;
  const targetSub = isZh
    ? '选择一条建议填入输入框，编辑后发送。'
    : 'Choose a suggestion to draft a message, then edit and send it.';
  if (subEl && subEl.textContent !== targetSub) {
    subEl.textContent = targetSub;
  }
  const contextLabels = doc.querySelectorAll<HTMLElement>(
    '.chat__input [data-attachment][data-variant="inline"] .attachment-info__label',
  );
  for (const label of contextLabels) {
    if (!/^(Project|项目|当前项目)$/.test(label.textContent?.trim() ?? '')) {
      continue;
    }
    const projectLabel = isZh ? '当前项目' : 'Project';
    if (label.textContent !== projectLabel) {
      label.textContent = projectLabel;
    }
    label.title = isZh
      ? '评测助手会随消息接收当前评测项目的上下文'
      : 'The current evaluation project is included as context with your message';
  }
}

export function applyPhoenixBrandingAndLocale(doc: Document, isZh: boolean) {
  if (doc.title) {
    doc.title = doc.title.replace(/Arize Phoenix|Phoenix/gi, 'VectorRAG');
  }
  if (doc.body) {
    localizeSubtree(doc.body, isZh);
    syncAssistantHeroCopy(doc, isZh);
    syncPhoenixInnerTopbarDocking(doc);
  }
}

export function applyPhoenixTheme(
  doc: Document,
  isDark: boolean,
  options?: { settingsEmbedMode?: boolean },
) {
  try {
    const targetTheme = isDark ? 'dark' : 'light';
    doc.documentElement.setAttribute('data-theme', targetTheme);
    doc.body?.setAttribute('data-theme', targetTheme);
    doc.defaultView?.localStorage?.setItem('arize-phoenix-theme', targetTheme);
  } catch {
    // ignore storage restrictions
  }

  let styleEl = doc.getElementById(STYLE_ELEMENT_ID) as HTMLStyleElement | null;
  if (!styleEl) {
    styleEl = doc.createElement('style');
    styleEl.id = STYLE_ELEMENT_ID;
    doc.head?.appendChild(styleEl);
  }
  const css = buildPhoenixUnifiedCss(isDark, options);
  if (styleEl.textContent !== css) {
    styleEl.textContent = css;
  }
}
