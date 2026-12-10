# 🎬 本地字幕生成与双语翻译工具

基于 **Flutter** 的 Windows 桌面工具，使用 Python 后端执行本地语音转写和 AI 翻译。拖拽视频或音频即可生成字幕，支持批量处理、两阶段顺序调度和 MKV 字幕内嵌。

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10%2B-blue" alt="Python">
  <img src="https://img.shields.io/badge/Platform-Windows-blue" alt="Platform">
</p>

## 文档导航

- [完整使用说明书](docs/使用说明书.md)：操作、设置、输出文件与故障排查。
- [开发与维护](docs/开发与维护.md)：测试、修改约定与交付检查。
- [前端美化历史记录](docs/前端美化变更说明-2026-10-04.md)：五项视觉调整、页面覆盖、效果截图与验证范围。
- [AGENTS.md](AGENTS.md)：模块职责、架构约束与 AI 协作要求。
- [更新日志](CHANGELOG.md)：v3.3 变化说明与历史版本。

依赖在安装步骤中下载。准备好依赖和模型后，转写与翻译均在本机运行。

---

## ✨ 功能亮点

| 功能 | 说明 |
|------|------|
| **🎤 语音转写** | 本地 faster-whisper-large-v3-turbo 模型，支持 CUDA 加速，离线运行 |
| **🌍 AI 翻译** | 本地 Hy-MT2 翻译模型（llama.cpp），批量翻译 + 句子级缓存去重，全离线运行 |
| **📝 双语字幕** | 原文 + 译文上下对照排列，自动繁简转换 |
| **📦 MKV 内嵌** | 自动将原文或双语字幕软内嵌到 MKV 视频文件中 |
| **⏯ 断点续转/续翻** | 程序崩溃或手动中断后可从最近一次检查点继续；崩溃时可能重做少量内容 |
| **📊 实时进度** | 实时进度条 + ETA 估算 + 文件级状态追踪 |
| **🎯 拖拽操作** | 支持文件/文件夹拖拽到列表，支持内部拖拽排序 |
| **🔍 字幕预览** | 固定显示最开始的 100 段（表格 100 行），实时填满后停止自动刷新；全文仍可保存、偏移及分页编辑 |
| **💾 翻译缓存** | 句子级缓存避免重复翻译，可手动查看/清理缓存 |
| **🔗 下载器联动** | 下载器每批结束后可一键将成功视频导入当前窗口的待处理队列 |

主工作区、文件队列、应用内弹窗和处理进度支持过渡动效。字幕预览切换、字幕编辑和记录翻页也有过渡。关闭 Windows 的动画效果后，界面状态会直接更新。

---

## 📋 系统要求

- **操作系统**：Windows 10/11
- **Python**：3.10+（[下载地址](https://www.python.org/downloads/windows/)，安装时务必勾选 **Add Python to PATH**）
- **从源码构建**：Flutter SDK 3.50+ 与 Visual Studio 的 C++ 桌面开发组件。已有 Windows 发布构建时直接使用随包的 Flutter 引擎。
- **GPU**（强烈推荐）：NVIDIA 显卡 + [CUDA 12.x](https://developer.nvidia.com/cuda-downloads) + [cuDNN](https://developer.nvidia.com/cudnn)；转写可用纯 CPU，速度取决于硬件、模型和音频长度

---

## 🚀 快速开始

### 1️⃣ 下载项目

```bash
git clone https://github.com/Eric0610-2026/subtitle-tool.git
cd subtitle-tool
```

### 2️⃣ 安装依赖

建议在新电脑上创建独立环境（Windows PowerShell）：

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r tools/requirements.txt
```

如需 NVIDIA GPU 加速，先按 [PyTorch 安装页面](https://pytorch.org/get-started/locally/) 选择适合本机驱动的 CUDA 构建，用 `.\.venv\Scripts\python.exe -m pip` 安装，再执行上方的依赖清单命令。运行 `.\.venv\Scripts\python.exe -c "import torch; print(torch.cuda.is_available())"` 验证；输出 `False` 时检查驱动和 PyTorch 构建。纯 CPU 运行时，将 `subtitle_app/config.json` 中的 `whisper.device` 设为 `cpu`，`whisper.compute_type` 设为 `int8`。

### 3️⃣ 准备 ffmpeg（必需）

应用按以下顺序查找 ffmpeg/ffprobe：**应用目录 → `tools/` 目录 → 系统 PATH**（`shutil.which`），任一处找到即用。

**方式一：使用系统已安装的 ffmpeg（推荐）**

如果电脑已安装 ffmpeg（含 ffprobe）并已加入 PATH（命令行执行 `ffmpeg -version` 和 `ffprobe -version` 均有输出即满足），无需任何额外操作。

**方式二：放入 `tools/` 目录**

从 [ffmpeg.org](https://ffmpeg.org/download.html) 下载 Windows 完整构建，将 `bin/` 目录下的 **ffmpeg.exe** 和 **ffprobe.exe** 放入项目 `tools/` 目录中。**两个文件缺一不可。**

### 4️⃣ 下载语音识别模型（必需，约 1.6 GB）

从 [ModelScope](https://www.modelscope.cn/models/pengzhendong/faster-whisper-large-v3-turbo/summary) 下载整个 `faster-whisper-large-v3-turbo` 文件夹（包含 `model.bin`、`tokenizer.json`、`vocabulary.json`、`config.json` 等），放入 `models/faster-whisper-large-v3-turbo/` 目录。

项目已预置模型路径配置，放入即可使用。

模型相对路径始终以项目根目录为基准，支持目录名包含空格。永久保存设置时，项目内的模型目录会保存为相对路径，可随整个项目迁移；项目外的模型目录保留绝对路径。移动后直接运行新目录中的 `字幕工具.exe`；旧配置中的失效绝对模型路径需在设置中重新选择，或改为 `models/faster-whisper-large-v3-turbo`。

底部「本地模型管理」打开管理弹窗，分别查看 Whisper、Hy-MT2 的状态并加载或卸下。主页不再单独显示「当前加载」；实际驻留的 Whisper 模型名称显示在管理弹窗的 Whisper 状态区域，修改设置目录不会改变已加载模型的名称。Whisper 使用当前设置中的模型目录及配置中的设备、精度；Hy-MT2 复用本机翻译服务。加载、卸下及状态检查在后台执行，操作期间不能开始处理或重试，处理任务运行时不能手动操作模型。卸下只释放运行中的模型，不删除模型文件；外部启动的 Hy-MT2 服务会标明来源，也可在此卸下；确需转写前和彻底退出时会尝试自动关闭；媒体均已有可用字幕时保留服务。关闭前核实固定翻译端口、项目服务程序及模型路径，失败时显示原因并允许重试；转写前关闭失败只会警告并继续，退出时失败也不会阻止退出，因此不能保证显存已释放。手动加载两种模型可能同时占用内存/显存，资源有限时可先卸下另一种模型。

### 5️⃣ 准备本地翻译（使用双语字幕时必需）

Git 仓库**不包含** llama.cpp 可执行文件和 Hy-MT2 模型。将 Windows 版 `llama-server.exe` 放在 `tools/llama-cpp/llama-server.exe`；将兼容 llama.cpp 的 Hy-MT2 GGUF 模型放在 `models/hy-mt2/` 下（至少一个 `*.gguf`，建议只放当前使用的一个）。可以从旧电脑复制这两个目录，或分别从 [llama.cpp 发布页](https://github.com/ggml-org/llama.cpp/releases)和模型发布方取得兼容版本。发布包中运行所需的 DLL 也应一同放在 `tools/llama-cpp/`。

翻译时程序会自动启动本机 `127.0.0.1:8188` 服务，无需手动启动。只需要转写时可关闭翻译，无需准备这两个目录。

### 6️⃣ 配置并启动

```powershell
if (-not (Test-Path subtitle_app/config.json)) {
    Copy-Item subtitle_app/config.example.json subtitle_app/config.json
}
Push-Location desktop
try {
    flutter pub get
    flutter build windows --release
} finally {
    Pop-Location
}
```

构建成功后，双击项目根目录的 `字幕工具.exe`。启动器会打开 `desktop/build/windows/x64/runner/Release/` 中的 Flutter 窗口。后端优先使用 `.venv/Scripts/python.exe`，其次使用系统 PATH 中的 Python。已有配置、模型、缓存和任务断点可直接复用。

先用短文件验证转写，再开启翻译验证本地服务。翻译失败时检查上述两个目录和 `cache/.llama-server.log`。

同一人名常被模型译成不同写法时，可在「⚙ 更多设置」的「人名译法」中每行填写 `原名=译名`。这份规则对所有视频生效，并按目标语言分别保存；「本次有效」只用于当前会话，「永久保存」会写入个人 `config.json`。原文整句只有该人名时直接使用指定译法；句内人名会提供给本地模型，并在译文出现其他已配置人名时按原文纠正。姓名按长名优先匹配，英文姓名检查单词边界，片假名不匹配更长片假名词的内部；正确译名受保护，替换不会级联。一句有多人时分别处理；已有本句正确姓名时，不再猜测其他姓名的身份。短平假名采用保守匹配，减少普通词误命中；紧接汉字或假名的姓名可能漏检，其他语义错误仍需人工检查。批量翻译与单句补翻使用相同的人名规则。人名表及匹配规则版本参与缓存和续翻校验；修改规则后，新任务不会命中旧规则下的翻译缓存或续翻断点。有配置人名表的旧版匹配规则缓存和断点也不复用；未配置人名表的任务不因该版本前缀而失效。已生成的字幕和 MKV 不会自动改写。

翻译请求会按原文长度限制输出量（128–2048 token），避免短字幕因重复生成长时间卡住。
双语输出中，过长的原文和译文会拆成前后播放的短字幕，每段原文、译文各一行，沿用 `srt.line_max_chars`（默认 25 字符）的长度限制。切分优先选标点或词边界，并在原时间段内按文本比例分配时间；这属于近似对齐，不保证逐词对应音频。两种语言长度极不均衡时，短的一侧会跨段延续显示。预览、外挂和内嵌字幕使用相同的拆分结果；已生成的字幕和 MKV 需要重新处理才会应用。
截断或异常重复的回复会拆批重试；模型误用的 JSON 中文分隔符会在保留译文标点的前提下修复。
返回条数不符或 ID 重复、越界的回复会拆批重试。原文回显（包括仅改变标点、空白、大小写）、明显的日文残留及拒译回复会重新补翻，缓存和续翻断点也使用相同校验。日文残留采用启发式检查，指定人名允许保留；未配置的平假名人名可能需要在人名译法中指定，其他语义错误仍需人工检查。
补翻后仍有缺失、但已有有效译文时，缺失句保留原文，日志和完成进度会提示保留原文的句数，继续输出字幕与视频内嵌，并按正常完成流程清理断点和旧部分字幕。全部无有效译文、连续空批触发熔断或翻译服务异常时，仍会报错并保留续翻断点；无有效译文或空批熔断时还会保存源字幕旁的 `*.partial.srt` 部分结果，暂停最终内嵌与清理。重试失败任务时复用已成功译文。
停止任务后不再发起后续拆批或重试，已经发出的请求会在后台自然结束。
等待翻译结果时每轮都会检查停止信号，最多等待当前一轮 15 秒；无需调用模型的
纯中文转换或已有中文译文处理不会启动本地翻译服务。

> **移动项目目录**：先彻底退出程序，再移动整个文件夹（包括 `字幕工具.exe`、模型、工具和所需缓存），移动后双击新目录中的 `字幕工具.exe` 即可。项目内模型应使用默认相对路径，或通过设置界面永久保存为相对路径；缓存和日志也随项目目录定位。项目外部的媒体、模型或 Python 安装位置发生变化时，仍需更新对应配置或环境；复制到另一台电脑还需按下方说明准备运行环境。

> **换电脑迁移**：从旧电脑复制 `subtitle_app/config.json`（检查绝对路径）、`models/` 和所需的 `tools/llama-cpp/`、`tools/ffmpeg.exe`、`tools/ffprobe.exe`。若要保留翻译缓存、处理记录和字幕备份，再复制 `cache/` 与 `logs/srt_backup/`。这些目录或文件不会随 Git 克隆。新电脑准备 Python 和所需显卡驱动，并复制完整的 Flutter `Release/` 目录到上述路径，或重新构建。

---

## 🎯 使用指南

### 基本流程

1. **添加文件**：拖拽视频/音频到文件列表，或选择文件、文件夹；默认目录和自定义目录均只扫描媒体文件。字幕不作为独立任务加入，同名外挂字幕仍会自动复用。
2. **开启翻译**：勾选「🌍 开启 AI 翻译」复选框
3. **点击「▶ 开始处理」**：程序先完成全部转写，再逐文件翻译（如已开启）并尝试 MKV 内嵌
4. **查看结果**：视频内嵌正常完成且时长验证通过时，在原目录生成 MKV，并删除原视频和工作目录中的 SRT；超时、异常退出或时长不符时保留原视频。未内嵌时，在原目录保留外挂 SRT。字幕副本会写入 `logs/srt_backup/`，按设置的份数轮换；同秒备份使用编号区分，已有 MKV 输出也会避让。

运行中也可继续添加视频/音频；每批完成后读取尚未处理且未忽略的任务，直到没有新增任务才结束。整轮使用启动时的设置，当前批次不受手动移除或清空影响，等待处理的任务可移除或清空。每个文件成功生成外挂 SRT 或通过验证的内嵌 MKV 后，自动从待处理列表移除。失败、忽略及停止时尚未完成的文件继续留在列表。失败后继续后续批次，结束时汇总失败。「开始处理」处理列表中的未忽略文件，「重试」还会跳过并移除判定为已完成的文件。

字幕支持 UTF-8、GBK 及带/不带 BOM 的 UTF-16，预览和分页编辑会保留正文内空行。
损坏编码、异常时间戳或没有有效区块的字幕会提示错误。模型返回原文的句子不算完成，
续翻时仍会重试；音频转写进度按真实媒体时长计算。翻译进度为主翻译和补翻共同计算，检查、补翻结束后才显示 100%；100% 表示流程结束，仍可能有日志提示的漏译。
乱序字幕按起始时间稳定排序后净化，保留合法时间和对应文本；断点间隔为 0 或负数时
回退到 30 段。字幕匹配不区分大小写，备份、译文及转写断点不会被选作续翻源。

> **下载器联动**：下载器每批下载结束后选择“是”，本工具会被打开或激活，并把成功视频加入「待处理文件」。手动点击「开始处理」即可运行。扫描目录和下载器导入均按完整路径跳过已完成记录，不同目录的同名文件会分别添加。

> **后台运行与退出**：有活动任务时，点窗口关闭按钮会把程序隐藏到 Windows 右下角通知区域，任务继续处理；空闲时则直接保存状态、清理模型与本地翻译服务并退出，不弹确认。活动任务包括处理、手动嵌入或提取、模型加载或卸下，以及等待嵌入确认和停止收尾；仅添加文件但未开始、模型已加载待命均算空闲。左键单击托盘图标、右键选择「打开窗口」，或再次运行 `字幕工具.exe`，均可恢复隐藏的原窗口；再次运行不会创建第二个常驻进程。右键选择「彻底退出」也可关闭程序，任务仍在运行时会先确认。隐藏期间如需确认嵌入，会收到系统通知；打开窗口后再处理。

### 输出文件说明

输出位于输入文件所在目录。视频有可用 ffmpeg 时会自动尝试软内嵌；在「更多设置」开启「嵌入前暂停」后，可在确认窗口选择跳过。内嵌成功并通过时长验证后，程序会清理原视频和工作目录中的 SRT。

| 文件 | 说明 |
|------|------|
| `视频名.srt` | 未内嵌成功或跳过内嵌时保留的外挂字幕（纯译文、双语或原文，取决于设置） |
| `视频名.mkv` | 视频内嵌成功时的输出；输入为 MKV 时通常命名为 `视频名_subbed.mkv` |
| `视频名.语言代码.srt` | 转写阶段产生的原文字幕；后续内嵌成功时可能被清理 |
| `视频名.partial.srt` | 转写断点，不能当作完整字幕；转写成功后清理 |
| `*.translate_state.json` | 断点续翻状态文件（处理完成后自动清理） |

转写停止或异常且程序能正常收尾时，会将全部已获得字幕同步到预览全文，保存路径绑定 `*.partial.srt`，避免未完成字幕被当作成品。默认启用断点时自动保存；关闭断点时需手动保存快照才会落盘，且重新处理时须启用断点才能恢复。突发崩溃或断电只能恢复已落盘的检查点。冻结的预览仍保留前 100 段；最终内容与冻结内容不同时表格只读，可主动打开字幕或提交分页编辑以刷新。

翻译状态在首批、每 5 批及末批保存；主动停止或批次异常时也会保存。程序意外退出后，批量翻译最多可能重做最近 4 批；单条补翻可能重做尚未保存的部分。

### 功能详解

- **翻译开关**：不勾选翻译时使用原文字幕；视频仍会尝试自动内嵌，未内嵌时保留原文 SRT
- **实时字幕预览**：开始翻译当前文件时显示「原文」和「译文」两列。前 100 段中已完成的译文会陆续填入，翻译完成后可以查看和编辑全文。
- **重复文字清理**：生成字幕时，同一个字或字母连续出现 4 次及以上会自动压成 1 次（如「啊啊啊啊！」→「啊！」），保留短重复、数字和标点。
- **字幕质检**：在字幕预览点击「字幕质检」可检查全文，点击问题跳到分页编辑器中的对应段。检查时间轴重叠、停留不足 0.8 秒和阅读速度过快（以中日韩字符为主时 12 字符/秒，其他 20 字符/秒，空白不计）；本次翻译保留原文的段也会标记。质检只提示，不自动改字幕；重新打开已有 SRT 时不会推测漏译。
- **MKV 内嵌**：在「更多设置」中可开启「嵌入前暂停」，在弹窗中预览/编辑字幕后再决定是否嵌入。自动处理等待确认时可停止任务，取消会唤醒等待并关闭或跳过确认；停止优先于同时发生的确认或超时。嵌入及清理边界检查停止，阻止尚未执行的嵌入、源文件清理和完成记录；已删除的文件不能回滚。未取消时，等待一小时超时仍会自动继续嵌入。
- **提取内嵌字幕**：点击「📤 提取字幕」按钮，选择含内嵌字幕的视频文件（如 MKV），批量提取其第一个字幕流为独立 SRT；图像字幕（PGS/VobSub 等）无法提取为文本 SRT。勾选「提取后转为 MP4」可同时将视频转换为 MP4（不带字幕，流复制优先、失败自动降级重编码），仅在时长验证通过后删除原文件。转换非 MP4 源文件时，若转码完成但没有通过时长验证的结果，则保留最近一次完整候选与原视频。
- **两阶段调度**：先批量转写全部文件，再统一翻译+内嵌，正常情况下错峰使用 GPU；手动同时加载两种模型或服务关闭失败时，不保证只驻留一个模型
- **断点续翻**：如处理过程中断，重新添加相同文件会自动检测未完成状态并从中断处继续

---

## ⚙ 配置文件

「只要译文」与「一次性发送全部文本」支持永久保存，分别对应
`translation.translation_only` 和 `translation.send_all`（默认均为 `false`）。
翻译缓存键现包含目标语言，旧缓存条目保留但不再命中，需要重新翻译；
断点状态只在目标语言一致时恢复，无语言标记的旧断点也会重新翻译。

所有参数集中在 `subtitle_app/config.json`（从 `config.example.json` 复制创建）。

在「更多设置」中可调整默认视频目录、模型目录、识别语言、目标语言、语言检测复用和字幕备份份数。「本次有效」应用到当前会话随后启动的任务，「永久保存」同时创建或更新 `config.json`。已开始的任务沿用启动时的设置。手动编辑 `config.json` 后请重启应用。

### 核心配置项

| 字段 | 说明 | 默认值 |
|------|------|--------|
| `whisper.model_dir` | 语音模型路径 | `models/faster-whisper-large-v3-turbo` |
| `whisper.device` | 计算设备 | `cuda`（可选 `cpu`） |
| `whisper.language` | 识别语言 | `auto`（自动检测） |
| `whisper.compute_type` | 计算精度 | `int8_float16` |
| `whisper.vad_filter` | VAD 语音活动检测过滤 | `true` |
| `whisper.reuse_auto_lang` | auto 模式下复用同批首个检测语言（混合语言目录请保持关闭） | `true` |
| `translation.target_lang` | 目标语言 | `zh` |
| `translation.batch_size` | 翻译批处理大小（每批句数） | `20` |
| `translation.backup_max_files` | `logs/srt_backup` 字幕备份保留份数（超出自动清理最旧） | `50` |
| `app.default_video_dir` | 默认视频目录（可在「更多设置」中填写并永久保存） | — |
| `theme.light` / `theme.dark` | 浅色/深色主题颜色 | 内置配色 |

---

## 📂 项目结构

```
├── 字幕工具.exe                   # Flutter 版 Windows 启动入口
├── desktop/                       # Flutter 前端、Windows runner 与构建产物
├── subtitle_app/                  # 主应用包
│   ├── desktop_backend.py        # 桌面前端的 Python 进程协议
│   ├── transcriber.py             # 音频提取 + faster-whisper 语音转写
│   ├── translation.py             # 本地翻译客户端（缓存、批量、断点续翻）
│   ├── translator.py              # 翻译阶段编排（翻译 → 落盘 → MKV 内嵌）
│   ├── pipeline.py                # 两阶段流水线编排（转写→翻译）
│   ├── srt_utils.py               # SRT 解析/写入、进度跟踪、繁简转换
│   ├── muxer.py                   # MKV 字幕软内嵌、SRT 提取
│   ├── local_service.py           # 本地 Hy-MT2 llama-server 自动拉起与清理
│   ├── windows_service.py         # Windows 外部服务身份核实与定向关闭
│   ├── config.py                  # JSON 配置加载模块
│   ├── config.example.json        # 本地配置模板（无需密钥）
│   └── config.json                # 本地配置（不提交到仓库）
├── tools/                         # 第三方工具与测试
│   ├── ffmpeg.exe / ffprobe.exe   # 音视频处理（可选：可改用系统 PATH 版）
│   ├── requirements.txt           # Python 依赖清单
│   └── tests/                     # unittest 测试（test_*.py）
├── models/                        # 本地模型（不随 Git 分发）
│   ├── faster-whisper-large-v3-turbo/
│   └── hy-mt2/                    # GGUF 翻译模型
├── cache/                         # 翻译缓存、完成记录与服务日志
│   ├── .subtitle_translation_cache.json
│   └── .subtitle_ignore.json
├── logs/                          # 运行日志 + SRT 备份
│   └── subtitle_tool.log
├── docs/
│   ├── 使用说明书.md
│   └── 开发与维护.md
└── README.md                      # 本文档
```

---

## 🧪 运行测试

```bash
# 运行所有测试
python -m unittest discover -s tools/tests -v

# 运行单个测试文件
python -m unittest tools.tests.test_translator -v
python -m unittest tools.tests.test_muxer -v
python -m unittest tools.tests.test_subtitle_app -v
```

测试数量以实际运行输出为准，模型与媒体处理调用使用模拟对象，无需加载真实模型；翻译编排测试的备份目录隔离在临时目录中。模型管理回归见 `test_model_manager.py`，外部服务识别与关闭边界见 `test_windows_service.py`；终止操作使用模拟对象，原生检查只读取测试进程和临时监听。
2026-10-01 的代码结构与性能审查记录见 [效率审查记录](docs/efficiency-review-2026-10-01.md)。

---

## ⚠ 注意事项

- **模型文件较大**（~1.6 GB），需手动从 ModelScope 下载，不支持自动拉取
- **翻译缓存** `cache/.subtitle_translation_cache.json` 超过 10,000 条时会自动裁剪最旧条目

---

## 🧰 技术栈

| 组件 | 用途 |
|------|------|
| [Flutter](https://flutter.dev/) | 桌面界面及 Windows 集成 |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | 本地语音识别（CTranslate2 加速） |
| [ffmpeg](https://ffmpeg.org/) | 音频提取、字幕内嵌（MP4 → MKV 重封装） |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | 本地 Hy-MT2 翻译模型推理服务 |
| [opencc-python](https://github.com/yichen0831/opencc-python-reimplemented) | 繁简体中文转换（可选，有内置降级表） |

---

> 有问题或建议？欢迎提交 [Issue](https://github.com/Eric0610-2026/subtitle-tool/issues) 或 PR。
