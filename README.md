# fn-nvidia-shim — 飞牛影音 NVIDIA 硬解修复（图形界面版）

> 第三方非官方应用包（fnOS `.fpk`）。让飞牛影音（mediasrv / FFmpeg 8.1）在 NVIDIA 显卡上真正走 **NVDEC 硬解 + NVENC 硬编**，并修复 PGS 位图字幕烧录；附带图形化面板，先检测、再手动修补，随时可还原。

## 版本与下载

发布包见本仓库 **Releases**：

| 版本 | 文件 | 大小 | md5 | 说明 |
|---|---|---|---|---|
| v2.1.0 | `fn-nvidia-shim-2.1.0.fpk` | 34,972 B | `a8d99e016681934d8af696cbe1550876` | 标准版：检测面板 + 一键修补/还原 + 驱动安装（调用应用中心 `Nvidia-Driver-580`） |
| v2.2.0 | `fn-nvidia-shim-with-driver-2.2.0.fpk` | 396,601,720 B（约 378 MB） | `acef635df43526b0c03175eb7b236572` | **自带驱动版**：额外内置 NVIDIA 580.142 安装器，可离线安装驱动 |

两个包 appname 都是 `fn-nvidia-shim`，互斥，装哪个就以哪个运行（切换需先卸载旧版）。源码当前版本为 **2.2.0**（含自带驱动能力），按下方「重新编译」可自行打标准版或自带驱动版。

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
> 安装只部署界面并启动面板（`cmd/main`，应用中心状态为 running），**不会自动改动 mediasrv**。

打开界面：

- 飞牛桌面 **NVIDIA 硬解修复** 图标（刚装完如未出现，刷新网页桌面或重登录）
- 应用中心 → NVIDIA 硬解修复 → **打开**
- 浏览器直接访问 `http://<NAS-IP>:18080`（也支持经网关 `/app/fn-nvidia-shim`）

操作流程：

1. 打开页面自动检测（或点「重新检测」）；
2. 按结论横幅操作：
   - **检测完成：需要修补** → 点「启动修补」；
   - **请先安装/修复显卡驱动** → 点「安装正确显卡驱动（Nvidia-Driver-580）」（自带驱动版则为「安装显卡驱动（包内自带 580.142，离线）」）或「修复并切换到 580 驱动」；
   - **修复层已生效，无需修补** → 已是硬解链路；
3. 需要恢复系统默认行为：点「停止修补并还原」；卸载应用则完整清理。

### 检测逻辑（简要）

- **GPU**：`nvidia-smi` 读取型号/驱动/显存；无驱动时读 `/sys/bus/pci/devices` 的 NVIDIA PCI 设备判断硬件存在
- **驱动**：要求 580 系列（`Nvidia-Driver-580`）。未安装 / 版本不匹配（如 610）/ 已装但不可用 → 分别给出安装或修复动作
- **mediasrv**：unit 是否存在、active、PID、版本（`/usr/trim/logs/mediasrv.log`）
- **修复层**：payload 是否存在、`.so` 是否部署、drop-in 是否有效、mediasrv 进程 `/proc/<pid>/maps` 是否已加载 `fnnv_shim.so`
- **日志**：本次启动以来的 `errno -12` / `abort` / transfer 等错误
- **结论优先级**：环境不支持 → 无 NVIDIA 显卡 → 驱动未就绪 → 需要修补 → 修复层不完整 → 已生效

### 界面 API（JSON）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET | `/api/status` | 完整检测结果 + 结论（verdict） |
| POST | `/api/repair/apply` | 手动启动修补（需请求头 `X-FNNV: 1`） |
| POST | `/api/repair/restore` | 停止修补并还原 |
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

## 重装 NAS 后

1. 安装 `fn-nvidia-shim-with-driver-2.2.0.fpk`（或标准版 + 应用中心 `Nvidia-Driver-580`）
2. 打开面板 → 驱动缺失点「安装显卡驱动（包内自带 580.142）」→ 驱动 OK 后点「启动修补」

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
  manifest                      appname=fn-nvidia-shim, version=2.2.0, 桌面/端口字段
  app/bin/fnnv_shim.so          编译产物 payload（30720 B, md5 e89cc558...）
  app/server/app.py             后端：检测 + 任务 + 修补/还原/驱动（TCP 18080 + app.sock）
  app/www/index.html            前端单页界面（兼容 /app/fn-nvidia-shim 前缀）
  app/ui/config + images/       桌面图标与统一网关入口
  cmd/                          install / upgrade / uninstall / main 钩子（标准 fnOS 生命周期）
  config/, wizard/, ICON*.PNG   权限、安装向导、图标
tools/pack_fpk.py               本地打包（等价 fnpack build --nosign，流式，支持 --driver / --override）
tools/build_shim.sh             编译 shim（原生 gcc 或 USE_DOCKER=1）
tools/test_ui_mock.py           后端 mock 测试（5 个场景，无 NAS 可跑）
up.py                           SSH 上传并执行命令的部署小工具（连接信息走环境变量）
```

## 重新编译

```bash
# 1) 修复层 shim（产物写入 fpk/app/bin/fnnv_shim.so）
./tools/build_shim.sh              # 或 USE_DOCKER=1 ./tools/build_shim.sh

# 2) 标准版 fpk（版本取 fpk/manifest，当前 2.2.0）
python tools/pack_fpk.py --out fn-nvidia-shim.fpk

# 3) 自带驱动版（在 NAS 或任何有 580.142.run 的 Linux 环境）
python3 tools/pack_fpk.py --driver /vol1/@appcenter/Nvidia-Driver-580/NVIDIA-Linux-x86_64-580.142.run \
  --override version=2.2.0 \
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

- **2.2.1（2026-12-19）** 修复 shim 两处滤镜链改写缺陷：
  1. 软件帧输入链（`format=p010le,hwupload@vulkan_upload,scale_vulkan=...`，出现在 NVDEC 无法解码、需软件解码的片源，如 H.264 High 10）：此前 SWO 模式把 `hwupload@vulkan_upload` 一律替换为 `null`，导致 `scale_cuda` 收到软件帧、图配置报 `-38 ENOSYS`；现对非字幕链改为 `hwupload_cuda`，字幕链仍为 `null`。
  2. SWO 字幕合成链结尾此前硬编码 `format=p010le`：8-bit SDR 片源烧录 DVD/PGS 字幕时输出 10-bit 帧与编码器（nv12/8-bit）不匹配，`avcodec_open2` 失败 `-38`；现按原链目标格式输出（`nv12` / `p010le` 跟随 `scale_vulkan format=...`）。
- 已知限制（mediasrv 自身，与 shim 无关）：H.264 High 10（10-bit H.264）片源在 GPU 转码链路下 `init_video_stream_map error, errcode 68157456`（无 shim 同样报错），需等待飞牛修复或使用直连/软解。
