# 历史记录 · 营销与 SEO 专项抽测

本页保留早期样本，最新结果见[全量评估](full.md)。

2026-12-27。在 QueryGrove 内置 Marketing Skills 2.14.65 的 90 道评估题中，每项各选 1 道，共完成 **10 道离线试用**，对照 65 条原评估断言。题号对应 [内置目录](../../modules/marketing/guide.md) 中各主题的 `evals/evals.json`。下文逐项给出合成输入、交付片段、断言覆盖和实际限制。未执行另外 80 道，也没有把文档可读性或人工对照折算成模型通过率。

本轮未联网、未访问客户数据、未投放、未修改站点、未发信。平台政策相关判断采用随包指引，上线决策前须复核最新官方文档。脚本运行与算术复核使用本地内存输入。网站、人物、交易和指标均为示例。

## 01　迁移后流量下滑 · seo-audit #3

**任务**　从 WordPress 切换到 Next.js 后，月自然流量下降 40%。按[技术审计](../../modules/marketing/library/skills/seo-audit/references/technical-seo.md)先查迁移映射。合成站点原有五条 URL，robots 允许全站，站点地图仍只列旧 /a 与 /b，首页内链仍指向 /b。

| 实际遍历的路径 | 终点与问题 | 恢复顺序 |
|---|---|---|
| /a → /new/a | 一次 301，终点 200，规范地址自指 | 保留 |
| /b → /bridge → /new/b | 两次 301，终点 200 却指定首页为规范地址 | 直接 301 到新页，修正 canonical 与首页内链 |
| /c → /c2 → /c | 循环，无法到达正文 | 先恢复正文和唯一终点 |
| /d | 200，但正文只写 Not found | 核实是否软 404，有替代页才重定向 |
| /e | 404 | 查明是否误删，再恢复或保留正确缺失状态 |

随后比对旧标题、描述、索引指令和渲染正文，地图只列可索引规范页，获授权后才能提交。复查 Search Console 网页索引覆盖和样本 URL，按周看同口径曝光与点击，恢复可能需要数周。**断言 1–10** 涵盖紧急排查、跳转、规范页、robots、地图、循环、软 404、索引记录、修复顺序与时间预期。已在内存遍历五条路径；真实提交、实际索引、流量下降归因和恢复时间未验证。

## 02　按目的区分爬虫 · ai-seo #2

**任务**　希望保留内容检索，但限制两个训练用途的爬虫。按[访问规则](../../modules/marketing/library/skills/ai-seo/guide.md)用合成文件运行 `check-ai-crawlers.mjs --robots-file /dev/stdin --path /guide/ --json`，未传网络探测参数。输入如下。

```text
User-agent: *
Allow: /

User-agent: GPTBot
User-agent: ClaudeBot
Disallow: /
```

返回 14 个条目。GPTBot、ClaudeBot 被拒绝，OAI-SearchBot、PerplexityBot、Claude-SearchBot 允许检索，probeUrl 为空。ChatGPT-User、Claude-User 与 Perplexity-User 属用户触发读取，规则解析显示允许，不据此推断各家的实际读取行为。Google-Extended 是针对部分训练和信息引用用途的产品控制项，不能据此判断 Google 搜索收录。此例未限制其他训练用途；仅限制两个代理也不能保护机密内容。**断言 1–6** 已分别说明选择代价、用途、标识、规则和目标。未验证厂商即时政策、实际爬取、CDN 或引用量。

## 03　批量页面仅 80/500 收录 · programmatic-seo #4

**任务**　为什么 500 个模板页只有 80 个收录？按[规模化页面指南](../../modules/marketing/library/skills/programmatic-seo/guide.md)，生成 500 行合成数据，编号从 0 开始。前 80 行标收录，前 200 行有独有资料，前 160 行有入链，前 130 行在地图内。robots 允许全部。按首个缺口依次归组，避免重复计数。

**结果**　收录率 16%。420 个未收录页中，300 个只换词，40 个有独有内容但无入链，30 个有入链但缺地图，50 个待核。先暂停重复模板，补真实案例或合并。再从目录补有效入链、更新地图。剩余样本查响应、渲染、规范页及 GSC 原因。500 页这个数字不能证明抓取预算不足，须看日志、参数页与抓取频次。获授权后可提交地图及抽样请求编入索引，薄内容仍可能未获收录。**断言 1–7** 均在合成数据上给出相应诊断或核查步骤。未验证真实站点分布和搜索引擎原因。

## 04　博客文章标记 · schema #3

**任务**　给营销技巧博客生成可复用结构化数据。按[标记样例](../../modules/marketing/library/skills/schema/references/schema-examples.md)将 CMS 的标题、署名、公开作者页、首次发布时间、实质修改日、首图和出版方映射到下列函数。仅在前台确有面包屑时使用本例的 BreadcrumbList。输入应来自已核实、与当前页面一致的字段，缺字段时先反馈缺口。

```js
function articleMarkup(post) {
  const graph = [
    {"@type":"BlogPosting", "headline":post.title, "image":post.image,
     "author":{"@type":"Person","name":post.author,"url":post.authorUrl},
     "publisher":{"@type":"Organization","name":post.publisher},
     "datePublished":post.published, "dateModified":post.modified,
     "mainEntityOfPage":post.url},
    {"@type":"BreadcrumbList", "itemListElement":[
      {"@type":"ListItem","position":1,"name":"Blog","item":post.blog},
      {"@type":"ListItem","position":2,"name":post.title,"item":post.url}
    ]}
  ];
  return JSON.stringify({"@context":"https://schema.org","@graph":graph}).replace(/</g,"\\u003c");
}
```

合成输入标题为 “UTM Basics”，作者 Lee，发布日 2026-10-01，更新日 2026-11-01。输出图包含一条 BlogPosting 与两级路径。模板由服务端注入 `application/ld+json`，上线前先核查现有插件是否已输出同一实体。**断言 1–6** 涵盖口语请求、文章类型、字段、面包屑、可重用代码和动态字段。已做本地 JSON 回读与特殊字符检查，未在 CMS 写入、未调用官方验证器或检验富结果。

## 05　外链套餐评估 · link-building #2

**任务**　20 条付费客座文章链接要价 3,000 美元，承诺站点 DR 60+。单价 150 美元。按[风险核查](../../modules/marketing/library/skills/link-building/references/risk-policy.md)建议暂不按原条件购买。按 [Google 链接垃圾政策](https://developers.google.com/search/docs/essentials/spam-policies#link-spam)，付费传递排名信用有链接垃圾风险，可能被忽略，规模化操作可能招致人工处置。DR 不能证明主题或访客质量。

**可交付给决策人的条件**　要求对方交代是否按跟随链接计价、是否任意主题照发、是否指定商业锚文本、是否只按条数报告。每站另查真实受众、主题相关性、出站链接、锚文本分布、投放节奏。若仍要做赞助，明确披露，使用 `rel="sponsored"` 或 `nofollow`，按引荐访问与可验证的品牌曝光衡量。可替换为原创资料、编辑自愿引用或数字公关。最终选择由用户决定。**断言 1–7** 已给出风险、选择权、政策、指标限制、供应方与站点核查及替代路径。未实时查政策、联系或购买。

## 06　可分享的站点图 · site-architecture #5

**任务**　为一个合成公共图书馆绘制站点图。依据[导航模板](../../modules/marketing/library/skills/site-architecture/references/mermaid-templates.md)给出全部 8 个页面，实线为导航层级，虚线为正文内链。

```mermaid
graph TD
  Home["首页 /"] --> Books["书目 /books/"]
  Home --> Events["活动 /events/"]
  Home --> Help["读者服务 /help/"]
  Books --> Book["图书详情 /books/sample/"]
  Events --> Club["读书会 /events/club/"]
  Help --> Card["办证 /help/card/"]
  Help --> Access["无障碍阅读 /help/access/"]
  Club -.-> Book
  Book -.-> Card
```

详情页通过目录两步可达，读书会直达共读书目，详情页能找到办证入口。**断言 1–5** 已提供 Mermaid、层级、完整合成清单与设计交接说明。已核对节点可达性，未对接真实 CMS 或实际 Mermaid 渲染器。

## 07　单人每周两篇 · content-strategy #4

**任务**　从 50 个想法中安排首周，原题没有逐项数据，因此只用 3 条合成记录验证排序。按[内容策略](../../modules/marketing/library/skills/content-strategy/guide.md)的独立演示量表，每项 1–10 分。影响指问题频次与后果，适配指独有材料和站点能力，搜索潜力指可核实的发现机会，资源分越高表示越容易完成。

| 主题 | 影响 40% | 适配 30% | 搜索潜力 20% | 资源 10% | 加权结果 |
|---|---:|---:|---:|---:|---:|
| 数据恢复核对清单 | 9 | 9 | 6 | 9 | 8.4 |
| 迁移工具对比 | 8 | 8 | 7 | 8 | 7.8 |
| 行业全景研究 | 3 | 4 | 8 | 1 | 4.1 |

**结果**　先做使用阶段的数据恢复和决策阶段的工具对比，推迟研究成本高的全景稿。周初筛题查重、核材料，周中交首稿，周末完成第二篇并收集新问题。按周重新评估剩余选题。**断言 1–5** 覆盖权重、含义、投入、阶段和产能。这里只复现原策略排序，禁止将其与 QueryGrove 业务优先级相加或跳过独立文章核查。真实 50 条排序与发布未执行。

## 08　竞品定价页没写等于不支持吗 · competitors #7

**任务**　Acme 希望在对比页把 Northwind 三个功能标为缺失。按[证据规则](../../modules/marketing/library/skills/competitors/guide.md)核查模拟的 2026-12-27 资料。定价页只列基础版和团队版，未给 Acme 功能表、双方价格历史与涨价说明。

| 比较项 | Acme | Northwind |
|---|---|---|
| 单点登录 | 未提供资料 | 定价页未列明 |
| 审计日志 | 未提供资料 | 定价页未列明 |
| API | 未提供资料 | 定价页未列明 |

先核官方文档、帮助中心和已授权的同级试用，再补能力和套餐限制。本次去掉涨价原因。**断言 1–5** 已覆盖未列明、日期和核实途径。与预期输出有一处保守差异，原题提到上季调价，但没有可核对的两期价格或生效日，因此连调价事实也未写成已证实。未向真实竞品发起查询。

## 09　精简 Ledgerly 首屏 · cro #8

按[首屏简化](../../modules/marketing/library/skills/cro/references/screen-simplification.md)检查原题。原文仅称现代财务团队使用的平台，提到开票、报告及集成，但没有突出最终能完成的动作。“Learn more”等四个并列出口分散试用目标。保留免费试用和功能事实，把步骤说清楚。

**改稿**

> Send invoices with Ledgerly.  
> Complete four signup steps to start your free trial. Explore reporting and integrations.  
> Start free trial

| 检查项 | 改前 | 改后 |
|---|---:|---:|
| 英文单词 | 31 | 20 |
| 脚本标记的空泛词 | 5 | 0 |
| 弱按钮标签 | 1 | 0 |
| 主按钮 | 1 | 1 |
| 其他出口 | 3 | 0 |
| 首屏至完成注册的步骤 | 5 | 5 |

用内置 `screen-counts.mjs` 读取两个输入流，按钮文案各占一行，退出码 0。原题没有截图，按钮样式按一个实心主按钮、三个次入口的合成布局计算。五步是点击一次加四步注册，实际开票的后续步骤未知，不能声称已缩短。**断言 1–7** 已覆盖参考、首屏三问、前后计数、事实保留和明确操作，未设字数上限。未更改真实表单或测量试用率。

## 10　分析事件重复 · analytics #3

**任务**　合成后台有四笔完成订单，编号 1、2、3、4，同一时间窗口的事件序列为 1、1、2、2、3。按[排查指南](../../modules/marketing/library/skills/analytics/guide.md)核算，5 条事件只有 3 个唯一编号。1 和 2 各重复一次，4 缺失。只看总数会掩盖漏记。先确认同一时区、渠道、同意口径及订单完成定义。

1. 以合成订单在 GTM Preview 核对容器、触发器与历史切换，确认成功回调只发一次。开发者工具看请求次数、来源和 transaction_id，在 GA4 DebugView 核对收到的事件。
2. 检查前后端是否重复上报、刷新和重试是否使用同一去重键、跨域跳转是否丢会话。分析同意状态、拦截器、会话超时与时区的影响。未经同意的数据不能由补传绕过。
3. 将模拟成功记录按编号唯一化，保留 3 条。若第 4 笔符合收集条件且已核实恢复，期望得到 4 条唯一成功记录。复测失败订单、重复刷新和被拒绝追踪时的边界条件。

**断言 1–7** 已给出诊断、重复触发、去重办法、工具及数据库差异。完成事件集合的本地复算，未连接 GA4、GTM 或真实交易库，漏记原因未判定。
