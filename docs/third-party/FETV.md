# FETV 公开人工视频评价参考包

镜流附带的是公开人工评价元数据，用于导演与观众 Agent 的质量参照检索。它与用户偏好、项目私有记忆分开；不表示镜流 Agent 亲自重新观看过这些视频，不用于证明当前作品通过。

## 来源和许可

FETV: A Benchmark for Fine-Grained Evaluation of Open-Domain Text-to-Video Generation.
Yuanxin Liu, Lei Li, Shuhuai Ren, Rundong Gao, Shicheng Li, Sishuo Chen, Xu Sun, Lu Hou，2023，NeurIPS Datasets and Benchmarks。

- 数据与作者的 [CC-BY 4.0 许可声明](https://github.com/llyx97/FETV#license)。[许可说明](https://creativecommons.org/licenses/by/4.0/) · [完整许可文本](https://creativecommons.org/licenses/by/4.0/legalcode.en)。
- [官方人工评价发布](https://github.com/llyx97/FETV-EVAL#2-manual-evaluation)。[论文](https://arxiv.org/abs/2311.01813)。
- 提示元数据固定在 FETV 提交 `b11d85c4e25e9502f5050f4bb3216eb7d4bd6251`。
- 评价数据固定在 FETV-EVAL 提交 `1385218bc92899e85aae0941888d8ddcf94bd65d`。
- 参考包内 `sources` 列出每个输入文件的不可变 URL、字节数和 SHA256。

## 内容与改动

619组提示词，四个生成模型（CogVideo、ModelScopeT2V/damo-text2video、Text2Video-Zero、ZeroScope）的2476个视频评价，每个视频三位评价者，共7428次人工评价。按原提示索引连接元数据与评分，保留每位评价者的分数；不包含原视频、GIF、模型或媒体下载地址。

静态质量、时序质量、内容对齐使用原始1–5分；细粒度属性对齐使用原始1–3分。运行时另外计算已提供分数的均值，不换算成镜流的0–100门槛，不把缺失数据补成分数，没有音频、字幕或口型同步标注。

中文分类词和类型关联仅用于跨语言检索，是镜流新增的检索辅助，不是原作者的人工标注。每次需求确认冻结最多3组相关案例；完整原始分数留在参考包，可通过本机 `/api/autopilot/experience?case=0` 等接口查看。默认启用，可在“模型与预算”关闭，仅对之后确认的任务生效。不会写入用户记忆数据库，也不会把用户项目内容发布为公共数据。

这些2023年的短视频评价不代表所有当代模型、完整短剧或真实用户偏好；多类型质量参照之外，用户可以继续导入自己的真实观看笔记或学习有权使用的参考短片。当前作品始终依据自己的实际媒体证据评估。

## 复现

在仓库根目录执行（约1.3MB标注文件，不下载视频）：

```powershell
python -B scripts/build_viewer_corpus.py --source-dir build/fetv-source --download
```

已有上述源文件时去掉 `--download` 可完全离线复现。输出 `studio/autopilot/public-experience.json`。当前SHA256为 `05e56d18b5d128c19f9465443ba195655131cab86e75c52f479209b3e978a72f`；读取时校验，不通过则停止使用。
