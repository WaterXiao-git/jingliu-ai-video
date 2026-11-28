# 多 Agent 自动创作

创作室将“模糊想法 → 用户确认 → 团队制作 → 独立审阅 → 定向返工 → 交付”接到镜流引擎。新增能力使用 Python 标准库和工作台已有依赖，无需额外 Agent 框架。视频仍由本机 H3 生成，云端模型负责策划和视觉审阅。

## 第一次使用

1. 按原安装教程部署镜流，完成模型许可确认。FFmpeg/FFprobe 用于媒体处理，Windows 中文系统语音用于本地配音。
2. 建立项目，在“角色与场景”上传需要固定的角色、院徽或场景参考图，填写描述和角色声线。已有项目可以直接作为参考来源。
3. 打开 **多 Agent 创作 → 模型与预算**，填写 API Key。文本、视觉和 ASR 默认复用 `DEEPSEEK_API_KEY`，也可以分别填写不同 Key 和服务。
4. 点“检查连接与模型列表”。这只检查连接与模型 ID；视觉与 ASR 的实际能力在正式制作中验证。
5. 输入创意、主题、时长、镜头数和声音，选择参考素材和风格。点击“拓展想法”。系统创建**独立子项目**并复制所选素材，原项目保留。
6. 阅读创意顾问给出的完整想法与假设，在表单中修改想法、风格、受众、结尾及逐项验收要求。点击 **确认需求，开始自动制作**。确认前不会生成图片或视频；确认后需求冻结，后续所有评估都对照这一版。
7. 在“团队与审阅”查看任务、通信、量化评分、逐项需求证据和返工反馈。浏览器关闭不影响后台执行；工作台重启后从检查点继续。
8. 全部检查通过才显示“合格交付”。未通过的候选片可以预览，但不会被当作合格作品。达到预算或返工上限时停下并保留成果。

## 团队如何配合

```mermaid
flowchart TD
  Idea[模糊想法] --> Expand[创意顾问]
  Expand --> Confirm[用户确认完整需求]
  Confirm --> Director[总导演拆镜与风格圣经]
  Director --> Writer[编剧 + 监督员]
  Director --> Camera[摄影运镜 + 监督员]
  Director --> Scene[美术场景 + 监督员]
  Writer --> Merge[导演整合冲突与团队消息]
  Camera --> Merge
  Scene --> Merge
  Merge --> Continuity[衔接剪辑 + 监督员]
  Continuity --> Sound[声音字幕 + 监督员]
  Sound --> Local[镜流串行生成与合成]
  Local --> Evidence[真实抽帧 解码 媒体测量 ASR]
  Evidence --> Groups[五组独立成片评估器]
  Groups --> Final[导演逐项核对 + 独立观众]
  Final -->|全部通过| Deliver[交付并积累项目经验]
  Final -->|有问题且有预算| Rework[按岗位和镜头定向返工]
  Rework --> Local
  Final -->|达到上限| Stop[保留候选片和反馈]
```

各 Agent 有独立角色提示、输入、交付文件和监督员上下文，可共用经济模型。编剧、摄影、美术并行提出方案；导演查看所有提案解决冲突，避免互相覆盖。衔接与声音接收整合后的方案。结构化消息形成可见通信日志，模型不执行任意 shell，不读其他项目，也不能自行改变验收标准。

GPU 任务通过原队列串行执行。角色/场景统一参考图先生成，再用于各镜首帧。`match` 衔接提取前镜实际末帧作为下镜首帧。重做某镜会使后续依赖此镜的 match 链失效，其余镜头复用。所有参考图和交付都在项目自己的目录中。

## 模型与费用

默认值按 2026-11-29 的 DeepSeek 官方文档设置，模型 ID 和兼容地址可改：

| 用途 | 默认 | 替代接口 |
| --- | --- | --- |
| 创意、导演及专业岗位 | `deepseek-flash` | OpenAI 兼容 `/chat/completions` + JSON Output |
| 成片评估、独立观众 | `deepseek-flash`，真实图片输入 | 支持 `image_url` 数据 URL 的视觉模型 |
| 实际音频核对 | `https://api.deepseek.com/v1/tools/asr` | OpenAI 兼容 `/audio/transcriptions`，填完整 URL 和模型 ID |
| 图像、镜头、配音、合成 | 已有本地工作流 | 沿用镜流部署 |

默认关闭 DeepSeek thinking，减少延迟和输出 Token；可以在 `config.json` 对应模型设置 `thinking: true`。V4 Pro 当前不支持视觉，不应直接替代视觉岗位。官方依据：[模型与价格](https://api-docs.deepseek.com/quick_start/pricing/)、[JSON Output](https://api-docs.deepseek.com/guides/json_mode/)、[视觉输入](https://api-docs.deepseek.com/guides/vision/)、[ASR](https://api-docs.deepseek.com/guides/asr/)。

单任务有 API 次数、Token、估算美元、本地生成次数和返工轮数上限。发出调用前预留输入与最大输出费用，有实际 usage 时再结算；失败请求或无 usage 时保守保留预留额度。根据自己实际单价填写计价，估算不等同提供商账单。剩余预算不足时会提前停下，提高预算后可继续。已有交付按输入哈希缓存，不重复付费生成相同方案。

可在启动前设置环境变量 `DEEPSEEK_API_KEY`，或在网页填 Key。文件中的 Key 保存在工作台**数据目录**的 `autopilot/secrets.json`，不回显、不进入项目日志或 EXE。“清除本机保存的 Key”只删除该文件里的 Key，环境变量需自行移除。远程地址要求 HTTPS，本机兼容服务支持 HTTP；鉴权请求不跟随重定向。

云端模型收到本次需求、显式选中的记忆与参考图、启用时检索的公开评价案例、成片审阅抽帧；ASR 收到逐镜音频片段。没有独立的遥测、后门或作品上传服务器。不得用纯文本模型冒充看过实际画面。

## 验收规则与实际边界

最终检查使用实际导出的 MP4。FFmpeg 全流解码；FFprobe 检查时长、画幅和流起始时间。每镜起/中/末帧及全片均匀时点组成带镜号和时间戳的联系表，交给视觉评估器。带台词时实际音轨逐镜送 ASR，导出器记录实际配音与字幕时间清单。

| 检查 | 通过条件 |
| --- | --- |
| 冻结需求 | 导演和观众分别逐项检查 R1…Rn，全部满足且有观察证据 |
| 工程质量 | 编剧、摄影、美术、衔接、声音五组评估全部通过 |
| 量化观感 | 完整度、观感、连续性、节奏、音画五项各达阈值，默认80分 |
| 技术 | 可完整解码，时长误差≤150ms，画幅正确；有台词时有音轨和时间清单 |
| 台词 | ASR 归一化文本相似度≥75%，配音/字幕不越界 |
| 独立性 | 观众不接收导演或各监督员的结论；不能因预算用完降格放行 |

评分是模型判断。ASR逐镜匹配、配音时间清单及流起始差不等于逐字强制对齐，抽帧也不证明逐帧口型正确或所有帧均无缺陷。明确要求精确口型且缺少专门证据时，应判未满足。生成模型无法保证每次保持院徽文字和人物造型，审阅与返工用来发现偏差。反馈定位到专业岗位和镜头；达到上限后保留失败原因，不无限循环。

## 工作区与分层记忆

```text
<工作台数据目录>/
  autopilot/config.json             # 地址、模型、预算，不含Key
  autopilot/secrets.json            # 本机Key，禁止分发
  autopilot/memory.sqlite3          # 本机共用/项目记忆
  projects/<独立项目ID>/
    assets/                        # 项目自有参考图
    renders/                       # 片段、成片、字幕、实际时间清单
    autopilot/<任务ID>/
      run.json                     # 状态、预算、检查点
      confirmed-brief.json         # 冻结需求
      plan.json                    # 初版方案与风格圣经
      events.jsonl                 # 分派、通信、评估、反馈
      agents/<岗位>/<哈希>.json     # 独立交付缓存
      revision-0/evidence/         # 实际抽帧、ASR与媒体检测
      revision-0/review.json        # 此版完整评估
      revision-1/                  # 返工版本独立保留
```

- **本机共用**：只在同一工作台数据目录内共用，不是互联网社区。用户主动保存的共用偏好可以作用于新项目；项目内容不会自动提升到共用范围。
- **项目专属**：新创作只有显式勾选“继承本项目同主题记忆”才会复制快照；不同主题不读取项目旧内容。
- **风格包**：作品通过后可保存为项目风格，或主动发布为本机共用风格。新任务必须显式选中且主题一致才继承，库里有风格并不代表自动套用。
- **预置公开经验**：附带FETV的619组提示词、2476个生成视频人工评价、7428次评价记录（每视频三人），约0.5MB，不下载原视频或模型。保留原始1–5分和细粒度1–3分，包含静态质量、时序质量、内容对齐；没有音频/口型标注。与私人记忆数据库分开，默认启用，可在“模型与预算”关闭。确认需求时按中英文分类词与类型关联选择最多3组案例并冻结快照，供导演和独立观众参考。类别翻译和类型关联是检索辅助，不是新增人工标注；历史评分不会替代本片验收。[署名、许可、固定来源与复现](third-party/FETV.md)。
- **个人观看经验**：真实作品审阅通过后积累项目经验。用户可批量导入自己实际观看的作品记录，每次最多2000条，再按主题与类型检索相关经验。另有12类创作评价准则，明确标注为准则，不冒充观看记录。
- **实际观看学习**：在“偏好与经验”选择1–120秒的参考视频并填写来源，每批最多20段、总上传500MB。系统完整解码、抽帧、可选转写音轨，通过视觉模型生成时间戳观察、评分和经验，保存实际文件SHA256以追溯/去重。学习不生成新视频或加载H3，使用相同的预算与中断恢复。未提供实际音频证据时，音画评分为空，不假装听过音轨。
- 记忆可查看和删除。等待确认、中断或需要处理时，自动创作仍锁定自己的项目；停止后才允许手动编辑，防止恢复时镜头错位。

预置公开人工评价是外部参照，不能宣称Agent重新观看过这些视频，也不代表用户的私人观看历史。完整短剧风格与个人偏好仍通过实际积累或导入获得；参考包也不等于经过专门训练的质量模型。要接入专用质量模型，可替换视觉服务，但不能用模型名字代替训练和验证。

确认新视频需求时，会按主题、类型和关键词从经验库检索最多8条摘要。公用经验可跨主题迁移，项目私有经验只能用于对应项目和主题，且来源项目的私有记忆仍需用户明确选择继承。检索考察有界候选集，发送到模型的是摘要而不是完整历史；不重新训练模型权重。

观看记录导入文件是 JSON 数组：

```json
[{"scope":"global","kind":"viewing","topic":"科普","name":"实际观看过的作品",
  "content":{"source":"作品URL或观看笔记来源","genre":"科普",
             "lessons":"实际观察：首秒提出问题；图表停留充分；结尾回扣问题。",
             "scores":{"pacing":88,"aesthetics":85}}}]
```

## Agent / CLI 接入

在仓库根目录运行；EXE 缓存包含同一脚本：

```powershell
python scripts/jingliu_autopilot.py config
python scripts/jingliu_autopilot.py create --project <参考项目ID> --idea "机器人收到神秘信号" --topic "动画" --seconds 12 --shots 3 --audio silent
# create返回新的project_id和任务id；后续必须使用返回的子项目ID
python scripts/jingliu_autopilot.py wait --project <project_id> --run <id>
# 把brief存为已由用户审阅修改的JSON，使用返回的brief_version显式确认
python scripts/jingliu_autopilot.py confirm --project <project_id> --run <id> --version <brief_version> --file confirmed.json
python scripts/jingliu_autopilot.py wait --project <project_id> --run <id> --timeout 10800
python scripts/jingliu_autopilot.py get --project <project_id> --run <id>
python scripts/jingliu_autopilot.py resume --project <project_id> --run <id>
python scripts/jingliu_autopilot.py cancel --project <project_id> --run <id>
```

`wait` 退出码：合格交付0，需要处理3，已取消4，等待需求确认5，中断6，超时124。超时不取消后台。已有 `scripts/jingliu.py download` 可下载 `delivery.file` 和 `delivery.subtitle`。未通过时只有候选 `export`，没有合格 `delivery`。

| 方法 | 路径 | 功能 |
| --- | --- | --- |
| GET/POST | `/api/autopilot/config` | 脱敏配置/保存模型、Key与预算 |
| POST | `/api/autopilot/check` | 连接与模型列表 |
| GET | `/api/autopilot/experience` | 公开评价包的来源、许可、校验值与数量；`?case=0`查看原始案例评分 |
| GET/POST | `/api/projects/{project}/autopilot/runs` | 列出/创建独立创作 |
| GET | `.../runs/{run}?after=0` | 状态和增量通信 |
| POST | `.../runs/{run}/confirm` | `{"version":"brief_version","brief":{...}}` |
| POST | `.../runs/{run}/resume`、`cancel` | 继续/停止 |
| POST | `.../runs/{run}/style` | `{"scope":"project或global"}` 保存风格 |
| GET | `.../runs/{run}/evidence/{revision}/contact-00.jpg` | 实际联系表 |
| GET/POST | `/api/projects/{project}/autopilot/memory` | 读取/保存/批量导入 |
| GET/POST | `/api/projects/{project}/autopilot/learning` | 列出/开始实际参考视频观看批次 |
| DELETE | `.../memory/{id}` | 删除可见记忆 |

沿用本机访问限制与 `X-Studio-Request: 1` 防护，不提供任意文件读取或模型 shell 执行。现有部署 Skill 继续负责模型部署，自动创作不会重装模型。

记忆列表默认每页200条，可用`?limit=200&offset=200&kind=viewing`分页/筛选。实际观看的检查点使用`learning.json`，不会混进创作任务列表。使用`jingliu_autopilot.py learn --project <项目> --file sources.json --topic <主题>`开始批次，sources文件是包含`file`、`name`、`provenance`的数组；`learning --project <项目>`可列出批次。学习任务同样可用get/wait/resume/cancel，但没有视频delivery。

## 测试

```powershell
python -B -m unittest discover -s tests -v
node --check studio/web/autopilot.js
```

集成测试使用真实 HTTP 工作台与模型协议测试服务，验证确认门槛、隔离、记忆、预算恢复、独立审阅和定向返工。FFmpeg 可用时实际编码、抽帧并完整解码。LLM/H3 使用明确的测试替身，不能把测试结果称为已用用户尚未填写的 API Key 生成过 AI 成片。填写 Key 后应先用快速短片实测模型质量、生产耗时和 H3 一致性。
