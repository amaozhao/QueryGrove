# 免费教育站的离线优化建议

已检查空项目的 `seo-context.md` 及 `.agents/`、`.claude/` 下的 `product-marketing.md` 和旧版文件，均不存在。依据只有“免费教育站、无 GSC、想核实课程完成来源”。没有域名、课程正文、竞品名、分析导出或后台记录。下列中文例子均待验证。

**先选一门课，走通“找到例题 → 自己做 → 看懂错因 → 回到课程”**。先查现有课程页的标题、先修要求、例题、内链和在途稿，保留有效地址。用最近 30 天的匿名问题和原始答疑核对“学完后到哪里练”“做错了怎么改”，不足再扩到 90 天，按原问题去重。只缺解释就补原页，有反复练习需求且题库可维护时再试小工具。暂无依据新增文章或断言搜索量。

**比较同类站。** 截至 2026-12-28 本地检查，真实页面样本为 0。先用这张表区分两类对手，暂不能点名或排名。下次有同语言、同地区、同一天的页面资料时，把原网址、版本、说明和同题试用结果记入同一份台账，每周只复查变化。

| 待核样本 | 找到示例 | 做错后继续 | 一人一课的成本 |
|---|---|---|---|
| 本站 | 例题位置未知 | 建议给错因和返回入口 | 已知免费，耗时待测 |
| 同题搜索结果 A | 核对能否直达示例 | 核对有无分步讲解 | 课程费及练习费待核，另记耗时 |
| 替代练习站 B | 核对先修与注册门槛 | 核对能否重试及恢复进度 | 同口径核费和耗时 |

**练习与目录。** 举例用一道二选一题，选 A 显示“正确”，选 B 提示“再看例题后重试”，空选和无效项分别提示。免登录，页面保留可读的说明、示例、局限和回课链接，避免把答案写入网址。手机和键盘操作待测。先评估教师学科资源库，再看综合公益学习目录。候选摘要草稿为“《[课程名]》提供免费课程，[经核实的练习与讲解]”。待核正式名称、规范网址、可访问性、截图权属、联系人、受众、资格、编辑审核、费用、活跃度与重复条目。全部停在待评估。若日后获准并收录，核对真实链接、跳转、rel、披露及带来的引荐完成量。

**如何判断自然搜索带来多少完成。** 如果有获准的分析数据，用同一时区、完整 28 天、同一落地页和课程范围计算“自然搜索进入且同会话完成该课的去重会话数 ÷ 自然搜索进入的去重会话数”。分母为零或缺数据时不报比率。首次从搜索发现、后来直接回访完成的情况另列，不和当次入口相加。按课程后台已保存的唯一完成记录核对，分别列发送、接收和未匹配比例。来源断开或未同意时保留未知。当前无法判断本站结果，更无法证明某个词或一次改版带来增量。

| 拟用事件及用途 | 触发与参数 | 验收 |
|---|---|---|
| `course_viewed` 识别入口 | 课程正文可见，课程编号、落地页 | 复查自动浏览事件，避免重复 |
| `practice_started` 衡量使用 | 首次作答，课程及题目编号 | 空选不触发 |
| `practice_completed` 衡量练习成功 | 答对，题目及尝试编号 | 重试去重，不能算结课 |
| `course_completed` 衡量结课 | 后台确认满足课程要求且写入成功，按完成记录编号去重 | 点击、失败不计，前后端重发只计一次 |

分析平台拟用同名事件。内部去重键留在站内，不传身份和答案。分析采集按同意状态控制，默认、拒绝、撤回、跨域、超时重试、数据保留与平台接收均待实测。

**跟进。** 建议由课程负责人保存变更前 28 天基线，实际生效当天核对访问、渲染、规范页、内链和练习功能，每周复核入口、使用、完成、复访及同类页面，每月复查需求与目录引用。任一结课失败先停推广排查，重复问题合并。第 7 天复查技术项，第 28、56 天分别看两个完整后窗，排除生效当天。无 GSC 时收录、点击和排名单列未知。未联网、未登录、未发布、未提交目录、未发信、未设调度。

## 安装版验证记录

以下为本地合成演练，所有数字限于样例。命令在安装根目录运行。项目在检查前为空，仅最终报告写入该目录。

```sh
cd "$HOME/.codex/skills/querygrove"
PROJECT=$(mktemp -d)
ls -la "$PROJECT"
cat SKILL.md references/{operations,run,start,research,signals,impact}.md modules/marketing/guide.md
cat modules/marketing/library/skills/{competitors,analytics}/guide.md modules/audit/local/audit/references/conversion/url-join-rules.md
python3 -B - <<'PY'
import pathlib,subprocess,json
run=lambda *args: subprocess.check_output(["python3","-B","scripts/run.py",*args])
info=json.loads(run("list"))
print(len(info["guides"]),len(info["tools"]))
for name,item in info["guides"].items():
    out=run("guide",name)
    assert out == pathlib.Path(item["path"]).read_bytes()+b"\n"
    print(name,len(out))
PY
for t in competitor-profiling free-tools directory-submissions marketing-loops conversion-tracking attribution competitors analytics; do
  python3 -B scripts/run.py marketing "$t" --project "$PROJECT" --bundled | python3 -B -c 'import json,sys,pathlib; j=json.load(sys.stdin); s=j["skills"][0]; print(s["name"],s["status"],s["entry"],j["context"]["status"]); assert s["status"]=="bundled" and pathlib.Path(s["entry"]).is_file() and j["context"]["status"]=="not_found"; print(s["delivery"])' || exit 1
done
```

- 入口列出 7 份指南和 14 个工具。首次逐字节比较因 CLI 多打印一个换行失败，以上修正后的断言全部通过。四份旧入口 `self-driving-seo`、`optimize-site-page`、`add-blog`、`wp-content-api` 各返回 11658、6064、7249、11512 字节。逐份读过，分别落实为监测计划、原页核查、补文前查重和禁止无授权 CMS 操作。未验证真实 CMS 功能。
- 六个补充主题均得到 `bundled`、`not_found`，定位至同一份 `references/operations.md` 的不同段落。另读取内置 `competitors` 与 `analytics` 专项。这里验证的是指南路由和人工应用，六项没有分别执行的业务脚本。仅做本次自查，未再委派独立审稿。

```sh
python3 -B scripts/run.py discover --seed '免费课程练习' --language zh-Hans --lens learning
python3 -B scripts/run.py signals --seed '免费课程练习' --profile learning --languages zh --as-of 2026-12-27
python3 -B scripts/run.py watch --baseline modules/audit/fixtures/watch_sample.json --dry-run
python3 -B scripts/run.py weekly --weeks modules/audit/fixtures/weeks_sample.json --brand-regex 'acme|akme'
python3 -B scripts/run.py impact --landing-pages examples/landing-pages.json
python3 -B -c 'import json; x=json.load(open("examples/landing-pages.json")); x["pages"]=[]; print(json.dumps(x))' | python3 -B scripts/run.py impact --landing-pages -
```

- 找词得 1 个种子和 2 个规则变体，全部 `verified_demand=false`。固定到 2026-12-27 回放生成 6 条检索式，未访问搜索结果。周报样例覆盖两周，非品牌点击 5、20。巡检 3 条均跳过网络，依次为正常、异常和缺数据。
- 落地页样例过滤 40 次直接访问，20 次自然会话中匹配 18 次，其中 3 次含 `lesson_completed`，另 2 次落地页未知。它是课节样例，不能代替整门课程。修复前去掉 GSC 页面表后 20 次全未匹配，`review_mapping=true`，输出缺少独立的关键事件总量。缺表时不可据此判断映射错误或完成数为零。

```sh
python3 -B - <<'PY' | python3 -B scripts/run.py impact -
import json
d=json.load(open("examples/impact.json"))
d.pop("property")
d.pop("final_through")
d["site"]="learn.example"
c=d["changes"][0]
c.pop("windows")
c.update(id="course-v2",url="https://learn.example/course/")
e=dict(period="after",source="ga4",zone="America/Los_Angeles",channel="Organic Search",name="course_completed",count=3,confirmed=True)
c["events"]=[e,e,dict(e,count=8,channel="Direct"),dict(e,count=9,confirmed=False),dict(e,source="manual",count=5)]
print(json.dumps(d))
PY
python3 -B - <<'PY'
import json
from collections import Counter
rows=json.load(open("examples/landing-pages.json"))["landings"]
org=[r for r in rows if r["channel"]=="Organic Search"]
totals=[sum(r[k] for r in org) for k in ("sessions","key_event_sessions")]
assert totals == [sum(r[k] for r in rows)-sum(r[k] for r in rows if r["channel"]=="Direct") for k in ("sessions","key_event_sessions")] == [20,3]
print("organic, lesson event sessions",totals)
def grade(v):
    if v is None: return "请选择一个选项"
    if v not in ("A","B"): return "选项无效"
    return "正确" if v=="A" else "再看例题后重试"
assert [grade(v) for v in ["A","B",None,"C"]]==["正确","再看例题后重试","请选择一个选项","选项无效"]
events=[("x","click",1),("y","failed",1),("z","saved",1),("z","saved",1),("w","saved",0)]
saved={k for k,s,_ in events if s=="saved"}
send={k for k,s,ok in events if s=="saved" and ok}
assert saved=={"z","w"} and send=={"z"} and Counter(k for k,s,ok in events if s=="saved" and ok)=={"z":2}
print("grade 4/4; distinct saved, eligible",len(saved),len(send))
PY
```

- 移除 GSC 窗口后，独立复盘保留自然渠道已确认事件 3 和人工汇总 5，未相加。完全重复汇总只保留一次，直接访问与未确认事件被过滤。搜索表现仍为 `waiting_for_data`、`comparison=null`。示例中的资源名由脚本默认构造，不代表实际连接。
- 独立重算课节样例得到 `[20,3]`。自写的内存规则验证 4 类判题输入，成功保存 2 条不同完成记录，仅 1 条满足示例分析同意条件。此项只演练规则，未测试真实站点、事件接收或界面。


## 修复后复测

把同一份页面表置空并省略 GSC 资源后，脚本单独返回 analytics_only，仍显示 20 个自然搜索会话、3 个含指定事件的会话和 15% 的比例，未报映射警告，未虚构 GSC 点击。保留两侧数据时，页面匹配组仍是 3/18。两种口径分别验证。