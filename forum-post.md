# 【第三方应用】让飞牛影音真正用上 NVIDIA 硬解硬编（带图形面板，可一键修补/还原，自带 580 驱动版）

> 非官方第三方应用，GitHub 开源：https://github.com/liangpangzhi/fn-nvidia-shim

## 起因

在 NVIDIA 显卡（实测 Quadro P620）的飞牛 NAS 上播 4K HEVC 10bit 视频时，网页版飞牛影音转码失败，GPU 利用率几乎为 0，mediasrv 日志报：

```
NVIDIA filter input: CUDA -> Vulkan device transfer, 3840x2160 p010le
abort ... errno -12, msg 'Cannot allocate memory'
```

原因是 mediasrv 的 NVIDIA 转码滤镜链走的是 Vulkan，却只创建了 CUDA 设备，FFmpeg 跨 API 转帧失败。单纯换驱动解决不了。

## 做了什么

用一个 `LD_PRELOAD` 修复层（`fnnv_shim.so`）注入 mediasrv，在运行期：

- 把 Vulkan 滤镜链改写为**纯 CUDA**：`scale_cuda` + `tonemap_cuda`（B2390 / peak 100），解码/转码/编码全程走 GPU；
- 帧上下文从 Vulkan 替换为 CUDA；
- PGS 位图字幕：GPU 解码+色调映射 → 下载到 CPU 软件 overlay 叠字幕 → 回传 GPU（`p010le`）编码，字幕正常烧录；
- 普通视频不带字幕时保持原有 GPU 10bit 路径，无额外开销。

## 应用功能

- **图形面板**（桌面图标 / 应用中心「打开」/ `http://NAS-IP:18080`）
- **先检测再修补**：检测显卡、驱动版本、mediasrv、修复层、最近报错；确认需要修补后**手动点「启动修补」**，安装后不会私自改系统
- **一键还原**：「停止修补并还原」恢复默认链路；卸载完整清理
- **驱动管理**：检测驱动是否为正确的 580 系列，可安装/修复（P620 等 Pascal 卡请勿切 610）
- **自带驱动版**：内置 NVIDIA 580.142 安装器，不依赖应用中心驱动应用、可离线安装，重装系统后只装这一个包即可
- **起播加速**：启用 CUDA 内核缓存并自动预热，点击视频后约 1 秒就开始 GPU 硬解（原来要等 6–15 秒）
- **CPU 软解兜底**：安装后自动开启（`cpu.allowDecoding=true`），H.264 10-bit（Hi10P）这类 NVDEC 不支持的片源自动改走「CPU 软解 + GPU 缩放/编码」，不再报错放不了；面板可随时开关
- **软解+位图字幕修复**（v2.2.4）：H.264 10-bit 等软解片源选 PGS/DVD 位图字幕时不再报 `errno -38`，字幕正常烧录；面板会自动识别旧版修复层并提示一键更新
- **右侧绿色竖条修复**（v2.2.5）：软解 + 位图字幕、宽度非 32 对齐（如 720×480）的片源右侧不再出现 16px 绿色竖条（SWO 输出由 nv12 改为 yuv420p）
- **HEVC 4:4:4 片源修复**（v2.2.6）：NVDEC 不支持的 HEVC 4:4:4（Rext）片源改走 mediasrv 自带 Vulkan 着色器解码，修复层不再抢占其 Vulkan 帧上下文，播放不再 40 秒超时 `neSend error`

## 实测（Quadro P620 / 驱动 580.142 / 4K HEVC 10bit + PGS 字幕）

- 修补后 `getPlayLink` 返回成功，分片 2.25 MB，`hevc, 3840x2160, yuv420p10le`
- `nvidia-smi pmon`：mediasrv 的 enc 峰值 99% / dec 62%，确认硬解硬编在跑
- 抽帧逐像素对比：PGS 中文字幕正确烧入画面
- 还原/卸载后回到原始行为，mediasrv 正常运行；标准版、自带驱动版均已实机验证
- 起播速度（v2.2.2）：4K HEVC 10bit HDR + PGS 字幕点击到可播放由 ~16.5 秒降到 ~1.6 秒（getPlayLink 15.5 秒 → 1.0 秒）；1080p 由 ~6.4 秒降到 ~1.4 秒
- CPU 软解兜底（v2.2.3）：H.264 High 10 720×480 片源（P620 NVDEC 不支持）原本 `getPlayLink` 失败 `errno 68157456`，开启后 0.7–0.9 秒起片、正常出 `h264 Main 720×480`，pmon 显示 NVENC 活跃；4K HEVC 硬解硬编不受影响
- 软解+位图字幕（v2.2.4）：H.264 High 10 + DVD 位图字幕抽帧确认字幕正确烧入画面，4K HEVC HDR+PGS 仍硬解硬编
- 绿色竖条修复（v2.2.5）：H.264 High 10 720×480 + DVD 位图字幕跨 9 个分片抽帧，右侧 720 列完整无绿条、橙色字幕正常烧入；4K HDR+PGS 仍硬解硬编
- HEVC 4:4:4 修复（v2.2.6）：《北斗神拳》HEVC Rext 976×720 修复前 40 秒超时 `neSend error -1`，修复后约 1 秒起片（分片 659 KB，hevc Main 10 976×720，NVENC 活跃）；4K HDR+PGS、Hi10P+位图字幕回归正常

## 安装

1. 下载 `.fpk`（见下方）
2. 应用中心 → 手动安装 → 选择 fpk（无签名包会提示接受风险，确认即可）
3. 打开「NVIDIA 硬解修复」面板 → 检测 → 按提示装驱动 → 点「启动修补」（安装时已自动开启 CPU 软解兜底；首次修补会自动预热内核缓存约 15 秒，只需一次）
4. 播视频验证，`nvidia-smi pmon -c 3 -s u` 看 enc/dec 列是否活跃

## 下载（GitHub Releases）

- 标准版 v2.2.6：https://github.com/liangpangzhi/fn-nvidia-shim/releases/download/v2.2.6/fn-nvidia-shim-2.2.6.fpk （约 41 KB）
- 自带驱动版 v2.2.6：https://github.com/liangpangzhi/fn-nvidia-shim/releases/download/v2.2.6/fn-nvidia-shim-with-driver-2.2.6.fpk （约 378 MB）
- 旧版：v2.1.0 / v2.2.0 / v2.2.1 / v2.2.2 / v2.2.3 / v2.2.4 / v2.2.5（见 Releases 页面）

源码与说明：https://github.com/liangpangzhi/fn-nvidia-shim

## 注意事项

- 仅支持 `x86_64` + NVIDIA 显卡的 fnOS（依赖系统自带 `python3`）
- 依赖当前版本 mediasrv / FFmpeg 8.1 内部结构（运行期 ABI 探测），系统大版本升级后若失效，卸载即恢复
- 面板端口 18080 无登录认证，请只在可信局域网使用
- 两个版本 appname 相同，互斥，切换前先卸载旧版
- 本项目与飞牛官方无关，按 MIT 协议开源，欢迎测试反馈
