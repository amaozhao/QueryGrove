# QueryGrove 合并验收

最新进展见 [统一入口](migration.md)、[全量独立盲测](blind/README.md)与[教育站演练](education.md)。下文数字为首批合并验收时的版本。

2026-12-28 · 本机 macOS · [Skill 入口](../../SKILL.md) · [运行方式](../../references/run.md)

**结论**　已完成本地能力迁移、离线回归和 示例站点 只读抽测。未授权真实写站、外发或启动调度，不能把这些路径标成生产通过。四个独立旧入口完成迁移核对后已清理，项目专版、外部插件和账号配置保留。QueryGrove 的旧安装 21 个文件与备份 ZIP 逐字节一致。

本轮新增[90 题全量评估与跨行业复测](full.md)、[逐题原文及证据](scenarios.html)和[逐文件清单](parity.json)。下表中 示例站点 线上抽测、改稿与重抓结果为前轮记录。本轮复跑的是本地离线回归和模型情景题。

## 逐项对照

| 原有能力 | 合并后位置 | 结果与证据 |
|---|---|---|
| QueryGrove 新站挖词、时效、分类、查重、评分、简报 | [研究入口](../../references/research.md) | 原有 70 项回归仍执行。站点数据与复跑输出仅在本地保留 |
| 原 GSC 导出、授权与报告 | [唯一的 gsc.py](../../scripts/gsc.py) | 保留 CSV、TSV、XLSX 和旧文件命令；合入 login、sites、query、report、inspect、review。账号认证仅在线按需加载。离线解释器禁用 site-packages 后各命令帮助仍可用；真实 report 与 inspect 只读成功。未重新登录或枚举账号 |
| self-driving-seo | [审计](../../modules/audit/guide.md) | 原 56 份中 48 份相同、6 份入口/路径/测试适配、2 个 Python 文件合入根 gsc.py。原 GSC 与监测 22 项，合并后 23 项；原审计及整包 36 项和合并后 36 项均通过。合成报告生成及空结果回归通过 |
| 技术爬取、规范化、首页与落地页、索引 | [取证方法](../../modules/audit/local/audit/guide.md) | 实际抽检 14 个页面、5 条 Google 索引记录、4 个页面各 2 个视口。样本不代表全站。浏览器检查限定页面与样式、字体，不检查外部资源或完整交互 |
| 周报、14 日监测、每日与每周自动化 | [自动化模板](../../modules/audit/automations) | 原周报与监测脚本完整保留。合成 5→20 点击、4 倍及正常/异常/等待三态通过；真实站点数据未公开。 |
| optimize-site-page | [页面](../../modules/page/guide.md) | 入口正文和原生 CMS 参考均与旧版一致，独立 UI 提示归入统一入口。开源软件帮助页离线演练见[内容验收](content.md) |
| add-blog | [文章](../../modules/blog/guide.md) | 入口、4 份参考及 2 份原模板一致，另 1 份模板仅修正核查文件路径，独立 UI 提示归入统一入口。覆盖写作、改写、迁移、图片、逐篇导入、批量复核及恢复。合成读书导览见[内容验收](content.md) |
| wp-content-api | [WordPress](../../modules/wordpress/guide.md) | 全局版 18 个文件，13 个原样，4 个指南与路径适配，1 个入口提示合并。通用 10 类资源、SEO 和恢复的 64 个离线测试在迁移前后均通过。兼容脚本保留，API-only 不允许调用旧会话通道 |
| 示例站点 项目专用 WordPress | [适配器选择](../../modules/wordpress/guide.md#先选择适配器) | 保留在原项目。专版的 59 项模拟测试通过，专属接口仅在对应项目使用。未把站点凭据或连接配置复制进包，未写真实文章、商品或媒体 |
| SEO 审计、AI SEO、规模化 SEO、Schema、外链、网站架构、内容策略、竞品、CRO、Analytics | [专项模块](../../modules/marketing/guide.md) | 10/10 可定位本机版和内置版。源文件 81 份，80 份逐字节相同，1 份修正相对链接并可逆核对。8 份 JS/MJS 语法检查通过。[此前抽验](marketing.md)之后，本轮逐题完成全部 90 题。首轮 21 题达标，经反馈修订和独立复测后 90 题达标。详见[判读规则与例外](full.md) |
| 本地文章检查 | [editorial.py](../../scripts/editorial.py) | 11 项。S01–S17 分层、旧版本、重复意图、链接片段、写入结果不明。只证明已提供的记录满足要求，不代替 CMS 和人工复核 |
| 负责人周容量 | [planning.py](../../scripts/planning.py) | 6 项。360 分钟已占 120，余量排入 150、60、30；不足 40 分钟时允许跳过长任务，保留短项；版本、锁定、同 URL 与重复输入分别处理。生成预览不自动排期 |
| 上线效果和业务事件 | [impact.py](../../scripts/impact.py) | 25 项。自然搜索落地页对账、PT 时区、夏令时、缺日、低样本、新页、迁移、重复变更、7/28/56 天复盘、手工事件与 GA4 汇总隔离。未连接真实 GA4 |
| 改稿与重抓时间 | [GSC 离线复核](../../references/gsc.md#对照版本与搜索记录) | 同站变化台账、公开抓取、Google 记录和报表关联，保留缺失。新增时区、日期精度、跨站、无检查和草稿反例。实际发现两条上次抓取早于改稿 |

## 命令和统计口径

仓库主套件共 **150/150**，其中发现 10、外部信号 16、意图 12、评分 18、导入 7、机会 5、统一 GSC 6、内容验收 11、排期 6、复盘 25、专项 19、验收记录 5、审计集成 3、整合入口 4、安装样例 2、WordPress 迁移 1。WordPress 的迁移测试会在隔离进程内运行其 64 条原测试。不同层级分别报告，不把这些数字叠加成独立功能数。源代码用例与预览验收独立于真实平台授权。

从仓库根执行，审计与在线数据模块需本机已配置的独立环境。清理后按已保存的迁移摘要核验当前文件。安装目录验收时把 S 指向安装副本中的 modules/audit。

```sh
python3 -B -m unittest discover -s tests -v
python3 -B tools/evals.py
python3 -B tools/package.py
S="$PWD/modules/audit"
ENV="$HOME/.local/share/self-driving-seo"
"$ENV/gsc/.venv/bin/python" -B -m unittest discover -s "$S/local"
"$ENV/audit/.venv/bin/python" -B -m unittest discover -s "$S/local/audit/scripts"
python3 -B scripts/run.py list
python3 -B scripts/run.py marketing --bundled
```

上述检查退出码均为 0。包内 200 个文件，只有一个 SKILL.md、一个 gsc.py。运行目录、仓库和 ZIP 分文件比对。原有凭据仍由原环境与项目管理。安装包不含真实网站报告、账户信息、测试虚拟环境或旧技能备份。

**未验证**　未真实执行 OAuth 初次登录、真实 CMS 写入或发布、邮件与营销外发、付费接口、独立客户的后台保存、效果归因、真实 AI 引用量、生产定时任务。GA4 支持获准汇总的复盘，不代表新建了原生账号连接器。原有功能未发现已知缺失；这些未测路径仍有不确定性，不据此移除旧能力。
