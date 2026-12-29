# QueryGrove

在 Codex 中用一个 Skill 完成从需求研究到页面复盘的 SEO 工作。可从网站、原始文字、公开资料或本地导出开始。支持内容、工具、软件、教育、服务及电商等站点。无需先有流量或购买意图。

## 直接使用

在 Codex 里只需输入 `$querygrove` 和想做的事。比如“帮我优化网站，先把最值得解决的问题处理好，只做本地修改”。无需选旧技能或准备后台账号。

| 想解决的问题 | QueryGrove 会做什么 |
|---|---|
| 新站从哪写起 | 查公开需求、搜词、判时效、核对旧内容，决定补原页还是写新文 |
| 有页面却没展现 | 查抓取、索引、页面内容、内链和搜索数据，列可复查的修复项 |
| 具体怎么改 | 优化现有页，写文章与配图方案，核验内容、链接和移动端体验 |
| 已有 WordPress 怎么用 | 按项目规则准备或导入草稿，授权后发布并回读 |
| 怎样持续优化 | 对照竞品、AI 引用和收录，安排下一轮内容，核对搜索变化与任务完成情况 |

[一轮完整优化](references/operations.md)也包含竞品调查、交互工具、目录收录、持续巡检、转化跟踪和渠道归因。

```text
$querygrove 新站主营中文技术教程。先查近期真实问题，核对已有文章和排期，推荐值得独立写的题。
$querygrove 抽检网站的主要页面和收录情况，结合已授权的 GSC 给出最值得先处理的三个问题。
$querygrove 对照原文优化服务页，保留现有 URL 和表单。先交付本地修改稿。
$querygrove 把已选的三篇简报写成文章，逐篇检查事实、图片、链接与元数据，不上传。
$querygrove 为本周已采纳的内容安排 6 小时，检查上月变更是否已经具备复盘条件。
```

## 按国家查搜索量、竞争难度和真实需求

直接用 `$querygrove 分别验证这批词在不同国家的需求，报告当地月量、自然竞争、证据日期和缺口`。每个目标国家独立处理。未知或异地来源不计入当地需求。无授权词库时保留未知项，不用本站展示替代市场月搜索量。

[核验方法与导出格式](references/market.md) · [同语种不同国家的演示数据](examples/market.json)

```sh
python3 -B scripts/run.py market examples/market.json
```

## 新站主动研究

没有 GSC 也可以从公开问题、支持社区、实际体验、适用的机构需求和已存在的同类解法开始。先核首发时间和内容，再按任务做站内查重。区分补旧页、做验证样件和试写首稿，市场、权利和真实发布单独判断。参见[多渠道流程](references/fieldwork.md)及[跨行业示例](examples/fieldwork.json)。

```sh
python3 -B scripts/run.py discover examples/fieldwork.json
```

## 功能与范围

- [关键词与选题](references/research.md) 包含新站主动发现、时效核查、搜索意图、GSC 导出、机会比较、旧页核对、选题验证和逐节简报。
- [站点审计](modules/audit/guide.md) 包含抓取、索引、可见性、完整报告、GSC 只读 API、周报和 14 天监测。所有 GSC 模式共用 [一个 Python 文件](scripts/gsc.py)。
- [页面](modules/page/guide.md) 与 [文章](modules/blog/guide.md) 保留原有制作和逐项复核流程。新增 [S01–S17 验收记录校验](references/editorial.md)、[周计划](references/planning.md) 与 [7/28/56 天复盘](references/impact.md)。
- [CMS](modules/wordpress/guide.md) 保留 WordPress、WooCommerce、SiteSEO 支持。特定项目优先使用该项目获准的接口和配置。研究不授权线上编辑，保存草稿与发布分别确认。
- [专项能力](modules/marketing/guide.md) 包含 SEO 审计、AI 搜索、规模化页面、Schema、链接、架构、内容策略、竞品、转化与分析。内置 2.14.65 资料，按宿主实际启用情况选择参考。

## 验收记录

第七轮完整离线盲测通过 90/90 个场景和 555/555 条断言。用 `python3 -B tools/blind.py check docs/acceptance/blind/r7` 核验。该结果只覆盖专项题库。

[旧技能对应关系与使用方式](docs/acceptance/migration.md) · [逐轮盲测](docs/acceptance/blind/README.md) · [免费教育站示例](docs/acceptance/education.md)

[逐项合并核对](docs/acceptance/README.md) · [早期反馈修订记录](docs/acceptance/full.md) · [盲测逐题对照](docs/acceptance/blind/index.html)。运行 `python3 -B tools/evals.py` 复核已有答卷及证据的完整性。运行 `python3 -B -m unittest discover -s tests -p test_acceptance.py` 对照已保存的迁移摘要核验当前资源。

## 安装与验证

[下载完整包](dist/querygrove.zip)。解压得到一个 querygrove 目录，入口为 SKILL.md。默认放在 `~/.codex/skills/querygrove/`。公开版本仅包含通用资源。安装前请备份本地定制文件，站点专版继续在对应项目使用。安装包不包含个人凭据、业务报表、用户虚拟环境和历史开发任务。

```sh
python3 -B scripts/run.py list
python3 -B scripts/run.py signals examples/signals.json
python3 -B scripts/run.py planning examples/plan.json
python3 -B scripts/run.py impact examples/impact.json
python3 -B scripts/run.py impact --landing-pages examples/landing-pages.json
```

参阅 [运行手册](references/run.md)。核心本地研究使用 Python 3.9+ 标准库，系统应有时区数据。在线 GSC、报告生成和附带的部分工具使用原有独立环境。只有获得相应权限时运行外部操作。开发仓库可用 `python3 -B -m unittest discover -s tests` 回归，另按 [审计指南](modules/audit/guide.md) 运行两套环境测试。使用 `python3 -B tools/package.py` 重建 ZIP。

## 来源与使用范围

保留原有许可。内置 [Marketing Skills](modules/marketing/library/LICENSE) 和 [Self-Driving SEO](modules/audit/LICENSE) 各有 MIT 署名。[Onsite 审计组件](modules/audit/local/audit/LICENSE) 保留原作者署名，按 CC BY-NC-SA 4.0 及其附加许可提供，可用于客户工作与报告，不得转售技能。改动包括迁移模块路径、更新文档入口、合并 GSC 客户端及调整测试。此组件不适用根目录 MIT 再许可。
