# 按目标市场核查搜索量、自然竞争与实际需求

服务多个国家或研究海外 SEO 时，先按国家分开验证。**把目标市场与资料来源地分开。** 站点域名、公司所在地、网页语言、币种、生产地、论坛所在国及某个目的地能否配送，均不能单独证明当地需求。用户指定国家时沿用。只说「海外」时，先从站点定位和授权报表提出具体国家作为分析样本，注明选择依据，不能把样本当作已批准的业务市场。涉及准入或交付承诺时另核实。

## 从公开研究到本地报告

1. 从项目和公开页面确认目标任务、可服务地区与排除范围。分开城市、国家、语言、引擎、设备及日期。市场不明的提问可保留作选词灵感，不能算目标国证据。首轮按[新站方法](fieldwork.md)用目标市场习惯的表述检索当地社区、专业机构、支持帖、校园或公开采购文件。核查实际首发日期与原文中的地域。优先查 30 天，再查 90 天。
2. 只有原件可读、同任务直接表达、日期符合、未撤销、地域有证据的记录才计入当地事件。同一组织同一事件跨站发布归并。逐条写明国家依据、原文定位与日期，不记录人名。不同目标国之间的证据数不能相加再决定某一个国家的选题。教学、工具、公共服务等按读者要完成的事判断，无需购买身份。
3. 核实每个原词的月搜索量、自然关键词难度和本地竞争。优先使用授权的同地区数据和有出处的近期公开快照。没有搜索量工具时可先交付有根据的试写、同意图竞争页面与待测词单。不要模拟账号、提交客户资料、消费额度或安装额外服务。原词没有数字就写未知。切勿把大类词的量、另一国家的数值、搜索结果条数、广告出价或点击数填进去。
4. 读取已有 GSC 时，按[只读手册](gsc.md)分别取 country、country query、country query page。GSC 返回的是 [ISO 三位国家代码](https://developers.google.com/webmaster-tools/v1/searchanalytics/query)，先按已验证的对照转换成 ISO 两位代码。分国家核对完整日期窗。总量、查询和词页组合不能累加。未返回的行留空，不要补零。没有 GSC 也能执行前三步。
5. 运行 market，分别报告本地事件、搜索量估计、SEO 难度、真实查询曝光和当地能解决问题的页面。按当地意图复核正文、差异材料和网站适用性。实际发布与跨境交付另行判断，报告不授权修改网站。

## 输入及命令

由 Codex 整理，无需用户填表。路径相对于安装根目录。使用[合成的同语言两国示例](../examples/market.json)演练，示例数字不代表真实市场。

```sh
python3 -B scripts/run.py market examples/market.json
python3 -B scripts/run.py market local-market.json --csv scoped-export.csv
```

- targets 每行一个 country、language、engine 和 device，不能用 GLOBAL、UNKNOWN 代替具体国家。可比较同语种不同国家。keywords 是原词与 task 的对应表。queries 按空格与大小写归一，含数字的型号保留大小写。多义词允许标不同任务，关键词指标仍属整词，不能按任务重复累计。
- topics、records、alternatives 沿用 [fieldwork](fieldwork.md)。每个目标会独立运行一次严格核查，忽略其他市场的 records。原件需 country_proof 指明地域证据及 country_basis。允许 explicit_location（当事方明确说明当地场景）、request_location（目标需求地点）、official_jurisdiction（机构辖区）或 verified_customer_region（已核实的匿名一手地区）。竞品需要 country 和 market_proof，属于答案供给。任何营销竞争页都不能充当需求。
- 单独运行 discover、signals、score 判断特定市场时都传同一个 target_market。不要仅把一批外部证据的 markets 改成目标国。country 是逐记录的真实来源，不能按目标批量回填。旧输入无目标时只能作为探索；不能据此下地区结论。
- metrics 是每个查询、每个来源单独一行。填写 provider、reference（已审核公开链接或非敏感导出编号）、snapshot（快照日或完整月份）、period（量的统计周期）、checked、verified、country、engine、language、device、match。无法确定语种或设备时标 unreported，覆盖所有语言写 all。缺口径的资料不能得到严格匹配标记。快照限 90 天，原件复核限 30 天，快照不能晚于核验日。来源相同的重复记录不加总，跨期或跨供应商不合并。冲突的同口径月量标记 volume_disagreement，回查版本再判断。
- volume 只收月搜索量估计，可为数字或区间如 100–1K。区间保留上下界。真实 0、空值和未返回分别处理。可附 months，按 YYYY-MM 键提供最近十二个连续完整月的数值，缺月不补。查看活跃月数、均值和最近两个季度，不能把季节峰值当月均量。快照按日填写时截至上一个完整月。match 用 exact、close_variants、grouped，明确合并变体的一律保留为参考。[Google Ads 月均量](https://support.google.com/google-ads/answer/3022575?hl=en)包含接近变体，搜索网络也要在来源记录里说明。[Trends](https://support.google.com/trends/answer/4365533)只能辅助判断方向。
- --csv 仅在明确来源、地区、时段且用户授权的情况下使用。JSON 的 import_scope 指定整份导出的已核实口径。支持 UTF-8、带 BOM 的 UTF-16、逗号、分号或制表符，关键词列在第一列。可用 Keyword、Avg. monthly searches、Competition 等原始字段或 Keyword、Volume、KD %。行内地区优先检查，冲突、混合地区、非国家粒度或含糊数字格式先拆表复核。广告 Competition 与 Competition (indexed value) 不能填到 kd。
- kd 仅接受明确标为 kd_kind=organic、kd_scale=100 的自然搜索难度。保留服务商各自的评分，不对 [Ahrefs](https://help.ahrefs.com/en/articles/72265-what-does-kd-stand-for-in-keywords-explorer) 和 [Semrush](https://www.semrush.com/knowledge-base/en/articles/18182501-what-is-kd) 等不同方法求均值。低 KD 也不能证明有购买意愿。
- serps 可输入同国、同语言、同设备、同词同任务的当地搜索首屏。country_basis=provider_filter，附 reference、checked、verified、results。每条记录 rank、type、url、match（direct/adjacent/unrelated）、verified 和 proof。只看 30 天内、前十自然结果，去除广告、本站和重复页。至少五个核实页面、三个不同核实主机才给同意图占比。占比描述页面竞争，绝不换算成厂商 KD。在普通网页检索中找到的当地竞品不能伪装成本地排名。
- visibility 是已核实的本站查询汇总，逐行提供 site、country、engine、device、query、start、end、impressions、clicks、position、verified。不能放页面汇总或按页拆出的重复行。展示量不能充当全市场的查询量。严格目标下 score 的搜索数据另附 country_basis=provider_filter、reference 和 verified。只有口径明确且已验证的精确月搜索量才可交给 score 的 planner 或 bing_market，需 volume_kind=monthly_searches、period、engine、match=exact。广告、难度、父词与分组值不传入评分。
