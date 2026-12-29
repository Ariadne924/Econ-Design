# Econ Design

**从论文原文追溯实证研究设计。** 一个可离线运行的 Codex Skill，适用于经济学、金融学和公司金融。给定研究主题或 X → Y，找到候选论文，把方法、口径与证据分别保存，供下一次选题、复现和写作复用。

Local-first, bilingual evidence extraction for empirical research. The Python CLI runs without model credentials. [Agent instructions](.agents/skills/econ-design/SKILL.md) · [Adapters](.agents/skills/econ-design/references/sources.md) · [Evidence protocol](.agents/skills/econ-design/references/evidence.md)

## 先试一个例子

需要 Python 3.10+，建议 3.12。在项目根目录执行下列命令，纯文本演示无需第三方依赖或联网。

```sh
python demo.py
python -m unittest discover -s tests -v
```

演示把同一篇虚构文献的 Zotero 元数据、有方向的关系和分两页的中文正文合并，复用一次索引，然后导入预先核对的 9 条模拟记录。每次运行都在 `.econ-design/demo-*/` 新建独立数据库、对照表 comparison.csv 和引文 evidence.jsonl。示例中的原文明确说没有使用工具变量，可以用它检查模型是否误读了否定句。演示用的 hit ID 只适用于全新的演示库。

| 字段 | 示例核对结果 | 证据位置 |
|---|---|---|
| 变量定义 | 研发支出除以期初总资产，结果变量为下一年度新增借款比例 | 第 1 页 #1、#4 |
| 公式 | RD = RnD_t / Assets_t-1 | 第 1 页 #3 |
| 理论机制 | 信息不对称渠道，理论假说 | 第 1 页 #6 |
| 数据来源 | 虚构 DemoPanel，2012–2020 年 | 第 1 页 #7 |
| 控制变量 | 规模、盈利能力、杠杆率、现金持有 | 第 2 页 #8 |
| 计量模型 | 企业与年份固定效应，按企业聚类 | 第 2 页 #9 |
| 识别策略 | 条件相关性，作者明确未采用 IV | 第 2 页 #11 |
| 稳健性 | 分母改用营业收入 | 第 2 页 #12 |

## 在 Codex 中使用

在 Codex 打开项目根目录。要给其他项目复用，复制整个 `.agents/skills/econ-design/` 到目标项目的 `.agents/skills/` 下，保留 econ-design 文件夹。可选依赖安装在自己的虚拟环境中。

```sh
python -m pip install -r requirements.txt
```

仅处理 PDF 时只需 pypdf，读取官方 Parquet 分片时只需 pyarrow。无文本层的 PDF 需先做 OCR。没有模型服务或 Zotero 也能处理本地 TXT、Markdown、JSON、CSV。

> $econ-design 比较研发强度与未来借款融资的文献。先复用已核验结果，区分借款存量和新增流量、分母与滞后期。只对未解决的口径提取原文，每篇给出处和缺口，不把预测关系写成因果效应。

## 自己运行

默认在工作目录建立私有 SQLite 库。设置环境变量 ECON_DESIGN_DB 到持久化路径即可跨项目复用，或在子命令前加 `--db PATH`。以下例子在新的研究库中运行。按实际返回结果替换文献、文档和摘录编号。

```sh
python .agents/skills/econ-design/scripts/econ.py --help
python .agents/skills/econ-design/scripts/econ.py find "innovation"
python .agents/skills/econ-design/scripts/econ.py els "innovation debt" --limit 5
python .agents/skills/econ-design/scripts/econ.py show 1
python .agents/skills/econ-design/scripts/econ.py attach paper.pdf --paper 1
python .agents/skills/econ-design/scripts/econ.py pack --paper 1 --field definition --budget 1800
python .agents/skills/econ-design/scripts/econ.py scan "scaled by" --paper 1
python .agents/skills/econ-design/scripts/econ.py stats --paper 1
python .agents/skills/econ-design/scripts/econ.py audit 1 --file paper.pdf
```

`attach` 也能通过 --title、--year 和 --doi 直接新建题录。多篇文献可用 `batch manifest.csv`，清单列为 path,title,year,doi 或 path,paper。只读取清单所在目录及子目录。导入前核对论文版本。

## 数据流与成本

| 模块 | 行为 | 复用方式 |
|---|---|---|
| catalog.py | DOI、来源键、规范化标题与年份去重，冲突 DOI 分开 | papers、origins、edges |
| sources.py | 解析来源、缓存检索响应、按 X → Y 流式筛选分片 | cache、已入库关系 |
| evidence.py | 文件哈希、分页、双语规则、原文偏移、复核历史 | docs、pages、hits、reviews |
| econ.py | 限长摘录、片段回查、统计和导出 | CSV、JSONL、按版本对照表 |

- 先查已核验记录。相同文件再次导入直接复用。默认 pack 按字段轮取，每个字段至多 2 条，序列化后总计至多 3,200 个字符。这个上限不是精确 Token 数。若候选为空，可换词、放宽预算或查指定页面。
- 规则只负责定位，导出的 rule_cues 提供字面线索。模型仅在需要语义判断时查看有限摘录。用 `review notes.json --by llm:codex` 存为 proposed，研究者核对后用 `review checked.json --by researcher` 存为 confirmed。记录格式见 [核验协议](.agents/skills/econ-design/references/evidence.md)。角色依赖自报，不提供身份认证。
- 用 `matrix comparison.csv` 比较八类字段，`export evidence.jsonl` 导出逐条证据，默认只显示人工确认内容。草稿对照表可加 --include-proposed。所有导出需要新文件名。摘要、图谱边和模型推断均不自动升级为原文事实。
- `audit` 校验源文件字节与已存摘录位置。原始排版、上下标、跨页表格、否定句和引用他人结论需对照 PDF。不同版本按文件哈希区分。统计以本库去重论文数为单位，不代表总体覆盖率。

## 来源与边界

| 来源 | 入口 | 适用范围 |
|---|---|---|
| [Economics Literature Search](https://paulgp.com/econlit-pipeline/) | els | 公开检索接口，题录、命中片段、获取及复现链接 |
| [Causal Claims in Economics](https://github.com/prashgarg/CausalClaimsInEconomics) | fetch-claims、claims | Garg & Fetzer (2026) 的有向关系与方法标签，支持本地 Parquet 和 CSV |
| [Undermind](https://www.undermind.ai/) | Codex 连接器检索后 import undermind | 语义补检及工作区引文键，不要求付费深搜 |
| [Zotero](https://www.zotero.org/support/dev/web_api/v3/basics) | zotero、import zotero | 只读本地接口，或 CSL JSON、API JSON 导入 |

只有 els、zotero 和 fetch-claims 三个 Python 命令发起请求。Undermind 通过宿主连接器单独调用。脚本不上传论文，不自动启动模型或子代理。研究数据库包含明文全文和查询记录，请放在私有目录，仅提交程序和虚构样例。发布前检查暂存文件。MIT 仅覆盖本项目原创代码和示例，第三方论文、数据库、服务及其许可各自独立。
