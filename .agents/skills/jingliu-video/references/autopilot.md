# 多 Agent 创作接口

需要镜流含多 Agent 功能的新版本，以及用户配置的文本、视觉、ASR API。默认 DeepSeek Flash；视频仍走本机 H3。模型与预算可在网页配置，Key 不通过读取配置接口返回。不要求把 Key 粘贴到聊天中。

命令均为 Python 标准库，仓库根目录和独立技能均包含入口。`--base` 放在子命令前：

```bash
python scripts/jingliu_autopilot.py --base http://127.0.0.1:7861 config
python scripts/jingliu_autopilot.py create --project <参考项目ID> --idea "用户的模糊想法" --topic "主题" --seconds 30 --shots 5
python scripts/jingliu_autopilot.py wait --project <返回的子项目project_id> --run <返回的任务id>
```

`create` 创建独立子项目，复制所选参考素材，原项目不变。无声视频用 `--audio silent`；默认本地配音。输出中的 `brief` 是待用户确认的完整想法，`brief_version` 用于防止陈旧确认。展示标题、完整想法、风格、观众、结尾、假设、逐项需求及固定时长/画幅给用户；用户调整后存成 JSON：

```bash
python scripts/jingliu_autopilot.py confirm --project <project_id> --run <id> --version <brief_version> --file <用户确认后的brief.json>
python scripts/jingliu_autopilot.py wait --project <project_id> --run <id> --timeout 10800
python scripts/jingliu_autopilot.py get --project <project_id> --run <id>
python scripts/jingliu_autopilot.py resume --project <project_id> --run <id>
python scripts/jingliu_autopilot.py cancel --project <project_id> --run <id>
```

`wait`：done=0，needs_attention=3，cancelled=4，awaiting_confirmation=5，interrupted=6，timeout=124。等待超时不取消后台工作，不重复创建任务。中断后用同一 ID resume；预算不足时让用户调整网页预算，再继续。达到审阅返工上限后保留反馈，不私自降低阈值。

只有 `done` 且存在 `delivery.file` 才是通过全部检查的成片。用已有 `jingliu.py download --id <project_id> --path <delivery.file> --out <目标>` 下载。`export` 只是候选片；`reports` 给出逐项需求、岗位检查、观众评分、实际媒体测量与反馈。分数来自模型，抽帧不能证明逐帧口型一致；ASR是逐镜文本核对，不是逐字强制对齐。测试替身不代表真实LLM/H3验收。

主要 HTTP 路径（写操作带 `X-Studio-Request: 1`）：

- GET/POST `/api/autopilot/config`；POST `/api/autopilot/check`。
- GET/POST `/api/projects/{project}/autopilot/runs`。
- GET `/api/projects/{project}/autopilot/runs/{run}?after=0` 返回 run/events。
- POST `.../{run}/confirm`：`{"version":"brief_version","brief":{...}}`。
- POST `.../{run}/resume` 或 `cancel`，请求体 `{}`。
- POST `.../{run}/style`：`{"scope":"project"}`；只有用户希望跨项目共用时才设 `global`。
- GET/POST `/api/projects/{project}/autopilot/memory`，DELETE `.../memory/{id}`。

公用记忆只是同一本机工作区内共用；项目记忆不跨主题隐式泄漏。同主题风格包必须显式选择，可用 `create --style <风格记忆ID>`；网页还可选择是否继承来源项目同主题记忆。观看历史来自实际审阅或用户导入；初始12类准则不是观看记录，不声称拥有未导入的大量真实历史。

详细文档在仓库 `docs/autopilot.md`，EXE 也携带此文档。

## 实际观看参考视频

新版本可从真实参考短片积累观众经验，不限于手工笔记。先使用已有上传命令把用户选择的1–120秒视频导入本机项目，再准备sources数组JSON：

```json
[{"file":"assets/<上传返回的UUID>.mp4","name":"作品名称","provenance":"实际作品链接或授权样片来源"}]
```

```bash
python scripts/jingliu_autopilot.py learn --project <项目ID> --file sources.json --topic "科普" --scope project
python scripts/jingliu_autopilot.py learning --project <项目ID>
python scripts/jingliu_autopilot.py wait --project <项目ID> --run <观看任务ID>
```

每批最多20段；使用同一预算、继续和停止接口，不启动H3。默认转写音频，`--no-audio`可关闭；无实际音频证据时音画分数必须为空。结果含真实媒体SHA256、对应抽帧时间戳、模型评分和经验。学习任务done仅表示经验写入完成，不存在视频delivery。范围默认项目专属，只有用户希望本机跨项目共用时才用global。提示词发送范围与视频创作相同：所选画面、可选音轨发送到用户配置的服务商。
