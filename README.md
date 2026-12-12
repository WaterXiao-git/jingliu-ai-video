<p align="center">
  <img src="docs/assets/jingliu-logo.png" alt="镜流 Jingliu Logo" width="144">
</p>

<h1 align="center">镜流 · Jingliu</h1>

<p align="center">在自己的电脑上，把剧本、角色参考图和分镜制作成 AI 短剧。</p>

<p align="center">
  <a href="https://gitee.com/xiao-ming-jun/jingliu-ai-video/tags"><img src="https://img.shields.io/badge/version-0.1.4-8062DE" alt="版本 0.1.4"></a>
  <a href="https://github.com/WaterXiao-git/jingliu-ai-video/actions/workflows/checks.yml"><img src="https://github.com/WaterXiao-git/jingliu-ai-video/actions/workflows/checks.yml/badge.svg" alt="GitHub 自动检查"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-6FE3B7" alt="应用源码 MIT 许可"></a>
</p>

<p align="center">
  <a href="#快速开始">快速开始</a> ·
  <a href="#生成第一条视频">第一条视频</a> ·
  <a href="#制作自己的短剧">使用教程</a> ·
  <a href="#交给-agent-部署">Agent 部署</a> ·
  <a href="#常见问题">常见问题</a> ·
  <a href="https://gitee.com/xiao-ming-jun/jingliu-ai-video/issues">社区交流</a>
</p>

## 本地生成与 API 费用

**把仓库链接交给 Agent、导入 Skill 或打开 EXE，都不代表模型已经装到电脑上。** 首次使用仍需在目标电脑完成配置检查、模型与依赖安装，以及真实出片验证。EXE 包含部署程序和工作台，视频模型权重需要另外下载。

| 环节 | 执行位置与费用 |
| --- | --- |
| H3 视频镜头生成 | 默认由用户本机 ComfyUI 和已安装权重执行，不调用 Gitee AI 云端视频资源包 |
| 剧本、视觉审阅与语音转写 | 本地编剧可选 Ollama；多 Agent 使用用户配置的 API 时，相关服务商可以收费 |
| 配音、字幕与成片 | 选择本地中文系统声线时在本机处理；联网声线需要另行联网 |

**本地部署未完成时，Agent 应停在部署或排障步骤，不能擅自改用其他云端视频工具。** 配置不足可以推荐替代平台；实际使用付费云端视频前，应说明服务商、素材发送范围与预算，并取得用户明确授权。Gitee 仓库是源码来源，与 Gitee AI 视频服务的额度分别计算。

只给 Agent 仓库链接时，请同时要求它遵循根目录的 [AGENTS.md](AGENTS.md)，先使用 [本地部署 Skill](.agents/skills/ai-video-deployer/SKILL.md) 检查和安装，再使用 [视频操作 Skill](.agents/skills/jingliu-video/SKILL.md) 制作。如果 Agent 运行在云端、不能操作你的电脑，它应说明这一限制并提供本机启动步骤。

## 你可以用镜流做什么

镜流把本地 AI 视频工作流整理成可视化工作台。安装工具检查机器并准备运行环境，创作页面负责管理项目、生成镜头和导出成片。

| 功能 | 使用方式 |
| --- | --- |
| 检查电脑 | 查看显卡、显存、内存、驱动和目标磁盘空间，获得安装建议 |
| 自动部署 | 按确认的计划下载依赖和模型，校验文件，验证真实出片 |
| 剧本与拆镜 | 手动填写分镜，或通过可选的本地 Ollama 编剧模型生成草案 |
| 角色与场景 | 保存参考图、角色描述和配音声线，供不同镜头复用 |
| 分镜制作 | 设置首尾帧、动作提示词、时长与生成规格，预览和重试镜头 |
| 生成队列 | 查看任务进度、错误和生成历史，逐个处理镜头 |
| 成片与导出 | 拼接镜头，添加配音和字幕，导出 MP4 与 SRT |
| 新手引导 | 在页面中跟随提示，用内置「月台机器人」项目完成练习 |
| 多 Agent 创作 | 创意确认后，导演协调编剧、摄影、美术、衔接和声音，审阅失败时定向返工 |
| 偏好与经验 | 本机共用/项目记忆、同主题风格包、可导入的真实观看记录 |

视频引擎使用 **ComfyUI + MiniMax H3**，成片处理使用 **FFmpeg**。本地编剧使用可选的 **Ollama + Qwen2.5 7B**。中文离线配音使用 Windows 已安装的中文系统声线，另保留联网 Edge TTS 声线供选择。具体版本与文件校验值随仓库固定。[部署清单](deploy/deploy-spec.yaml)

### 多 Agent 自动创作（预览版）

使用 **0.2.0-preview.1** 或更新版本：[Gitee 预览版下载](https://gitee.com/xiao-ming-jun/jingliu-ai-video/releases/tag/v0.2.0-preview.1) · [GitHub 下载镜像](https://github.com/WaterXiao-git/jingliu-ai-video/releases/tag/v0.2.0-preview.1)。下面的旧版 Windows 下载仍保留给原有逐镜工作流用户。

打开 **多 Agent 创作 → 模型与预算**，填写 API Key，再输入模糊想法。创意顾问会先补全需求，等你确认后，团队才开始在独立项目中生成参考图、镜头、配音和字幕。导演逐项核对，独立观众看实际抽帧并结合媒体检测与 ASR 审阅；未通过会定向返工，达到预算上限则保留候选片和反馈。

默认选用可修改的 DeepSeek Flash 文本与视觉接口，原有本地工作流继续负责视频生成。支持预算限制、中断恢复、项目隔离和分层记忆；个人观看经验可积累或导入。[完整使用说明与接口](docs/autopilot.md)

源码及 **0.2.0-preview.2** 新增实际参考视频学习：在“偏好与经验”选择短片，完整检测、抽帧和可选转写后，保存有媒体校验值与时间戳观察的记录。每批最多20段，支持去重、预算暂停和继续；按主题/类型检索经验，项目私有记录保持隔离。[GitHub 新预览包](https://github.com/WaterXiao-git/jingliu-ai-video/releases/tag/v0.2.0-preview.2)。

**0.2.0-preview.3** 预置 FETV 的 **2476个生成视频人工评价、7428次评价记录**（约0.5MB），让观众有可追溯的初始质量参照。保留原始评分，不冒充私人观看历史或音画证据；默认启用，可关闭，不需要下载原视频或模型。[数据署名与许可](docs/third-party/FETV.md) · [GitHub 最新预览包](https://github.com/WaterXiao-git/jingliu-ai-video/releases/tag/v0.2.0-preview.3)。

本地编剧默认使用 CPU，给视频模型留出显存。首次编剧需加载模型，请等待队列完成。

## 安装前先看配置

当前一键安装面向 **Windows x64 + NVIDIA 显卡**。已完成真实生成验证的机器为 **RTX 4060 Laptop 8GB + 16GB 内存**。

| 项目 | 当前准入与空间预算 |
| --- | --- |
| 系统 | Windows x64，已在 Windows 11 验证 |
| 显卡 | NVIDIA CUDA，标称 8GB 显存起，检测线为 8100 MiB |
| 内存 | 标称 16GB 起，系统可见内存检测线为 15 GiB |
| 驱动 | 支持 CUDA 13.x，安装器按 R580 及以上预检，并测试实际 CUDA 运算 |
| 新装视频工作流 | 目标磁盘建议预留 **35 GiB** |
| 同时安装本地编剧 | 目标磁盘建议预留 **45 GiB** |
| 复用兼容 ComfyUI | 建议 **3 GiB 起**，另为素材、镜头和成片留空间 |
| 网络 | 首次从国内来源下载依赖和模型，五个视频权重合计约 **21.7 GB** |
| 离线中文配音 | Windows 需已安装对应的中文系统语音包，默认使用中文女声 |

较长镜头和更高画质会增加显存、内存与生成时间。首次运行建议用 **试拍档、1–2 秒、单个镜头**。

生成队列可查看每次任务的分阶段耗时；连续视频任务短暂保温复用引擎，导出复用同项目未变化的标准化镜头。[性能记录与实机对照方法](docs/performance.md)

Doctor 支持在 Windows、Linux 和 macOS 上做只读检测。Linux、macOS 的一键部署仍待实机验收。配置不足或平台暂未支持时，检测报告会给出其他生成平台的选项。[检测规则与安装说明](docs/installation.md)

## 模型下载来源

五个视频权重和可选的 Qwen2.5 7B 编剧权重均从 **魔搭 ModelScope** 下载。安装器校验文件大小和 SHA-256，并复用校验通过的已有文件。

安装下载只允许清单中的国内分发域名，并检查每次跳转。出现境外跳转时会停止并提示。新的文字编码器使用 Comfy-Org 在魔搭发布的转换版本，原有已校验的编码器仍可复用。[逐项来源与验证方式](docs/installation.md#模型来源与校验)

Python 3.11.9 使用华为云镜像中的官方 NuGet 免安装包，普通 Python 依赖使用阿里云镜像，CUDA 13.0 版 PyTorch 使用上海交大镜像。固定版本的 ComfyUI 与插件源码随 Gitee 项目包提供，FFmpeg 从魔搭下载，Ollama 从 CNB 下载。[安装资源来源](docs/installation.md#程序与依赖的国内镜像)

## 快速开始

### Windows EXE（预览版）

希望少接触命令行时，可从 [Gitee 国内下载页](https://gitee.com/xiao-ming-jun/jingliu-ai-video/releases/tag/v0.1.5-preview.4) 下载 **Jingliu.exe**，或下载便携 ZIP 解压后使用；另有 [GitHub 下载镜像](https://github.com/WaterXiao-git/jingliu-ai-video/releases/tag/v0.1.5-preview.4)。单文件约 16 MB，包含工作台与部署程序，双击即可，无需预先安装 Git 或 Node.js。程序自动寻找已有部署；新电脑会自动选择空间充足的磁盘和空闲工作台端口，检测配置并准备计划。阅读许可、确认实际地区和预算后，点“一键安装并打开”。技术参数放在可选的“高级设置”中。

此 EXE 面向 Windows 10 / 11 x64，使用系统 .NET Framework 4.8 或更新的 4.x；视频生成仍需满足上面的显卡和内存要求。模型继续从清单中的国内来源下载，不包含在 EXE 中。已部署后再次双击，可自动打开上次使用的工作台。[EXE 使用说明、验证范围与构建方法](docs/desktop.md)

EXE 为未签名预览版，其他实体机器仍需验收。源码下载和脚本入口继续可用。

已通过 [EXE 启动到真实 H3、离线中文配音、字幕和 MP4 的功能验收](docs/acceptance/2026-11-24-win-exe/index.md)。安装验收使用明确标注的 4 步短镜头，正式生成默认仍为 20 步；启动耗时与生成耗时分别记录。

### 下载项目

从 [Gitee 主仓库](https://gitee.com/xiao-ming-jun/jingliu-ai-video) 的「克隆/下载」下载 ZIP，完整解压到有足够空间的磁盘。也可以在 PowerShell 中执行以下命令。

~~~powershell
git clone https://gitee.com/xiao-ming-jun/jingliu-ai-video.git
cd jingliu-ai-video
~~~

[GitHub 镜像](https://github.com/WaterXiao-git/jingliu-ai-video) 提供同一版本的代码与自动检查记录。

### 检查并安装

1. 双击项目根目录的 **打开镜流.cmd**。
2. 选择 **检查这台电脑**，查看检测结果和空间建议。
3. 检查通过后，再次双击启动文件，选择 **检查并安装**，按提示填写实际使用地区，阅读模型许可。
4. 查看安装目录、下载预算和计划编号，确认后开始安装。需要自动编剧时，选择同时安装 Ollama。
5. 等待依赖安装、模型校验和短镜头验证完成，脚本会打开工作台。

默认运行数据保存在项目下的 `.runtime`。缺少兼容 Python 时，脚本会提示下载官方 Python 3.11 到目标目录。首次安装时间取决于下载速度和机器性能。

安装完成后，桌面会出现 **打开镜流** 和 **关闭镜流** 两个快捷方式。以后双击 **打开镜流** 即可：启动器在后台启动工作台，确认可访问后自动打开浏览器。重复点击会复用同一工作区的服务；关闭浏览器后，任务仍可继续。结束使用时先等待生成任务完成，再点 **关闭镜流**，释放本启动器管理的服务。

工作台默认地址为 [http://127.0.0.1:7861/](http://127.0.0.1:7861/)，以实际安装配置为准。项目根目录的 **打开镜流.cmd** 也能启动默认 `.runtime` 环境。首次部署仍需完成上面的检查、下载与验证。

工作台先打开，视频模型在提交镜头时才加载。本机从桌面快捷方式启动到服务就绪实测约 **4.6 秒**；启动器自身路径约 **3.1 秒**，已有服务时约 **0.3 秒**（均不含浏览器自身启动时间）。视频引擎曾测到约 **88 秒冷启动**，后续还需加载权重和生成。实际速度随电脑和缓存状态变化。[测试范围与结果](docs/startup.md)

生成队列有任务时，可选择进入 **星光等待室**，按空格或点按画面，让小机器人跳过路障。小游戏默认不运行，打开后也需手动开始；任务结束会提示返回队列，离开等待室或切到后台会暂停。

<details>
<summary><strong>系统盘空间紧张，安装到其他磁盘</strong></summary>

在项目目录打开 PowerShell，把目标路径与地区代码替换成自己的实际情况。下面的 `CN` 表示中国。

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\setup.ps1 -Mode Check -Target "E:\JingliuRuntime"

powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\setup.ps1 -Mode Install -Target "E:\JingliuRuntime" -Region CN
~~~

同时安装本地编剧时，在安装命令末尾添加 `-WithOllama`。安装创建的桌面快捷方式会记住这个目标路径。此后也可使用相同目标路径启动。

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\setup.ps1 -Mode Start -Target "E:\JingliuRuntime"
~~~

</details>

<details>
<summary><strong>已经有 ComfyUI，希望复用模型和环境</strong></summary>

复用目录需包含兼容的 ComfyUI、`.venv`、所需自定义节点和五个匹配权重。安装器会检查依赖、真实 CUDA 运算和模型 SHA-256。

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\setup.ps1 -Mode Install -ReuseComfy "E:\ComfyUI" -Region CN
~~~

把目录和地区替换成实际值。已有文件是否可复用，以安装器的校验结果为准。[详细复用流程](docs/installation.md#复用原来的-comfyui)

</details>

## 生成第一条视频

用内置示例走完一次流程，再开始正式项目。

1. **导入练习项目**

   在首页点 **导入月台机器人示例**。也可以点右上角 **新手引导**，跟随页面提示操作。
2. **检查分镜**

   打开 **分镜制作**，确认示例已有首帧和动作提示词。首次保持短时长与试拍规格，点 **保存修改**。
3. **生成镜头**

   点 **生成这个镜头**，进入 **生成队列** 查看进度。模型首次加载需要等待，完成后回到分镜页播放片段。
4. **选择声音与字幕**

   打开 **成片与导出**，首次可以选择 **保留镜头原声** 或 **静音**，按需要开启字幕。
5. **导出并下载**

   选择 720p，启动导出，完成后下载 MP4。包含台词时，还可下载 SRT 字幕。

示例附带参考图和分镜参数。执行镜头生成后，可以预览真实的视频片段。生成任务按队列依次执行。

## 制作自己的短剧

### 写剧本并拆成镜头

在首页点 **新建项目**，选择竖屏 9∶16 或横屏 16∶9。在 **剧本与拆镜** 填写故事想法或已有剧本。

- 已安装本地编剧模型时，选择模型生成草案，检查剧情、角色与时长，再导入分镜。
- 手动制作时，在 **分镜制作** 新增镜头，分别填写画面、台词、提示词和时长。

一个镜头尽量表达一个明确动作。先做短镜头，确认角色外观与画面风格，再逐步增加内容。

### 准备角色与首尾帧

在 **角色与场景** 添加素材，上传 PNG、JPG 或 WebP 参考图，填写角色名称、外观描述和配音声线。

进入 **分镜制作**，把选定素材用作首帧。希望镜头有明确结束构图时，可以设置尾帧。尾帧留空时沿用首帧。需要固定人物造型时，使用确认过的角色参考图。

页面也提供 **生成草图**，通过 H3 短视频抽帧获得概念图，适合先试构图和方向。

### 描述画面如何运动

动作提示词包含主体、动作、环境与镜头运动。可以从下面这个简短例子开始。

~~~text
Fixed camera, a small friendly robot standing on a quiet train platform,
gently turns its head toward a warm signal light and blinks once.
Subtle body movement, soft blue ambient light, consistent character appearance.
~~~

在同一参考图上逐次调整动作，固定随机种子便于比较结果。每次修改后先保存，再生成。

| 生成规格 | 竖屏源尺寸 | 适用场景 |
| --- | --- | --- |
| 试拍 | 320 × 576 | 确认构图、动作和流程 |
| 标准 | 480 × 864 | 继续完善镜头 |
| 细节 | 768 × 1344 | 资源允许时提高细节 |

横屏规格交换宽高。成片导出支持 720p、1080p，并按项目画幅缩放裁切。源镜头的细节由生成规格决定。

### 配台词和声线

在镜头台词中按行填写角色名与台词，角色名和素材名称保持一致。

~~~text
小机器人：信号到了！
站长：我们出发吧。
~~~

在 **角色与场景** 为同名角色选择声线，在 **成片与导出** 选择 **按台词合成配音**。角色声线优先，其他台词使用导出时选定的默认声线。可选少年男声、青年女声等预设。

台词需要能在镜头时长内读完。配音提示语速过快时，缩短台词或增加镜头时长，然后重新导出。默认的「本地中文女声」使用系统语音，可离线运行，音色取决于已安装的 Windows 中文声线。中文男声需要对应的系统语音包；缺少时会提示。标注「联网」的少年、青年等 Edge 声线需要网络。角色素材中设置的声线优先。

### 拼接并导出

确认时间线中的镜头和顺序，进入 **成片与导出**。

| 声音来源 | 适用方式 |
| --- | --- |
| 项目音轨 | 上传已经准备好的配音或完整音轨 |
| 按台词合成配音 | 按角色台词生成声音 |
| 保留镜头原声 | 使用生成或导入片段自带的声音 |
| 静音 | 导出无声视频 |

选择导出分辨率和字幕选项，完成后下载 MP4 与可用的 SRT。需要重做某个镜头时，可以重新生成，或在历史片段中选择已有结果。

## 交给 Agent 部署

**使用 Codex：复制[完整本机安装指令](docs/codex-local-install.md#直接发给-codex-的指令)**，可直接发给对方 Codex。新版部署器提供 `readiness` 只读检查，区分模型未安装与待验证；真实视频验收会保留任务与样片记录。不要把“已拉取仓库”当作“已部署模型”。

将仓库链接和下面的任务发给具备本机终端权限的 Agent。

> 请拉取 https://gitee.com/xiao-ming-jun/jingliu-ai-video ，阅读仓库中的 ai-video-deployer Skill。先做只读硬件与磁盘检查，并用 Doctor 的 --network 逐项检查模型来源。给出安装位置、下载预算、可复用环境和配置差距。等我确认计划后，执行安装和真实视频验证，最后打开工作台并教我完成示例项目。

[Agent Skill](.agents/skills/ai-video-deployer/SKILL.md) 覆盖检测、安装计划、确认、部署与验证。[客户端接入说明](.agents/skills/ai-video-deployer/references/clients.md) 包含 Codex、WorkBuddy 与 DeepSeek Harness 的接入方式，其中后两者仍待实机验收。

### 交给 Agent 日常操作（部署完成后）

[jingliu-video Skill](.agents/skills/jingliu-video/SKILL.md) 覆盖部署后的创作全流程：创建项目、上传角色参考图、编写分镜、排队生成镜头、等待任务、配音导出与下载成片。技能自带 `scripts/jingliu.py` CLI（纯标准库），任何具备本机终端与 Python 3 的 harness（WorkBuddy、Codex、zcode 等）均可接入，接入方式见其 [references/clients.md](.agents/skills/jingliu-video/references/clients.md)。仓库根目录可直接运行 `python scripts/jingliu.py status`；独立技能包则先进入技能目录或使用绝对路径。发布页提供独立技能 ZIP，便携包也附带技能目录。修改角色保留未传字段；`wait` 用 0/3/4/124 分别表示完成/失败/取消/超时。配套 API 契约测试位于 `tests/test_jingliu_cli.py`（离线 mock，不依赖真实工作台）。

<details>
<summary><strong>开发者与 Agent 常用命令</strong></summary>

在仓库目录中使用 Python 执行。安装与启动使用 64 位 Python 3.11，命令默认采用 `.runtime` 作为目标目录。

~~~powershell
# 只读检查
python -B deploy/doctor.py

# 输出结构化结果，检查指定目标磁盘
python -B deploy/doctor.py --json --target "E:\JingliuRuntime"

# 检查依赖与全部模型下载入口
python -B deploy/doctor.py --network

# 生成安装计划，地区代码按实际情况填写
python -B deploy/installer.py plan --region CN

# 确认计划后安装
python -B deploy/installer.py install --region CN

# 实际生成短视频并验证
python -B deploy/installer.py verify --video

# 启动工作台
python -B deploy/installer.py start

# 运行轻量测试
python -B -m unittest discover -s tests -v
~~~

安装器命令指定自定义目标时，在计划、安装、验证、启动各步保持相同的 `--target`。非交互安装在用户确认计划后使用 `--approve` 和对应计划编号。[完整参数与部署说明](docs/installation.md)

</details>

## 常见问题

### 检查结果是 B，可以安装吗

B 可能代表需要使用低资源配置，也可能有暂时的空间或资源阻塞。根据报告中的具体建议和 `can_install` 决定是否继续。C 需要补查或等待平台适配，D 表示低于当前支持配置。

### 磁盘空间不够怎么办

将运行目录指定到有空间的磁盘，或复用已校验的 ComfyUI。新装视频模型约 21.7 GB，此外还需要运行环境、下载临时空间和作品空间。每次生成的片段会继续占用磁盘。

### 下载中断了，要重新开始吗

使用相同目标目录和安装参数重试。来源支持 Range 时会续传已保存的数据，下载完成后进行校验。

### 生成时报显存不足怎么办

保存其他应用的工作并释放显存，把镜头调整为试拍档和较短时长，再到队列重试。生成耗时受显卡、分辨率、帧数和当前系统资源影响。

### 浏览器打不开工作台怎么办

确认启动窗口仍在运行，并查看终端输出的实际地址。默认端口为 7861。端口冲突时，可以在安装命令中通过 `-Port` 指定其他工作台端口，再按配置启动。

### 如何找项目和日志

默认目标目录是 `.runtime`。使用自定义安装目录时，在该目录查找以下文件。

| 路径 | 内容 |
| --- | --- |
| `runtime.json` | 运行配置和路径 |
| `studio-data/projects/` | 项目数据、上传素材和导出结果 |
| `install.log` | 依赖安装记录 |
| `verify.log`、`verify-comfy.log` | 安装后的验证记录 |
| `studio-data/comfy.log` | 视频引擎运行记录 |

反馈问题时附上操作步骤、Doctor 结果和相关日志片段，并先检查其中的个人路径和素材信息。

### 现在验证到哪一步了

v0.1.4 已在上述 Windows NVIDIA 机器的独立目录完成纯国内安装验收：Gitee 源码获取、国内资源完整下载、独立 Python 与依赖、本地编剧和分镜导入、H3 镜头生成、离线中文系统配音、字幕与 MP4 导出均已通过。提供了可播放样片和校验记录。[完整验收报告](docs/acceptance/2026-11-23/index.md)

本次 H3 冷启动出片约 21 分钟，生成速度受当前显卡频率和内存状态影响。19 项轻量测试及 Windows、Linux、macOS CI 通过。另一台实体机器及其他系统的完整视频部署仍需单独验收。

## 社区与作品分享

在 **成片与导出** 中预览并下载分享卡，再自行发布到 Gitee Issues。分享卡可以包含缩略图与公开作品链接，提示词需要单独勾选。

- [Gitee Issues](https://gitee.com/xiao-ming-jun/jingliu-ai-video/issues) 用于答疑、问题反馈、功能建议与作品分享。分享作品时可在标题中注明「作品分享」。
- [GitHub Discussions](https://github.com/WaterXiao-git/jingliu-ai-video/discussions) 也可交流经验和作品。
- [项目展示页](https://waterxiao-git.github.io/jingliu-ai-video/) 提供项目入口与部署信息。
- [社区说明与投稿接口](docs/community.md) 记录分享卡格式及后续托管方案。

当前分享流程由用户主动导出、手动投稿。后续在线社区可基于预留的分享卡格式接入托管服务。

## 数据与许可

硬件检测、参考图、项目和视频生成由本机处理。首次安装与模型下载需要网络，启用 Edge TTS 时会把选定台词发送给语音服务。工作台监听本机地址。

镜流应用源码采用 MIT 许可。MiniMax H3、其他依赖、参考素材及生成输出的使用需分别遵守对应条款，安装时请按实际地区核对 H3 社区许可与可接受使用政策。[应用许可](LICENSE) · [H3 许可全文](docs/MINIMAX-H3-LICENSE.txt) · [第三方组件](NOTICE.md)
