# 在同一批可见查询中找机会

从 [GSC 读取指南](gsc.md) 的 JSON 继续。两期各用一次 `gsc.py`，限定相同的资源、国家、设备和筛选。使用 `--limit 100000` 取得全部可见查询，别加查词或分页参数。每期一个文件，前期可省略。时间按太平洋自然日计算，当前截止日往前含当天 28 天，前期紧邻当前的前一天结束，也是 28 天。

```sh
python3 -B scripts/opportunities.py current.json --previous prior.json
python3 -B scripts/opportunities.py current.json --previous prior.json --labels labels.json --confirmed
```

第一条命令仅列可见数据与限制。**只有实际核对来源后才使用第二条命令的 `--confirmed`**。须确认各期来自同一站点的 GSC web 查询表，按资源聚合（byProperty），时间已结算、筛选口径一致、无已知导出上限截断或排序异常。核对完整 28 天日片或精确整窗快照。脚本无法从表头推断这些事实。程序仍会拒绝不完整的日片、截断输出、缺日期或未知分区。单份报告包含多个分区或无查询时请先核对、按实际范围拆分，不能把整张表缺失当作全站查询消失。

`--labels` 可省略。按 [意图指南](intent.md) 复核原词并补上同组和别名信息后，用 JSON 对象提供分类。键必须和原词完全相同。

```json
{
  "PL8-02": {"intent":"technical","model":true,"brand":false,"group":"elbow-order","alias":"pl8-02"},
  "PL 8-02": {"intent":"technical","model":true,"brand":false,"group":"elbow-order","alias":"pl8-02"}
}
```

上例假设两种写法已通过站点目录确认。brand 是品牌属性，model 表示已识别出明确型号。group 是同一用户任务的主组，alias 是已确认的同义族；已确认独立的词可用自己的唯一编号。未知项留空，不要为补足样本伪造分组。受临时活动干扰的词标 `excluded: true`，从 CTR 比较中剔除。

- 先看 current、previous 下的 issues 和顶层 issues。comparable 仅表示两窗可比。单个已确认窗口仍可找低频词、前列机会和同类 CTR 缺口。null 表示未知或条件不足。
- low_volume 为正表示采购或明确型号有 1–19 次展示。核对产品和询价资料。near_top 为正表示至少 20 展示、完整加权均位 4–15，回看真实联合页及正文缺口。
- change 分列展示和点击变化，rate 用小数表示。两期各至少 100 展示才比较。展示绝对差至少 30 且相对差至少 25%，或前期点击至少 10、绝对差至少 5 且相对差至少 25% 才标方向。mixed 表示方向相反。new、not_returned 仅说明一侧可见，另一侧未返回。列出两期窗口，不推断增长率、归零或页面衰退。
- ctr_comparison 只对具体国家、设备及已标品牌、意图、组和别名的词计算。按 [1,4)、[4,8)、[8,16)、[16,31) 分桶，排除自身主组，别名取展示最高的一个原词，组归属冲突的别名不作对照。目标至少 100 展示，对照至少 10 词、各至少 20、合计至少 500 展示。用每词 CTR 中位数比较，差至少 2 个百分点且参考差至少 3 次点击才标低。比如 median 0.06、actual 0.02、gap_pp 4、gap_clicks 8，仅提示检查标题、摘要和页面意图，不能承诺增加 8 次点击。
