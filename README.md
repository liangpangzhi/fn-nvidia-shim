# fn-nvidia-shim — 飞牛影音 NVIDIA 硬解修复（图形界面版）

> 第三方非官方应用包（fnOS `.fpk`）。让飞牛影音（mediasrv / FFmpeg 8.1）在 NVIDIA 显卡上真正走 **NVDEC 硬解 + NVENC 硬编**，并修复 PGS 位图字幕烧录；附带图形化面板，先检测、再手动修补，随时可还原。

## 版本与下载

发布包见本仓库 **Releases**：

| 版本 | 文件 | 大小 | md5 | 说明 |
|---|---|---|---|---|
| v2.2.7 | `fn-nvidia-shim-2.2.7.fpk` | 46,450 B | `99cf245dd8e3ff2166fc5c2a96275f16` | 标准版：修复 **驱动与 NVENC/NVDEC 全部正常、修复层已生效却始终不硬解** —— mediasrv 的 `gpu.selectedGpuSequence` 与设备实际 `sequence` 不一致，服务解析出 `selected sequence list: []` 会把 `gpu.enable` 强制改回 `false`；面板新增「GPU 选择序列」检测与一键修正，安装钩子自动校准 |
| v2.2.7 | `fn-nvidia-shim-with-driver-2.2.7.fpk` | 396,612,515 B（约 378 MB） | `294bc233ed5e5725d2a8ecf0554d2cd7` | **自带驱动版**：内置 NVIDIA 580.142 安装器，可离线安装驱动；功能同标准版 v2.2.7 |
| v2.2.6 | `fn-nvidia-shim-2.2.6.fpk` | 42,308 B | `26aa1be3a7f0c32ad80e726d28043cea` | 标准版：修复 **HEVC 4:4:4（Rext）片源播放 40 秒超时失败**（识别 Vulkan 着色器解码流水线，不抢其帧上下文/不改写其滤镜链） |
| v2.2.6 | `fn-nvidia-shim-with-driver-2.2.6.fpk` | 396,607,585 B（约 378 MB） | `e897a9918eda68e958ff4c9d4f4a8f31` | **自带驱动版**：内置 NVIDIA 580.142 安装器，可离线安装驱动；功能同标准版 v2.2.6 |
| v2.2.5 | `fn-nvidia-shim-2.2.5.fpk` | 41,984 B | `254dde2a43880ee334416fe7738b404b` | 标准版：修复**软解 + 位图字幕、宽度非 32 对齐（如 720）片源右侧绿色竖条**（SWO 输出由 nv12 改为 yuv420p）；字幕烧录与硬解路径回归正常 |
| v2.2.5 | `fn-nvidia-shim-with-driver-2.2.5.fpk` | 396,607,605 B（约 378 MB） | `218bf4e4533be619f336a1c51dc19037` | **自带驱动版**：内置 NVIDIA 580.142 安装器，可离线安装驱动；功能同标准版 v2.2.5 |
| v2.2.4 | `fn-nvidia-shim-2.2.4.fpk` | 41,838 B | `c58919697f7e08211a5df4f685fc8c51` | 标准版：修复**软解片源 + PGS/DVD 位图字幕**烧录失败；面板自动识别旧版修复层并提示重新应用 |
| v2.2.4 | `fn-nvidia-shim-with-driver-2.2.4.fpk` | 396,607,837 B（约 378 MB） | `6c8bcb944fd924f5251395840ca80b89` | **自带驱动版**：内置 NVIDIA 580.142 安装器，可离线安装驱动；功能同标准版 v2.2.4 |
| v2.2.3 | `fn-nvidia-shim-2.2.3.fpk` | 41,628 B | `f63f13920c6b7b5faba3a6048231ba0b` | 新增 **CPU 软解兜底**（安装后自动开启 `allowDecoding`，面板可开关），修复 H.264 10-bit 等 NVDEC 不支持片源播放失败 |
| v2.2.3 | `fn-nvidia-shim-with-driver-2.2.3.fpk` | 396,607,728 B（约 378 MB） | `6b372925ed5a87fc8c07336b338a6e6e` | **自带驱动版**：内置 NVIDIA 580.142 安装器，可离线安装驱动；功能同标准版 v2.2.3 |
| v2.2.2 | `fn-nvidia-shim-2.2.2.fpk` | 38,502 B | `676faf5f110a58e9629e12f7dac23c69` | 标准版：起播加速（CUDA 内核缓存 + 自动预热，点击播放约 1 秒起硬解）+ 2.2.1 字幕/软解链修复 |
| v2.2.2 | `fn-nvidia-shim-with-driver-2.2.2.fpk` | 396,604,827 B（约 378 MB） | `993aa0adc9e0235d332aacffcf286174` | **自带驱动版**：内置 NVIDIA 580.142 安装器，可离线安装驱动；功能同标准版 v2.2.2 |
| v2.2.1 | `fn-nvidia-shim-2.2.1.fpk` | 36,405 B | `a678784b761ad0fd5c144468d6ece762` | 修复 8-bit 源字幕烧录格式不匹配、软件解码帧链 `hwupload` 改写两处缺陷 |
| v2.2.0 | `fn-nvidia-shim-with-driver-2.2.0.fpk` | 396,601,720 B（约 378 MB） | `acef635df43526b0c03175eb7b236572` | 首个**自带驱动版**（旧 shim） |
| v2.1.0 | `fn-nvidia-shim-2.1.0.fpk` | 34,972 B | `a8d99e016681934d8af696cbe1550876` | 首个带图形面板的标准版 |

两个包 appname 都是 `fn-nvidia-shim`，互斥，装哪个就以哪个运行（切换需先卸载旧版）。源码当前版本为 **2.2.6**，按下方「重新编译」可自行打标准版或自带驱动版。

> 从旧版升级：应用中心提示「已安装」时先卸载再装 2.2.6。旧版（≤2.2.3）的启动配置/CPU 软解开关在重装后会自动补齐：安装钩子自动开启 `cpu.allowDecoding=true`；若面板提示「已部署的修复层不是最新版本」或「检测到旧版启动配置」，再点一次「启动修补」即可更新 `.so` 并预热内核缓存（一次性约 15 秒）。

## 解决什么问题

mediasrv 的 NVIDIA 转码滤镜链模板基于 Vulkan（`scale_vulkan=...:tonemap=hdr10:format=p010` + `hwupload=derive_device=cuda`），但 mediasrv 只创建了 CUDA 设备；FFmpeg 8.1 在 CUDA→Vulkan 方向 `av_hwframe_map` / `av_hwframe_transfer_data` 返回 `ENOSYS(-38)`，帧池创建失败 `-12 ENOMEM`、转码 abort，网页端无法播放或只能用 CPU。

本修复层（`LD_PRELOAD` 注入 mediasrv）在运行期改写：

| 项目 | 修复前 | 修复后 |
|---|---|---|
| 转码滤镜链 | Vulkan 链在 CUDA 驱动下 `-12 / -38` abort | 改写为纯 CUDA：`scale_cuda` + `tonemap_cuda`（B2390 / peak 100），全程 GPU |
| 帧上下文 | 请求 Vulkan 帧上下文 | 设备/格式替换为 CUDA |
| PGS 位图字幕 | 字幕链同样 abort | GPU 解码/色调映射 → `hwdownload` → CPU `overlay` 合成字幕（SWO 模式）→ `format=p010le` → `hwupload_cuda` 回 GPU 编码 |
| 普通视频 | — | 保持 10bit `p010le`，无额外开销 |

核心源码：[`fnnv_shim.c`](fnnv_shim.c)（约 930 行，无 FFmpeg 头文件依赖，运行期按 ABI 探测结构体偏移）。

## 安装与使用

安装（二选一）：

- 网页：飞牛「应用中心」→ 右上角 **手动安装** → 选择 `.fpk`
- 命令行（root）：

```bash
/usr/trim/bin/appcenter-cli install-fpk /path/to/fn-nvidia-shim.fpk
```

> 无签名本地包，安装时应用中心会提示 `Accepting package signature risk`，确认即可。
> 安装会部署界面、启动面板（`cmd/main`，应用中心状态为 running），并**自动开启 mediasrv 的 CPU 软解兜底**（`cpu.allowDecoding=true`，仅此一项配置，其余不改动；面板里可随时关闭）。**不会自动应用修复层**，仍需手动点「启动修补」。

打开界面：

- 飞牛桌面 **NVIDIA 硬解修复** 图标（刚装完如未出现，刷新网页桌面或重登录）
- 应用中心 → NVIDIA 硬解修复 → **打开**
- 浏览器直接访问 `http://<NAS-IP>:18080`（也支持经网关 `/app/fn-nvidia-shim`）

操作流程：

1. 打开页面自动检测（或点「重新检测」）；
2. 按结论横幅操作：
   - **检测完成：需要修补** → 点「启动修补」；
   - **请先安装/修复显卡驱动** → 点「安装正确显卡驱动（Nvidia-Driver-580）」（自带驱动版则为「安装显卡驱动（包内自带 580.142，离线）」）或「修复并切换到 580 驱动」；
   - **修复层已生效，无需修补** → 已是硬解链路（若提示内核缓存未预热，点「预热加速」约 15 秒，仅一次；若提示 CPU 软解兜底未开启，点「允许 CPU 解码」）；
3. 需要恢复系统默认行为：点「停止修补并还原」；卸载应用则完整清理。

### 检测逻辑（简要）

- **GPU**：`nvidia-smi` 读取型号/驱动/显存；无驱动时读 `/sys/bus/pci/devices` 的 NVIDIA PCI 设备判断硬件存在
- **驱动**：要求 580 系列（`Nvidia-Driver-580`）。未安装 / 版本不匹配（如 610）/ 已装但不可用 → 分别给出安装或修复动作
- **mediasrv**：unit 是否存在、active、PID、版本（`/usr/trim/logs/mediasrv.log`）
- **修复层**：payload 是否存在、`.so` 是否部署、drop-in 是否有效（含快速启动环境变量 `HOME=/root`、`CUDA_CACHE_PATH`）、GPU 内核缓存是否已预热、mediasrv 进程 `/proc/<pid>/maps` 是否已加载 `fnnv_shim.so`
- **CPU 软解兜底**：读取 `/usr/trim/etc/mediasrv.conf` 的 `cpu.allowDecoding`（安装钩子自动置 `true`，面板可切换 `POST /api/cpu/enable|disable`，优先走 mediasrv 自身 `media.cpuSetting` 接口，服务未启动时才兜底直写配置）
- **日志**：本次启动以来的 `errno -12` / `abort` / transfer 等错误
- **GPU 选择序列**：通过 `/var/run/mediasrv.socket` 的 `media.gpuInfo` 读取设备真实 `sequence`，与 `/usr/trim/etc/mediasrv.conf` 的 `gpu.selectedGpuSequence`、`gpu.enable`、`selectedGpuList` 比对（4 秒缓存，不拖慢面板）；不一致即判定 `gpu_sequence` 并支持一键修正
- **结论优先级**：环境不支持 → 无 NVIDIA 显卡 → 驱动未就绪 → **GPU 选择序列不匹配** → 需要修补 → 修复层不完整 → 已生效

### 界面 API（JSON）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET | `/api/status` | 完整检测结果 + 结论（verdict） |
| POST | `/api/repair/apply` | 手动启动修补（需请求头 `X-FNNV: 1`） |
| POST | `/api/repair/restore` | 停止修补并还原 |
| POST | `/api/prewarm` | 预热 GPU 内核缓存（仅一次，约 15 秒；已预热时 0.5 秒返回） |
| POST | `/api/cpu/enable` | 开启 CPU 软解兜底（`cpu.allowDecoding=true`） |
| POST | `/api/cpu/disable` | 关闭 CPU 软解兜底 |
| POST | `/api/gpu/sequence/fix` | 修正 mediasrv `gpu.selectedGpuSequence` / `gpu.enable` 不匹配（备份配置 → 停服 → 写配置 → 起服 → 校验日志 `gpu enable: true, selected sequence list: [N]`） |
| POST | `/api/driver/install` | 安装显卡驱动（有内置驱动优先离线安装，否则装 `Nvidia-Driver-580`） |
| POST | `/api/driver/repair` | 用 `nvidia-runtime-switch 580` 修复驱动并恢复服务 |
| GET | `/api/task?id=<id>` | 查询任务状态与实时日志 |

所有 POST 返回 `task_id`，前端轮询日志；同一时间只允许一个任务。

## 自带驱动版（v2.2.0）

- 包内 `app/driver/NVIDIA-Linux-x86_64-580.142.run`（398,046,590 B，md5 `30a8bebe011ab3d9ff5d42a1279d4f61`，与官方 `Nvidia-Driver-580` 应用中的文件一致）
- 界面「显卡与驱动」多一行 **内置驱动：可用 · 580.142（可离线安装）**；驱动缺失/异常时按钮变为「安装显卡驱动（包内自带 580.142，离线）」
- 不依赖应用中心驱动应用与网络，按官方运行时逻辑离线执行：
  1. 停止 `mediasrv`、`resmon_service`
  2. `dpkg -r nvidia-driver-lib-trim`（忽略失败）
  3. `sh <run> --no-kernel-modules -s` 静默安装用户态驱动（fnOS 内核模块由系统 `linux-modules-trim` 提供）
  4. 设置 `/usr/lib/modules_trim/$(uname -r)/alternatives/nvidia-gpu -> ../nvidia-gpu-proprietary`
  5. `depmod -a` + `modprobe nvidia / nvidia_modeset / nvidia_uvm / nvidia_drm`
  6. 启动 `resmon_service`、`mediasrv`，用 `nvidia-smi` 校验驱动版本
- 重装 NAS 后只需装这一个 fpk：界面里检测 → 装内置驱动 → 启动修补

> 包约 378 MB；安装时应用中心解包临时占用约 0.8 GB。

## 实测结果（Quadro P620 / 驱动 580.142 / 4K HEVC 10bit + PGS 字幕）

**安装前基线**（无 shim，未装驱动修复）：

- `media.getPlayLink` 返回 `succ`，但分片获取失败（HTTP 000）
- `mediasrv.log`：`NVIDIA filter input: CUDA -> Vulkan device transfer, 3840x2160 p010le` → `abort` → `ffmpeg errno -12, msg 'Cannot allocate memory'`
- journal：`VK_ERROR_OUT_OF_DEVICE_MEMORY` / `vulkan_pool_alloc failed with error -12`；GPU 0%

**安装后**：

| 检查项 | 结果 |
|---|---|
| 全新安装（v2.1.0） | 应用中心 `running`；**未自动写 mediasrv drop-in**（进程无 `LD_PRELOAD`） |
| 界面检测 | `needs_repair`（需要修补）；GPU/驱动 580.142 正常 |
| 点「启动修补」 | 成功，`mediasrv 已加载修复层 active=True loaded=True`，结论 `patched` |
| 转码（4K HEVC 10bit + PGS） | `getPlayLink succ`，分片 2,251,488 B，`hevc,3840,2160,yuv420p10le`，`nvidia-smi pmon` enc/dec 活跃（峰值 enc 99% / dec 62%） |
| 字幕 | 抽帧逐像素对比确认 PGS 中文字幕烧入画面；无字幕/1080p/ASS 场景不受影响，保持 GPU 10bit 路径 |
| 点「停止修补并还原」 | drop-in 与 `.so` 移除，重启后 `loaded=False`，结论回到 `needs_repair` |
| 卸载 → 重装 | 卸载清理干净（UI、`.so`、drop-in、应用目录），mediasrv 保持 active；重装正常 |
| v2.1.0 桌面集成 | 状态 `running`；`ui/config` + 图标 + `app.sock`（0666）正常；`/app/fn-nvidia-shim` 返回 HTML 200；`main stop/status/start` 返回码 3/0 |
| v2.2.0 自带驱动 | `driver.bundled=true / 580.142`；界面离线安装 38 秒完成，`nvidia-smi` 校验 `Quadro P620 / 580.142`；修补与转码正常 |

### 起播速度优化实测（v2.2.2，Quadro P620）

**根因**：`mediasrv.service` 默认没有 `HOME` 环境变量，CUDA 驱动找不到 `~/.nv/ComputeCache`，于是每个播放进程（每次点击都是一次新 fork）都要在 CPU 上把 `scale_cuda` / `tonemap_cuda` 的 PTX 重新 JIT 一遍。`gdb` 采样确认耗时线程停在 `libnvidia-ptxjitcompiler`；4K HDR 需 15.5 s（scale + tonemap），1080p H.264 需 6.0 s（scale）。

**修复**：drop-in 增加 `HOME=/root`、`CUDA_CACHE_PATH=/root/.nv/ComputeCache`、`CUDA_CACHE_MAXSIZE=1073741824`，并在「启动修补」成功后自动预热一次缓存（`ffmpeg` 跑一次 `scale_cuda + tonemap_cuda` 小图，首次约 15.5 s，之后 0.5 s）。

| 场景 | 优化前 getPlayLink | 优化后 getPlayLink | 点击 → 首个分片可播 |
|---|---|---|---|
| 4K HEVC 10bit HDR（DV P7）+ PGS 字幕 → 720p | 15,559 ms | ~1,000 ms | 1.6 s（原 ~16.5 s） |
| 1080p H.264 + PGS 字幕 → 720p | 6,025 ms | ~950 ms | 1.4–1.7 s（原 ~6.4 s） |
| 4K HEVC 10bit HDR 无字幕 → 720p | 15,094 ms | ~880–1,040 ms | 1.1–1.7 s |

- 冷缓存路径已验证：清空 `/root/.nv/ComputeCache` → 面板「启动修补」= 19.1 s（重启 2 s + 预热 15.5 s）→ 之后每次点击播放均 ~1 s 命中缓存，GPU 硬解/硬编正常
- 旧版 drop-in 被识别为 `incomplete` 并提示「检测到旧版启动配置」，点一次「启动修补」即修复（3.5 s）
- 重启/开机后缓存仍有效（位于 `/root/.nv/ComputeCache`，约 6.9 MB），无需重复预热

### CPU 软解兜底实测（v2.2.3，Quadro P620）

**问题**：播放《虚界之魔兽》S01E01（H.264 High 10 / yuv420p10le / 720×480，Hi10P）时 `getPlayLink` 返回 `fail, errno 68157456`。日志：`CUDA decode capability unsupported: codec=h264 pixel_format=yuv420p10le bit_depth=10` → `using software decoder` → `[error] init_video_stream_map error, errcode 68157456`。

**原因**：P620 的 NVDEC 不支持 H.264 10-bit 硬解；mediasrv 准备回退 CPU 软解，但 `mediasrv.conf` 默认 `cpu.allowDecoding=false` 禁止软解，于是在启动 ffmpeg 之前就失败（与 shim 无关）。

**修复**：安装/升级钩子调用 `python3 app.py --ensure-cpu-decode` 自动置 `allowDecoding=true`；「启动修补」也会顺带确保开启；面板新增「CPU 解码（软解兜底）」行/状态块与「允许 CPU 解码 / 关闭 CPU 软解」按钮。

| 验证项 | 结果 |
|---|---|
| 先把 `allowDecoding` 置 `false` → 卸载 → 全新安装 2.2.3 | 安装完成即变为 `true`（自动开启） |
| 面板 `POST /api/cpu/disable` → 播放该片 | 失败 `errno 68157456`（证明开关生效、根因确认） |
| 面板 `POST /api/cpu/enable` → 播放该片 | `getPlayLink succ`（732–910 ms），分片 200（721,732 B），输出 `h264 Main 720×480 yuv420p`，`pmon` enc 14–19%（CPU 软解 Hi10P → shim 改写 `hwupload_cuda` → GPU 缩放/NVENC） |
| 回归：4K HEVC HDR + PGS → 720p | 仍硬解硬编（dec 38 / enc 9），`getPlayLink` 1.2 s，输出 `hevc Main 10 1280×720` |

- `allowDecoding=true` 只在硬解不可用时才触发 CPU 软解，能硬解的片源（HEVC 10-bit / H.264 8-bit 等）不受影响
- 关闭方式：面板点「关闭 CPU 软解」，或 `POST {"req":"media.cpuSetting","allowDecoding":false}` 到 `/var/run/mediasrv.socket`

### 软解片源 + 位图字幕烧录修复实测（v2.2.4，Quadro P620）

**问题**：开启 CPU 软解后，H.264 High 10 片源选 **DVD/PGS 位图字幕**播放仍失败：`avfilter_graph_config error` → `init video filter error` → `abort ... errno -38`（FFmpeg 日志 `auto-inserting filter 'auto_scale_1' between 'Parsed_null' and 'Parsed_scale_cuda'`）。文字字幕（subrip）走 VTT 旁路，不受影响。

**原因**：软解 + 位图字幕时 mediasrv 生成的原始链是 `[0:3]scale=...,format=rgba,hwupload@vulkan_upload[sub];[0:0]format=p010le,hwupload@vulkan_upload,null[main];[main][sub]scale_vulkan=...watermark=1...`。2.2.3 的 shim 在 SWO 模式把 **两个** `hwupload@vulkan_upload` 都替换成了 `null`（本意只针对字幕层），主画面仍是软解帧，`scale_cuda` 收到软件帧 → 图配置 -38。硬解片源的原始链主分支是 `[0:0]null[main]`（没有 hwupload），所以此前正常。

**修复**：`hwupload@vulkan_upload` 分支改为**带 `[sub]` 标签的字幕层**才替换为 `null`；主画面分支替换为 `hwupload_cuda`（软解帧上传 GPU），非 SWO 路径逻辑不变。已部署 `.so` 与安装包 payload md5 不一致时，面板识别为旧版并提示重新「启动修补」。

| 验证项 | 结果 |
|---|---|
| Hi10P + DVD 位图字幕（sub=3） | 修复前 `errno 68157450` / `-38`；修复后 `getPlayLink succ`（728,124 B 分片），输出 `h264 Main 720×480 yuv420p`，NVENC 活跃；抽帧确认 DVD 字幕（橙色双行）正确烧入画面，无字幕帧无字幕 |
| Hi10P + subrip（sub=4）/ 无字幕 | 正常，`h264 Main 720×480 yuv420p` |
| 4K HEVC HDR + PGS（sub=7） | 仍硬解硬编（dec 41 / enc 10），输出 `hevc Main 10 1280×720` |
| 4K HDR 无字幕 | 硬解硬编（dec 68 / enc 17） |
| 全新安装 2.2.4 | CPU 软解兜底自动开启；`payload md5 = active md5 = caec5eb4…`，`stale=false`，结论 `patched` |
| 后端 mock 测试 | 10 项全过（含旧版 .so → 提示更新 → 修补后 `patched`） |

### 软解 + 位图字幕右侧绿色竖条修复实测（v2.2.5，Quadro P620）

**问题**：《虚界之魔兽》S01E01（H.264 High 10 720×480）选 DVD 位图字幕播放时，画面右侧出现约 16 px 宽的亮绿色竖条。

**原因**：2.2.4 的 SWO（CPU 叠字幕）输出格式沿用了原链的 `format=nv12`，再 `hwupload_cuda` 送 NVENC。FFmpeg 在该构建/驱动组合下，**NV12 且宽度不是 32 的倍数**时（720 = 22×32 + 16）每行尾部 16 个亮度列（及约 8 个色度字节）丢失为 0（Y=0、U=V=0 解码即绿色）。隔离测试：同一链改输出 `yuv420p` 后 NVENC 编码再解码，右侧像素完整（720 列均非零）；纯软件 `overlay,format=nv12` 直接进 NVENC 同样复现，确认与 shim 的 hwupload 无关。

**修复**：`fnnv_shim.c` 在 SWO 合成输出处判断：若原输出格式为 `nv12` 且目标宽度 `% 32 != 0`，改用 `yuv420p`（`... overlay=...,format=yuv420p[ov];[ov]hwupload_cuda`，NVENC 可直接接收 CUDA yuv420p 帧）；宽度 32 对齐的 1080p/4K 仍走原 nv12，10-bit `p010le` 路径不变。

| 验证项 | 结果 |
|---|---|
| Hi10P + DVD 位图字幕（sub=3, 720×480） | 修复前右侧 16 列全 0（绿条）；修复后 `Y mid last24` 全部 >18，`nonzero_end=719`；跨 9 个分片抽帧 `green_right=0`，橙色双语字幕正常烧入 |
| Hi10P + subrip / 无字幕 | 正常，右侧完整 |
| 4K HEVC HDR + PGS（sub=7） | 仍硬解硬编，输出 `hevc Main 10 1280×720` |
| 4K HDR 无字幕 | 正常 |
| 全新安装 2.2.5 | CPU 软解兜底自动开启；`payload md5 = active md5 = 133d6974…`，`stale=false`，结论 `patched` |
| 后端 mock 测试 | 10 项全过 |

### GPU 选择序列（selectedGpuSequence）不匹配修复实测（v2.2.7，Quadro P620）

**问题**：驱动 580.142、`nvidia-smi`、`h264_nvenc`/`hevc_nvenc` 全部正常，修复层判定也是 `patched`，但播放始终软解。mediasrv 启动日志为 `gpu enable: false`；`media.gpuInfo` 返回设备 `sequence: 1`、`working: true`、`state: 2`，而 `/usr/trim/etc/mediasrv.conf` 里是 `gpu.selectedGpuSequence: 0`、`gpu.enable: false` —— mediasrv 用 `selectedGpuSequence` 去索引设备列表，得到 `selected sequence list: []`，随后把 `gpu.enable` 强制改回 `false` 并落盘。

**修复**：面板点「修正 GPU 序列」→ 备份 `mediasrv.conf` → 停 mediasrv → 写入 `gpu.enable=true`、`gpu.selectedGpuSequence=1` → 启动服务。服务随后自行回写完整列表：

```json
{"cpu":{"allowDecoding":true},"cache":"/vol1/mediasrv.transcode",
 "gpu":{"enable":true,"selectedGpuSequence":1,
        "selectedGpuList":[{"sequence":1,"vendorId":4318,"deviceId":7350}]}}
```

日志确认 `gpu enable: true, selected sequence list: [1]`；播放 4K HEVC 10bit + Dolby Profile 7 时 `nvidia-smi pmon` 记录 `mediasrv` 进程 `enc` 峰值 99%、`dec` 峰值 41%、framebuffer 732 MB。

**结论**：驱动、内核模块、NVENC/NVDEC、VA-API、container toolkit 均不是根因。VA-API（`nvidia-vaapi-driver` + `LIBVA_WRAP`/`LIBVA_DRIVER_NAME`）实测为可选增强且已全部回滚，唯一决定性变量是 `gpu.selectedGpuSequence` 与设备 `sequence` 是否匹配。

### HEVC 4:4:4（Rext）片源播放超时修复实测（v2.2.6，Quadro P620）

**问题**：《世纪末救世主传说 北斗神拳》S01E01（HEVC Rext `yuv444p10le` 976×720，AC3 双音轨）点击播放 40 秒后失败：`[main] receive_from_worker timeout 40000 ms` → `neSend error, errno=-1`，`getPlayLink` 返回 `errno 4096`。mediasrv 日志：`CUDA decode capability unsupported: codec=hevc pixel_format=yuv444p10le` → `NVIDIA HEVC Rext pipeline: Vulkan shader decode -> NVENC encode`。

**原因**：P620 NVDEC 不支持 HEVC 4:4:4，mediasrv 改走自带 **Vulkan 着色器解码**流水线（FFmpeg `hevc_vulkan_shader`，解码帧在 Vulkan 帧上下文中）。shim 把 Vulkan 帧上下文一律换成 CUDA（`av_hwframe_ctx_alloc` 中 VULKAN→CUDA），着色器解码写 CUDA 帧直接卡死 → worker 40 秒超时。临时禁用 shim 测试该片可正常播放（3 秒 `getPlayLink succ`，`hevc Main 10 976×720` 分片 659,316 B），确认根因。

**修复**：`fnnv_shim.c` 新增 `g_vk_shader_decode` 标记：
1. `av_hwframe_ctx_alloc` 中通过调用者模块（`dladdr`，`libavcodec` 且设备为 Vulkan）识别着色器解码器的帧上下文，保留其 Vulkan 帧上下文不替换（另在 FFmpeg 日志出现 `requires hwaccel *vulkan*` 时也置位，作兜底信号）；
2. 该流水线后续所有 Vulkan 帧上下文分配均保留（`av_hwframe_ctx_init` 本就不动 Vulkan 设备）；
3. `handle_graph` / `avfilter_graph_create_filter` 见到该标记直接保留原始 Vulkan 滤镜链，不再改写成 CUDA 链（原链 `scale_vulkan=w=976:h=720:transpose=none:format=p010,hwupload=derive_device=cuda` 在该流水线里本身可用）。

| 验证项 | 结果 |
|---|---|
| 北斗神拳 S01E01（HEVC Rext 4:4:4 10-bit 976×720） | 修复前 40s 超时 `neSend error -1`；修复后 `getPlayLink succ`（~1s），分片 200 / 659,316 B，输出 `hevc Main 10 976×720 yuv420p10le`，NVENC enc 24% 活跃 |
| 4K HDR + PGS（sub=7） | 正常，硬解硬编，`hevc Main 10 1280×720` |
| 4K HDR 无字幕 | 正常 |
| Hi10P + DVD 字幕（720×480） | 正常，右侧无绿条（`nonzero_end=719`） |
| Hi10P 无字幕 | 正常 |
| 全新安装 2.2.6 | CPU 软解兜底自动开启；`payload md5 = active md5 = 30edf014…`，`stale=false`，`patched` |
| 后端 mock 测试 | 10 项全过 |

## 重装 NAS 后

1. 安装 `fn-nvidia-shim-with-driver-2.2.6.fpk`（或标准版 + 应用中心 `Nvidia-Driver-580`）；装完自动开启 CPU 软解兜底（无需手动操作）
2. 打开面板 → 驱动缺失点「安装显卡驱动（包内自带 580.142）」→ 驱动 OK 后点「启动修补」（会自动预热内核缓存，约 15 秒，只需一次）
3. 之后 H.264 10-bit 等 NVDEC 不支持的片源也能正常播放（CPU 软解 + GPU 编码）

> **P620 等 Pascal 卡只能用 580.xx**，不要切换到 610 驱动。

## 卸载 / 回滚

- 应用中心卸载 `fn-nvidia-shim`：停用并删除界面、`/usr/local/lib/fnnv/`、mediasrv drop-in，重启 mediasrv
- 手动回滚（不动界面）：

```bash
rm -f /etc/systemd/system/mediasrv.service.d/10-fnnv-shim.conf
rm -f /usr/local/lib/fnnv/fnnv_shim.so
systemctl daemon-reload && systemctl restart mediasrv
```

## 说明与限制

- 仅 `x86_64` + NVIDIA 显卡 + 有 `mediasrv.service` 的 fnOS 设备（依赖系统自带 `python3`）
- shim 依赖该版本 fnOS 自带的 mediasrv / FFmpeg 8.1 内部结构（运行期 ABI 探测）；系统大版本升级失效时卸载即恢复
- 面板端口 `18080` 无登录认证，仅适合可信局域网（POST 需 `X-FNNV: 1` 自定义头，防跨站表单误触发）
- 桌面图标/「打开」依赖 fnOS 桌面微应用规范（`ui/config` + `app.sock` 网关）；未立即显示时刷新网页桌面
- `FN_SHIM_SWO=1` 用于 PGS 字幕烧录（软件合成字幕），请勿关闭
- 仅修复 NVIDIA 显卡在飞牛影音中的转码链路，不修改其他系统组件；本项目与飞牛官方无关

## 工程结构

```
fnnv_shim.c                     修复层 shim 源码（LD_PRELOAD）
fpk/                            fpk 工程目录
  manifest                      appname=fn-nvidia-shim, version=2.2.4, 桌面/端口字段
  app/bin/fnnv_shim.so          编译产物 payload（30720 B, md5 caec5eb4...）
  app/server/app.py             后端：检测 + 任务 + 修补/还原/预热/CPU软解/驱动（TCP 18080 + app.sock）
  app/www/index.html            前端单页界面（兼容 /app/fn-nvidia-shim 前缀）
  app/ui/config + images/       桌面图标与统一网关入口
  cmd/                          install / upgrade / uninstall / main 钩子（标准 fnOS 生命周期）
  config/, wizard/, ICON*.PNG   权限、安装向导、图标
tools/pack_fpk.py               本地打包（等价 fnpack build --nosign，流式，支持 --driver / --override）
tools/build_shim.sh             编译 shim（原生 gcc 或 USE_DOCKER=1）
tools/test_ui_mock.py           后端 mock 测试（8 组 10 项，无 NAS 可跑）
up.py                           SSH 上传并执行命令的部署小工具（连接信息走环境变量）
```

## 重新编译

```bash
# 1) 修复层 shim（产物写入 fpk/app/bin/fnnv_shim.so）
./tools/build_shim.sh              # 或 USE_DOCKER=1 ./tools/build_shim.sh

# 2) 标准版 fpk（版本取 fpk/manifest，当前 2.2.7）
python tools/pack_fpk.py --out fn-nvidia-shim.fpk

# 3) 自带驱动版（在 NAS 或任何有 580.142.run 的 Linux 环境）
python3 tools/pack_fpk.py --driver /vol1/@appcenter/Nvidia-Driver-580/NVIDIA-Linux-x86_64-580.142.run \
  --override version=2.2.6 \
  --override 'display_name=NVIDIA 硬解修复（自带驱动）' \
  --override 'desc=带图形界面并内置 NVIDIA 580.142 驱动的飞牛影音硬解修复...' \
  --out fn-nvidia-shim-with-driver.fpk

# 4) 后端 mock 测试
python tools/test_ui_mock.py
```

- 打包器输出结构与 `fnpack 1.3.4 build --nosign` 一致（`app.tgz` + `cmd/` + `config/` + `manifest(checksum=md5(app.tgz))` + `wizard/`）
- 大驱动 `.run` 仅通过 `--driver` 流式打入，不进仓库

## 许可

MIT，见 [LICENSE](LICENSE)。

## 更新记录

- **2.2.7（2027-01-01）** 修复「驱动与 NVENC/NVDEC 全部正常、修复层 `patched` 却始终不硬解」：mediasrv 的 GPU 选择序列与 `media.gpuInfo` 返回的设备 `sequence` 不一致，服务解析出 `selected sequence list: []` 后把 `gpu.enable` 强制改回 `false` 并落盘：
  1. `app.py`：新增 `_gpu_selection_state()`（`media.gpuInfo` + `mediasrv.conf` 比对，4 秒缓存）、`POST /api/gpu/sequence/fix`（备份 → 停服 → 写 `gpu.enable` / `gpu.selectedGpuSequence` → 起服 → 校验日志与 `media.gpuInfo`）、安装/升级钩子 `--ensure-gpu-sequence` 自动校准，读不到 socket 时自动拉起 mediasrv 重试。
  2. 面板：显卡卡片新增「GPU 选择序列」状态行、状态块与「修正 GPU 序列」按钮；判定码 `gpu_sequence` 优先级高于 `patched`，不再误报「修复层已生效」。
  3. 回归：P620 播放 4K HEVC 10bit + Dolby Profile 7 时 `nvidia-smi pmon` 显示 mediasrv `enc` 峰值 99% / `dec` 峰值 41%；修正后 `gpu enable: true, selected sequence list: [1]` 稳定复现。
- **2.2.6（2026-12-21）** 修复 HEVC 4:4:4（Rext）片源播放 40 秒超时失败：
  1. `fnnv_shim.c`：通过调用者模块识别 FFmpeg Vulkan 着色器解码器（`hevc_vulkan_shader`）的帧上下文，保留 Vulkan 设备与原始 Vulkan 滤镜链，不再强换 CUDA。
  2. 回归：北斗神拳 HEVC 4:4:4 正常出片（659 KB 分片、hevc Main 10 976×720、NVENC 活跃）；4K HDR+PGS/无字幕、Hi10P+DVD 字幕/无字幕全部正常；全新安装 2.2.6 自动开启 CPU 软解兜底。
- **2.2.5（2026-12-19）** 修复软解 + 位图字幕片源右侧绿色竖条：
  1. `fnnv_shim.c`：SWO（CPU 叠字幕）合成输出在 `nv12` 且宽度非 32 对齐时改用 `yuv420p`，避免 NVENC/NV12 在 720 等宽度上丢失每行尾部 16 列（Y/U/V 全 0 → 绿色竖条）。
  2. 回归：Hi10P + DVD 字幕（9 个分片抽帧右侧无绿条、橙色字幕正常烧入）、文字字幕、无字幕、4K HDR + PGS / 无字幕全部通过；全新安装 2.2.5 自动开启 CPU 软解兜底。
- **2.2.4（2026-12-19）** 修复软解片源叠加位图字幕烧录失败：
  1. `fnnv_shim.c`：SWO 模式下只有字幕层（带 `[sub]` 标签）的 `hwupload@vulkan_upload` 替换为 `null`，主画面层改为 `hwupload_cuda`。修复 H.264 High 10 等 CPU 软解片源选 DVD/PGS 位图字幕时 `avfilter_graph_config error` / `errno -38`（此前无字幕、文字字幕、硬解片源均正常）。
  2. 面板/后端新增旧版修复层检测（payload 与已部署 `.so` md5 不一致 → 结论 `incomplete`，提示「已部署的修复层不是最新版本」，点「启动修补」即更新）。
  3. 回归：Hi10P+DVD 字幕/文字字幕/无字幕、4K HEVC HDR+PGS/无字幕 全部通过；抽帧确认位图字幕正确烧录。
- **2.2.3（2026-12-19）** CPU 软解兜底（修复 H.264 10-bit / Hi10P 等 NVDEC 不支持片源播放失败）：
  1. 安装/升级钩子自动开启 mediasrv `cpu.allowDecoding=true`（重装后即生效）；执行 `python3 app.py --ensure-cpu-decode`，优先调用 mediasrv 的 `media.cpuSetting`，服务未就绪时兜底直写 `mediasrv.conf`。
  2. 「启动修补」完成后自动确保该开关为开；面板新增「CPU 解码（软解兜底）」状态、状态块与「允许 CPU 解码 / 关闭 CPU 软解」按钮（`POST /api/cpu/enable|disable`）。
  3. 根因：P620 NVDEC 不能解 H.264 High 10，mediasrv 回退 CPU 软解时被默认 `allowDecoding=false` 拒绝，在启动 ffmpeg 之前就报 `init_video_stream_map error, errcode 68157456`；开启后 CPU 软解 → shim `hwupload_cuda` → GPU 缩放/NVENC 正常出片。
- **2.2.2（2026-12-19）** 起播加速（点击播放约 1 秒开始硬解，原 6–15 秒）：
  1. drop-in 增加 `HOME=/root`、`CUDA_CACHE_PATH=/root/.nv/ComputeCache`、`CUDA_CACHE_MAXSIZE=1073741824`，让 CUDA 驱动复用磁盘上的 JIT 内核缓存，不再每次播放都在 CPU 上重新编译 `scale_cuda` / `tonemap_cuda` 的 PTX。
  2. 「启动修补」成功后自动预热内核缓存（一次性约 15 秒），重装 NAS 后第一次播放同样是秒开；面板新增「GPU 内核缓存」状态与「预热加速」按钮（`POST /api/prewarm`）。
  3. 旧版 drop-in 自动识别为 `incomplete` 并提示重新应用；安装/升级钩子改为 `restart`，升级后旧界面进程不会再残留旧版本。
- **2.2.1（2026-12-19）** 修复 shim 两处滤镜链改写缺陷：
  1. 软件帧输入链（`format=p010le,hwupload@vulkan_upload,scale_vulkan=...`，出现在 NVDEC 无法解码、需软件解码的片源，如 H.264 High 10）：此前 SWO 模式把 `hwupload@vulkan_upload` 一律替换为 `null`，导致 `scale_cuda` 收到软件帧、图配置报 `-38 ENOSYS`；现对非字幕链改为 `hwupload_cuda`，字幕链仍为 `null`。
  2. SWO 字幕合成链结尾此前硬编码 `format=p010le`：8-bit SDR 片源烧录 DVD/PGS 字幕时输出 10-bit 帧与编码器（nv12/8-bit）不匹配，`avcodec_open2` 失败 `-38`；现按原链目标格式输出（`nv12` / `p010le` 跟随 `scale_vulkan format=...`）。
- 已知限制：H.264 High 10（10-bit H.264）无法由 P620 NVDEC 硬解，v2.2.3 起通过「CPU 软解兜底」自动改走 CPU 软解 + GPU 编码（该开关需保持开启）；若手动关闭则仍会 `init_video_stream_map error, errcode 68157456`。WMV1 等 mediasrv 本身不支持的编码仍无法转码。
