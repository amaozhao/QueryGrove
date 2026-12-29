# 可解释的业务优先级

涉及海外、多国或指定地区，先按[目标市场核验](market.md)分国检查月搜索量、自然竞争难度和需求来源。外地及地区未明的资料不能证明当地需求。逐国传入 target_market，禁止将探索性结果直接用于地区评分。

这些是首版业务规则。分值只用于同一资格内排序，不能解读成自然排名成功率、流量或询盘预测。人工只负责可核实的语境和资料，不能用锁定跳过事实或权利。

## 证据如何计数

先核时间、对象、读者任务、市场、设备和来源。用同一截止日往前含当天 90 个自然日，未来记录隔离；无日期、范围未确认、过期仅列为线索。按原始来源 ID 去重后再按渠道合并家族。询盘的三次跟进、GSC 接口与其导出、模型转述都不能重复加分。

- 一手需求 F 包括 GSC 或 Bing 自站查询正展示、经核实的真实询盘或读者问题、排除内部流量且至少 3 个不同会话跨 2 天的站内搜索。不同引擎各算一个家族，数值不相加。
- 外部需求 X 包括可回查的独立公开问题、许可补全或相关问法、范围确定的正值 Planner 或 Bing 市场数据。同一补全链只算一个家族。
- 自有资料、页面、产品清单、趋势曲线、搜索结果存在、竞品发过文章、手工种子或 AI 点子不能单独证明需求。一个核实的问题可支持需求，不能证明供货。

| 强度 | 从上到下第一条满足的条件 |
|---|---|
| high | 至少两个独立家族且其中包含 F |
| medium | 已核实直接需求、合格站内搜索、单引擎当期完整查询至少 20 展示或两类 X |
| low | 其余正面线索，包括只有陈旧或未知范围的线索 |
| none | 没有需求线索 |

## 两次计算

一开始只给 `base = B + I + D`。先分组、确认主词、阅读页面和查重，再计算 `priority = clamp(B + I + D + O + A − P, 0, 100)`。每项只取最高适用档，P 各类各扣一次。

| 项 | 分档 |
|---|---|
| B | 已核产品或书目直接匹配 30，主营系列 22，相邻信息 12，未确认或无关 0 |
| I | 核实的同需求商业询盘或明确购买 25，采购 20，比较或选书 16，技术 10，知识 6，导航、售后、未知 0 |
| D | high 15，有 F 或至少两类 X 10，一类 X 5，无有效需求 0。两次展示为 10 分但仅 low |
| O | 当期完整同口径主词展示 ≥20 且均位 4–15 得 15，>15 至 30 得 10。有 F 且确认缺主页面得 8；其余当期正展示 4，无则 0 |
| A | 差异材料、归属和目标动作已核实 15；仅余一项有补证路径的非硬性缺口 8；硬事实未核或多项缺失 0 |
| P | 已排期 20；仅过期快照且无有效一手需求 10；实质来源冲突 10 |

先检查 [硬性约束和唯一行动](decision.md)。只允许 medium 或 high、B≥12、A≥8、无阻塞且 priority≥55 的动作进入建议。75 起优先，55–74 备选。其他项标核实或暂缓，不给选题分。仅外部需求还要人工确认适用性。article 还要求 U=15、C≥8、经人核实的问题和可追溯的一手材料。

合格后计算 `topicScore = clamp(round(0.6 × priority + U + V + C − T), 0, 100)`，按正数四舍五入。U 独立问题和原创材料 15，原页有依据的新回答 8，其他 0。V 未来 14 天明确截止或当期两个独立核实问题 10，一个问题或达到增长衰退阈值 5，其他 0。C 可用直接转化入口 15，中间页 8，无 0。T 必须同步修改一个相邻页面或任务扣 10，两个以上扣 20，不含普通内链与已扣重复项。

分开列出各个市场的值；跨市场复用同一选题取最高合格分。同档排序优先看真实询盘、证据等级、最近日期、规范词与稳定编号。不要以附属词的展示伪造主词指标。

## Codex 本地复算

按需由 Codex 把已核实字段整理为单个 JSON 对象或数组。**不让用户填写技术字段。** 从 [四个离线输入](../examples/decisions.json) 复制结构到独立工作文件，替换全部示例证据。命令中的路径以 Skill 目录为准。

```sh
python3 -B scripts/score.py examples/decisions.json
```

- 必填 site（主机名）、country、language、device、as_of（YYYY-MM-DD）、query、intent（见意图指南）、fit（direct/family/adjacent/unknown/unrelated）。engine 默认 google，可填 bing。缺地域或设备写 UNKNOWN。每项只含一个站点、主词、任务和观测范围。子行省略范围表示**已核实与父项一致**，未确认不能省略。不同站点或范围不得互借记录。建议给主词和证据同时填 object（对象标识）、task（读者任务），两者须一致。其他问法或附属词的证据须保留各自的 query，只有人工核实确属同一对象与任务才填 same_task（核实依据）。这只允许合并需求家族，不能把附属词的均位或观测页转给主词。
- evidence 使用 id、kind、date（观测结束日）、lineage（同源时相同）、revoked。gsc/bing_site 只装查询，带 impressions 与可空 position。只有 28 日完整窗同时填 start、complete=true；附属词写明其 query。均位覆盖不足时不传 position。inquiry/reader/internal/public/suggest/planner/bing_market 需有核验依据才填 verified=true。internal 填 sessions、days，市场需求填正值 value。idea 和其他非需求资料不加分。
- 未查页面时省略 review。已查则填 eligibility（confirmed/excluded/unknown）、inventory（可回查的清单编号）、history（clear/active/scheduled/rejected/reopened）。重开另填 new_evidence 和 reopened_by。真实冲突标 conflict=true；有关键待核项填 unresolved，单一非硬性补证填 missing。资料缺失不能用示例默认值代填。
- pages 只列相关实页，确认为空才用空数组。填 url、object（exact/family/other）、task（same/related/other）、coverage（complete/partial/absent/unknown/conflict）、proof（正文位置或核对记录）、checked（人工确认日）。不合格页面标 eligible=false 并另记原因。可互换标 interchangeable=true，已人工裁定填 assignment。observed 另列同范围实测的 id、url、date、kind 和正值，pair 用 impressions，rank 用 position。
- gap 取 sub/core/complete/duplicate/new，分别表示单一从属缺口、核心缺口、无需变更、确认重复、无合适页。旧页 target 填完整本站 URL，重复另填 duplicate_proof。新页 target 填拟用路径、format 填 product/category/article/landing/feature/service。存在相近同任务页时须填 distinct_proof，解释真实区别。独立文章填 independent=true、question（核实的问题编号）。material 引用获准资料。cta 取 direct/indirect/none，next 填实际核实的下一步网址。仅有 X 时人工确认后填 applicable=true。选填 deadline、trend、coordination。
- 脚本返回分项、建议、资格和理由，按输入顺序保留。它不能判断材料真伪、验证网站或发现未提供的页面。根据原始依据核实输入，不为得分补填布尔值。外站转化或特殊跨域场景由人核查，助手只认可同一主机的下一步。

## 独立文章的证据检查

**新站没有 GSC 也能立题。** 先找一个可回查的真实问题，再说明本站能独立回答什么。一次已核实的匿名客户问题或读者访谈即可达到 medium。对于已确认业务市场的一手提问，没有搜索设备可填 device=UNKNOWN，脚本只计有效直接需求，不计搜索指标、实测 URL 或排名。不要用 all 假装已确认设备。完整示例见 [第一个输入](../examples/decisions.json)，只含一条真实提问类型的合成记录、站内材料和编辑假设。若只有种子、标题、竞品页面、供应商 FAQ 或 AI 改写，交付验证卡。公开论坛里的独立提问属于外部线索；同一讨论被多处引用仍只算一次。没有一手需求时，至少两类独立 X 加站主适用性确认才可能入选。

要检查独立文章，使用 `review.gap=new` 与 `review.format=article`。由 Codex 组织记录，不要求站主准备 JSON。

| 核查对象 | 需要记录的依据 | 缺失时的下一步 |
|---|---|---|
| 实际任务 | 顶层 `task` 写稳定的读者任务标识。问题和材料各自写明同一 `task`。不同问法仍须核对对象、地域和否定范围 | 若只有宽泛产品词，先核对读者在哪一步遇到问题 |
| 问题 | `review.question` 引用一条有效需求记录的唯一 id。该记录须有日期、`text` 匿名问题摘要、`reference` 可回查编号或公开链接、`verified=true`。允许 inquiry、reader、public、internal 或真实自站查询。只有实际查询本身表达了问题并经人核实才用 gsc 或 bing_site | 查看去标识的提问记录、公开原帖或具体查询。只有改写时保留为假设 |
| 自有材料 | `review.material` 引用另一条记录的 id。其 `kind=material`、`origin=first_party`、`rights=approved`、`verified=true`，且有 `reference` 定位材料版本、`difference` 说明新增答案 | 核实原创图表、实测、对照清单或获准试读的使用范围。竞品原文不可充当自有证据 |
| 旧页与在途 | `independent=true`，`distinct_proof` 解释独立成果及不能只补节的原因。同任务已有完整答案先 hold，不完整先复核旧页。只换标题不能重开。空站要记录站主确认的范围和日期 | 查产品、分类、正文和编辑台账，分别在 `review.checks` 填写 `drafts`、`plans`、`rejections` 的核查依据。曾拒绝时 `new_evidence` 指向新增问题或材料编号 |
| 下一步 | `review.next` 是已核实的本站网址。用 `review.checks.cta` 记录看过的入口和读者动作；`review.checks.checked` 写近期核对日期。不得把拟建文章自己当成转化入口 | 只读核对入口，不能为验证而提交表单。未查到就写待验证 |

原帖、截图、转述用同一 `lineage`，不同来源编号需保留 `reference`。脚本按来源链和去除追踪参数的链接辅助去重，不能识别无标注的跨站转载。竞品介绍标 `kind=competitor`，编辑推测标 `kind=idea`。不能把采集日期当作未知的发问日期。只有自然人或一方资料能确认的问题、权利和运营条件，缺证时留空，禁止补造。

`article_checks.missing` 给出待核事项，`next` 是建议的首步。以 `decision` 为准，`suggested` 和高分均不能替代核验。只有 `article_checks.status=eligible` 才能推荐独立文章，之后仍需站主采纳。旧版只写了材料名称或手填问题编号的记录可继续读入，补齐依据再重算。脚本验证记录间的对应关系，不证明原始资料真伪。

## 非交易目标与外部验证

B 按真实内容能力与读者目标的贴合度评估，例如有已验证的原始教程、示例或具体服务与任务直接对应可取 30。I 仍按意图分项；不得为提高分数把阅读、查资料或试用标成交易。读者下一步可以是完成练习、核对样例、试读、打开工具、预约或联系。对应目标已核实且直接可用取 C15，可到达的中间页取 C8。服务、功能和通用入口可建议 service、feature、landing，已有页面仍先做覆盖判断。

地域无关的知识、技术、选书和比较问题，可明确标 location_independent=true，country 与 device 均为 UNKNOWN，不推断 GLOBAL。相同 task 的已核实 reader 问题可用作一手证据。仅有地理不明的外部帖子，先用 signals.py 的 review_general_topic 评估值得研究的角度；不借此编造地区需求。地域性服务、授权和物品交付不能用此方式跳过核查。

从 [外部证据台账](signals.md) 传入的 evidence 保留原样。public 和 procurement 分别是两个外部来源家族，前者是用户公开提问或决策经历，后者只用于确有采购意图的正式项目，均不要求搜索设备。单一渠道反复出现可以提高研究优先顺序，不增加来源家族数。两类证据须同一范围、同一具体任务且可证明独立。外部资料不算本站商业询盘，不赋予 I25。原始提问、版本差异、授权材料、内部查重和读者下一步仍按上文核对。
