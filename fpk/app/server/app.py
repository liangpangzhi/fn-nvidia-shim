#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fn-nvidia-shim Web UI backend.

Serves the management page and exposes a small JSON API:
  GET  /api/health
  GET  /api/status
  POST /api/repair/apply      manually enable the CUDA rewrite shim
  POST /api/repair/restore    remove the shim, restore stock mediasrv
  POST /api/prewarm           pre-compile the CUDA filter kernels into the cache
  POST /api/cpu/enable        allow mediasrv CPU (software) decoding fallback
  POST /api/cpu/disable       disallow CPU decoding fallback
  POST /api/gpu/sequence/fix  rewrite mediasrv gpu.selectedGpuSequence
                              when it no longer matches the real GPU
  POST /api/driver/install    install the correct NVIDIA driver app
  POST /api/driver/repair     re-select the 580 driver runtime (repair)
  GET  /api/task?id=...

Only fixed commands are executed; no user supplied strings reach a shell.
Runs as root (installed by the fpk as a systemd unit).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import atexit
import signal
import socket
import socketserver

APP_NAME = "fn-nvidia-shim"
APP_VERSION = "2.2.7"
UI_DIR = os.path.dirname(os.path.abspath(__file__))

ROOT = os.environ.get("FNV_ROOT", "").rstrip("/\\")


def P(*parts):
    """Absolute target path, optionally rooted under FNV_ROOT for tests."""
    rel = "/".join(str(p).strip("/") for p in parts)
    if not ROOT:
        return "/" + rel
    return os.path.join(ROOT, *rel.split("/"))


# ---------------------------------------------------------------- paths
_HERE = os.path.dirname(os.path.abspath(__file__))
if os.environ.get("FNV_APPDIR"):
    TARGET_DIR = os.environ["FNV_APPDIR"]
elif ROOT:
    TARGET_DIR = P("vol1/@appcenter/fn-nvidia-shim")
else:
    TARGET_DIR = "/var/apps/fn-nvidia-shim/target"


def _first_file(paths):
    for item in paths:
        if item and os.path.isfile(item):
            return item
    return paths[-1] if paths else ""


LIB_DIR = P("usr/local/lib/fnnv")
PAYLOAD = _first_file([
    os.environ.get("FNV_PAYLOAD", ""),
    os.path.join(TARGET_DIR, "bin", "fnnv_shim.so"),
    os.path.join(_HERE, "..", "bin", "fnnv_shim.so"),
    os.path.join(LIB_DIR, "payload", "fnnv_shim.so"),
])
ACTIVE_SO = os.path.join(LIB_DIR, "fnnv_shim.so")
DROPIN_DIR = P("etc/systemd/system/mediasrv.service.d")
DROPIN = os.path.join(DROPIN_DIR, "10-fnnv-shim.conf")
MEDIASRV_LOG = P("usr/trim/logs/mediasrv.log")
MEDIASRV_CONF = P("usr/trim/etc/mediasrv.conf")
MEDIASRV_SOCKET = P("var/run/mediasrv.socket")
APPCENTER_CLI = P("usr/trim/bin/appcenter-cli")

DRIVER_APP = "Nvidia-Driver-580"
DRIVER_MAJOR = 580
DRIVER_SWITCH_CANDIDATES = [
    P("vol1/@appcenter/Nvidia-Driver-580/nvidia-runtime-switch"),
    P("var/apps/Nvidia-Driver-580/target/nvidia-runtime-switch"),
]

# Fast start: mediasrv.service ships without HOME, so the CUDA
# driver silently skips its on-disk JIT cache (~/.nv/ComputeCache) and has to
# re-compile every scale_cuda / tonemap_cuda kernel from PTX on the CPU for
# every playback (15 s for 4K HDR, 6 s for 1080p).  Exporting HOME and
# CUDA_CACHE_PATH turns that into a cache hit: the same playback starts in ~1 s.
CUDA_CACHE_ENV_PATH = "/root/.nv/ComputeCache"
CUDA_CACHE_MAXSIZE = "1073741824"
CUDA_CACHE_DIR = P("root/.nv/ComputeCache")
MEDIASRV_FFMPEG = P("usr/trim/lib/mediasrv/ffmpeg")
MEDIASRV_LIB_PATH = P("usr/trim/lib/mediasrv/lib") + ":" + P("usr/trim/lib")
# graph that loads both CUDA filter modules (scale_cuda + tonemap_cuda), the
# same PTX embedded in libavfilter.so.11 that mediasrv uses in-process
PREWARM_FILTER = (
    "color=c=black:s=256x144:r=25:d=1,"
    "setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc,"
    "format=p010le,hwupload_cuda,scale_cuda=w=128:h=72:format=p010le,"
    "tonemap_cuda=tonemap=bt2390:peak=100:desat=0:format=nv12,"
    "hwdownload,format=nv12[o]"
)

DROPIN_BODY = (
    "[Service]\n"
    'Environment="LD_PRELOAD=/usr/local/lib/fnnv/fnnv_shim.so"\n'
    'Environment="FN_SHIM_MODE=rewrite"\n'
    'Environment="FN_SHIM_SWO=1"\n'
    'Environment="HOME=/root"\n'
    'Environment="CUDA_CACHE_PATH=%s"\n'
    'Environment="CUDA_CACHE_MAXSIZE=%s"\n'
) % (CUDA_CACHE_ENV_PATH, CUDA_CACHE_MAXSIZE)

# ---------------------------------------------------------------- helpers


def md5_file(path):
    import hashlib
    try:
        h = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return ""


def read_text(path, limit=None):
    try:
        with open(path, "rb") as f:
            if limit:
                try:
                    f.seek(-limit, os.SEEK_END)
                except OSError:
                    f.seek(0)
            return f.read().decode("utf-8", "replace")
    except Exception:
        return ""


def driver_switch_path():
    for p in DRIVER_SWITCH_CANDIDATES:
        if os.path.isfile(p):
            return p
    return None


def sh(cmd, timeout=60):
    """Run a fixed command; returns (rc, stdout, stderr)."""
    mock = os.environ.get("FNV_MOCK_FILE")
    if mock:
        logf = os.environ.get("FNV_MOCK_LOG")
        if logf:
            try:
                with open(logf, "a", encoding="utf-8") as lf:
                    lf.write(cmd + "\n")
            except Exception:
                pass
        try:
            with open(mock, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as exc:
            return 127, "", "mock load error: %s" % exc
        for rule in data.get("rules", []):
            if rule.get("match", "") in cmd:
                cond = rule.get("when_file_exists")
                if cond:
                    cond_path = cond if os.path.isabs(cond) else P(cond)
                    if not os.path.exists(cond_path):
                        continue
                for rel in rule.get("touch", []) or []:
                    try:
                        tpath = rel if os.path.isabs(rel) else P(rel)
                        os.makedirs(os.path.dirname(tpath), exist_ok=True)
                        with open(tpath, "w", encoding="utf-8") as tf:
                            tf.write("1")
                    except Exception:
                        pass
                for rel, content in (rule.get("write") or {}).items():
                    try:
                        tpath = rel if os.path.isabs(rel) else P(rel)
                        os.makedirs(os.path.dirname(tpath), exist_ok=True)
                        with open(tpath, "w", encoding="utf-8", newline="") as wf:
                            wf.write(content)
                    except Exception:
                        pass
                return int(rule.get("rc", 0)), rule.get("out", ""), rule.get("err", "")
        return 127, "", "[mock] no rule for: " + cmd
    try:
        p = subprocess.run(
            cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout,
        )
        return (
            p.returncode,
            p.stdout.decode("utf-8", "replace"),
            p.stderr.decode("utf-8", "replace"),
        )
    except subprocess.TimeoutExpired:
        return 124, "", "timeout after %ss: %s" % (timeout, cmd)
    except Exception as exc:
        return 127, "", str(exc)


def clean_output(text, limit=1600):
    text = (text or "").replace("\r", "\n")
    lines = [ln.rstrip() for ln in text.split("\n") if ln.strip()]
    out = "\n".join(lines)
    if len(out) > limit:
        out = out[:limit] + "\n... (截断)"
    return out


def _is_active(unit):
    rc, out, err = sh("systemctl is-active %s" % unit, timeout=10)
    val = (out or err).strip().splitlines()
    return (val[-1].strip() if val else "unknown") == "active"


def _main_pid(unit):
    rc, out, err = sh("systemctl show -p MainPID --value %s" % unit, timeout=10)
    try:
        return int(out.strip().splitlines()[0])
    except Exception:
        return 0


def _unit_exists(unit_file):
    rc, out, err = sh("systemctl cat %s" % unit_file, timeout=10)
    return rc == 0 and bool((out or "").strip())


def _proc_loaded(pid):
    """True/False if /proc is readable, None when unknown (non-Linux/mock)."""
    if not pid:
        return False
    maps = "/proc/%d/maps" % pid
    if not os.path.exists(maps):
        return None
    try:
        with open(maps, "r", errors="ignore") as f:
            return "fnnv_shim.so" in f.read()
    except Exception:
        return None


def _gpu_info():
    rc, out, err = sh(
        "nvidia-smi --query-gpu=name,driver_version,memory.total,memory.used,"
        "utilization.gpu --format=csv,noheader", timeout=20)
    info = {
        "found": False, "name": "", "driver_version": "", "driver_major": 0,
        "memory_total": "", "memory_used": "", "utilization": "", "error": "",
    }
    if rc != 0 or not out.strip():
        info["error"] = clean_output(err or out or "nvidia-smi 未返回数据", 300)
        return info
    line = out.strip().splitlines()[0]
    parts = [x.strip() for x in line.split(",")]
    if len(parts) < 2 or not parts[0]:
        info["error"] = "nvidia-smi 输出无法解析: " + line[:200]
        return info
    info.update({
        "found": True,
        "name": parts[0],
        "driver_version": parts[1],
        "memory_total": parts[2] if len(parts) > 2 else "",
        "memory_used": parts[3] if len(parts) > 3 else "",
        "utilization": parts[4] if len(parts) > 4 else "",
    })
    try:
        info["driver_major"] = int(parts[1].split(".")[0])
    except Exception:
        info["driver_major"] = 0
    return info


def _hw_present():
    base = P("sys/bus/pci/devices")
    if os.path.isdir(base):
        try:
            for name in os.listdir(base):
                vendor = read_text(os.path.join(base, name, "vendor")).strip().lower()
                if vendor == "0x10de":
                    return True
            return False
        except Exception:
            pass
    rc, out, err = sh("lspci -nn", timeout=15)
    txt = (out or "").lower()
    return ("10de" in txt) or ("nvidia" in txt)


def _session_errors():
    """Errors emitted by mediasrv since its latest 'version x.y.z' startup."""
    tail = read_text(MEDIASRV_LOG, limit=300000)
    lines = tail.splitlines()
    start = 0
    for i, ln in enumerate(lines):
        if re.search(r"\[info\]\s+version\s+\d+\.\d+\.\d+", ln):
            start = i
    session = lines[start:]
    errs = [
        ln.strip() for ln in session
        if re.search(r"\[error\]|errno -\d+|\babort\b|abort,|Vulkan.*fail|CUDA_ERROR", ln, re.I)
    ]
    return {
        "session_error_count": len(errs),
        "last_error": errs[-1][:300] if errs else "",
        "session_lines": len(session),
    }


def _mediasrv_version():
    tail = read_text(MEDIASRV_LOG, limit=12000)
    m = re.findall(r"\[info\]\s+version\s+(\d+\.\d+\.\d+)", tail)
    return m[-1] if m else ""


def _cuda_cache_state():
    """Count compiled-kernel files in the CUDA compute cache directory."""
    entries = 0
    try:
        for _dirpath, _dirs, files in os.walk(CUDA_CACHE_DIR):
            for name in files:
                if name != "index":
                    entries += 1
    except Exception:
        pass
    return {
        "dir": CUDA_CACHE_DIR,
        "exists": os.path.isdir(CUDA_CACHE_DIR),
        "entries": entries,
        # scale_cuda + tonemap_cuda produce several kernel entries on first run
        "warm": entries >= 2,
    }


def _cpu_decode_state():
    """mediasrv cpu.allowDecoding: may it fall back to the CPU decoder?

    NVDEC on Pascal (and many other GPUs) cannot decode H.264 10-bit
    (Hi10P).  With allowDecoding=false mediasrv reports "using software
    decoder" and then aborts with init_video_stream_map error 68157456, so
    getPlayLink fails before ffmpeg is even started.  Setting it to true lets
    mediasrv software-decode such files and hand the frames to the GPU for
    scaling/encoding (the shim already uploads software frames to CUDA).
    """
    exists = os.path.isfile(MEDIASRV_CONF)
    allow = False
    if exists:
        try:
            conf = json.loads(read_text(MEDIASRV_CONF) or "{}")
            cpu = conf.get("cpu") if isinstance(conf, dict) else None
            if isinstance(cpu, dict):
                allow = bool(cpu.get("allowDecoding", False))
        except Exception:
            allow = False
    return {
        "allow_decoding": allow,
        "conf_path": MEDIASRV_CONF,
        "conf_exists": exists,
        "socket_exists": os.path.exists(MEDIASRV_SOCKET),
    }


# ---------------------------------------------------------------- gpu select
# 飞牛影音 keeps its own GPU selection in /usr/trim/etc/mediasrv.conf:
#   gpu.enable, gpu.selectedGpuSequence, gpu.selectedGpuList
# mediasrv feeds selectedGpuSequence into its device list taken from
# media.gpuInfo.  When the stored value no longer matches the real device
# "sequence" (e.g. a leftover 0 while the only GPU reports 1) the service logs
# "selected sequence list: []", force-writes gpu.enable=false back to disk and
# silently stops using the GPU - with a perfectly healthy driver, NVENC and
# NVDEC.  Nothing in the shim layer can fix that, so 2.2.7 detects and repairs
# the selection itself.
_GPU_INFO_CACHE = {"t": 0.0, "data": None}
GPU_INFO_TTL = 4.0


def _gpu_conf_state():
    """gpu section of mediasrv.conf (enable / selectedGpuSequence / list)."""
    exists = os.path.isfile(MEDIASRV_CONF)
    gpu = {}
    if exists:
        try:
            conf = json.loads(read_text(MEDIASRV_CONF) or "{}")
            if isinstance(conf, dict) and isinstance(conf.get("gpu"), dict):
                gpu = conf["gpu"]
        except Exception:
            gpu = {}
    sel = gpu.get("selectedGpuSequence", None)
    try:
        sel = int(sel)
    except Exception:
        sel = None
    return {
        "conf_path": MEDIASRV_CONF,
        "conf_exists": exists,
        "enable": bool(gpu.get("enable", False)),
        "selected_sequence": sel,
        "selected_list": gpu.get("selectedGpuList") or [],
    }


def _gpu_info_live(timeout=8, use_cache=True):
    """Ask mediasrv (media.gpuInfo) which GPU devices it actually sees."""
    now = time.time()
    if use_cache and _GPU_INFO_CACHE["data"] is not None and now - _GPU_INFO_CACHE["t"] < GPU_INFO_TTL:
        return _GPU_INFO_CACHE["data"]
    info = {"ok": False, "devices": [], "selected_sequence": None,
            "enable": None, "error": ""}
    ok, raw = _mediasrv_request({"req": "media.gpuInfo"}, timeout=timeout)
    if not ok:
        info["error"] = raw
    else:
        try:
            resp = json.loads(raw)
        except Exception:
            resp = None
            info["error"] = "media.gpuInfo 响应解析失败：%s" % raw[:160]
        if isinstance(resp, dict):
            if resp.get("result") not in (None, "succ"):
                info["error"] = "mediasrv 返回：%s" % raw[:160]
            else:
                devs = []
                for item in (resp.get("gpu") or []):
                    if not isinstance(item, dict):
                        continue
                    try:
                        seq = int(item.get("sequence"))
                    except Exception:
                        seq = None
                    devs.append({
                        "sequence": seq,
                        "model": str(item.get("model") or ""),
                        "working": bool(item.get("working", False)),
                        "state": item.get("state"),
                        "reason": item.get("reason"),
                    })
                info["devices"] = devs
                info["ok"] = True
                try:
                    info["selected_sequence"] = int(resp.get("selectedSequence"))
                except Exception:
                    info["selected_sequence"] = None
                info["enable"] = bool(resp.get("enable", False))
        elif resp is not None:
            info["error"] = "media.gpuInfo 响应格式异常：%s" % raw[:160]
    _GPU_INFO_CACHE["t"] = time.time()
    _GPU_INFO_CACHE["data"] = info
    return info


def _gpu_selection_state():
    """Compare mediasrv.conf gpu selection with the live device sequence."""
    conf = _gpu_conf_state()
    live = _gpu_info_live()
    state = {
        "available": bool(live["ok"]),
        "error": live["error"],
        "devices": live["devices"],
        "expected_sequence": None,
        "configured_sequence": conf["selected_sequence"],
        "configured_enable": conf["enable"],
        "selected_list": conf["selected_list"],
        "mediasrv_enable": live["enable"],
        "mediasrv_selected_sequence": live["selected_sequence"],
        "conf_path": conf["conf_path"],
        "mismatch": False,
        "needed": False,
        "reason": "",
    }
    if not live["ok"]:
        state["reason"] = live["error"] or "mediasrv 未响应 media.gpuInfo"
        return state
    target = None
    for dev in live["devices"]:
        if dev["working"] and dev["sequence"] is not None:
            target = dev["sequence"]
            break
    if target is None:
        for dev in live["devices"]:
            if dev["sequence"] is not None:
                target = dev["sequence"]
                break
    state["expected_sequence"] = target
    if target is None:
        state["reason"] = "mediasrv 未上报可用的 GPU 设备（驱动或服务未就绪）"
        return state
    listed = []
    for item in conf["selected_list"]:
        if isinstance(item, dict):
            try:
                listed.append(int(item.get("sequence")))
            except Exception:
                pass
    mismatch = (
        conf["selected_sequence"] is None
        or conf["selected_sequence"] != target
        or (bool(listed) and target not in listed)
    )
    disabled = (not conf["enable"]) or (live["enable"] is False)
    state["mismatch"] = bool(mismatch)
    state["needed"] = bool(mismatch or disabled)
    if conf["selected_sequence"] is None:
        state["reason"] = "配置未设置 gpu.selectedGpuSequence（设备实际 sequence=%s）" % target
    elif conf["selected_sequence"] != target:
        state["reason"] = "配置 gpu.selectedGpuSequence=%s 与设备实际 sequence=%s 不一致" % (
            conf["selected_sequence"], target)
    elif listed and target not in listed:
        state["reason"] = "gpu.selectedGpuList（%s）不含设备实际 sequence=%s" % (
            ",".join(str(x) for x in listed), target)
    elif disabled:
        state["reason"] = "GPU 未启用（gpu.enable=false），但设备 sequence=%s 可用" % target
    return state


def _write_gpu_selection_conf(sequence):
    """Back mediasrv.conf up, then set gpu.enable + gpu.selectedGpuSequence."""
    import shutil as _shutil
    backup = ""
    conf = {}
    if os.path.isfile(MEDIASRV_CONF):
        try:
            conf = json.loads(read_text(MEDIASRV_CONF) or "{}")
        except Exception:
            conf = {}
        try:
            backup = MEDIASRV_CONF + ".fnnv.%s.bak" % datetime.now().strftime("%Y%m%d%H%M%S")
            _shutil.copy2(MEDIASRV_CONF, backup)
        except Exception:
            backup = ""
    if not isinstance(conf, dict):
        conf = {}
    gpu = conf.get("gpu")
    if not isinstance(gpu, dict):
        gpu = {}
        conf["gpu"] = gpu
    gpu["enable"] = True
    gpu["selectedGpuSequence"] = int(sequence)
    # mediasrv rebuilds the full list itself once the sequence resolves
    gpu.pop("selectedGpuList", None)
    try:
        os.makedirs(os.path.dirname(MEDIASRV_CONF), exist_ok=True)
        tmp = MEDIASRV_CONF + ".fnnv.tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(conf, ensure_ascii=False, separators=(",", ":")))
        os.replace(tmp, MEDIASRV_CONF)
    except Exception:
        return backup
    _GPU_INFO_CACHE["data"] = None
    return backup


def _mediasrv_request(payload, timeout=10):
    """POST a JSON request to mediasrv's unix socket; returns (ok, raw)."""
    import http.client

    if not os.path.exists(MEDIASRV_SOCKET):
        return False, "未找到 mediasrv socket（%s）" % MEDIASRV_SOCKET

    class _UnixHTTPConnection(http.client.HTTPConnection):
        def __init__(self, path, timeout):
            http.client.HTTPConnection.__init__(self, "localhost", timeout=timeout)
            self._unix_path = path

        def connect(self):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(self.timeout)
            s.connect(self._unix_path)
            self.sock = s

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    conn = _UnixHTTPConnection(MEDIASRV_SOCKET, timeout)
    try:
        conn.request("POST", "/api/v1/media", body=data, headers={
            "Content-Type": "application/json", "Content-Length": str(len(data))})
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", "replace")
        if resp.status != 200:
            return False, "HTTP %s: %s" % (resp.status, raw[:200])
        return True, raw
    except Exception as exc:
        return False, str(exc)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _mediasrv_cpu_setting(allow, timeout=10):
    """Persist mediasrv cpu.allowDecoding via its own API; returns (ok, msg)."""
    if os.environ.get("FNV_MOCK_FILE"):
        rc, out, err = sh("mediasrv cpuSetting allowDecoding=%s" % (
            "true" if allow else "false"), timeout=timeout)
        return (rc == 0 and '"result":"succ"' in (out or "")), ((out or err or "").strip())
    ok, raw = _mediasrv_request({"req": "media.cpuSetting", "allowDecoding": bool(allow)}, timeout)
    if not ok:
        return False, raw
    try:
        resp = json.loads(raw)
    except Exception:
        return False, "响应解析失败：%s" % raw[:160]
    if isinstance(resp, dict) and resp.get("result") == "succ":
        return True, ""
    return False, "mediasrv 返回：%s" % raw[:160]


def _write_cpu_allow_conf(allow):
    """Last-resort fallback: edit mediasrv.conf directly (service stopped)."""
    try:
        os.makedirs(os.path.dirname(MEDIASRV_CONF), exist_ok=True)
        conf = {}
        if os.path.isfile(MEDIASRV_CONF):
            try:
                conf = json.loads(read_text(MEDIASRV_CONF) or "{}")
            except Exception:
                conf = {}
        if not isinstance(conf, dict):
            conf = {}
        cpu = conf.get("cpu")
        if not isinstance(cpu, dict):
            cpu = {}
            conf["cpu"] = cpu
        cpu["allowDecoding"] = bool(allow)
        tmp = MEDIASRV_CONF + ".fnnv.tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(conf, ensure_ascii=False, separators=(",", ":")))
        os.replace(tmp, MEDIASRV_CONF)
        return True
    except Exception:
        return False


def _ensure_cpu_decode(allow=True):
    """Enable/disable CPU fallback idempotently; returns (ok, message)."""
    state = _cpu_decode_state()
    if state["allow_decoding"] == bool(allow):
        return True, "已是%s状态（cpu.allowDecoding=%s）" % ("开启" if allow else "关闭", "true" if allow else "false")
    ok, msg = _mediasrv_cpu_setting(allow)
    if ok and _cpu_decode_state()["allow_decoding"] == bool(allow):
        return True, "已%s CPU 软解兜底（cpu.allowDecoding=%s）" % (
            "开启" if allow else "关闭", "true" if allow else "false")
    if ok:
        msg = "mediasrv 返回成功但配置未变化"
    if not _is_active("mediasrv") or not os.path.exists(MEDIASRV_SOCKET):
        if _write_cpu_allow_conf(allow):
            return True, "已直接写入 %s（mediasrv 启动后生效）" % MEDIASRV_CONF
    return False, msg or "mediasrv 未响应"


def _bundled_driver_info():
    """Driver installer (.run) shipped inside this package, if any."""
    paths = []
    envp = os.environ.get("FNV_DRIVER_RUN", "")
    if envp:
        paths.append(envp)
    bases = [
        os.path.join(TARGET_DIR, "driver"),
        os.path.join(_HERE, "..", "driver"),
        os.path.join(LIB_DIR, "driver"),
    ]
    for base in bases:
        try:
            for name in sorted(os.listdir(base)):
                if name.endswith(".run"):
                    paths.append(os.path.join(base, name))
        except Exception:
            pass
    for item in paths:
        if os.path.isfile(item):
            m = re.search(r"NVIDIA-Linux-x86_64-([0-9.]+)\.run$", os.path.basename(item))
            return {
                "available": True,
                "path": item,
                "version": m.group(1) if m else "",
                "size": os.path.getsize(item),
            }
    return {"available": False, "path": "", "version": "", "size": 0}


def detect():
    gpu = _gpu_info()
    hw = _hw_present() if not gpu["found"] else True

    switch = driver_switch_path()
    app_installed = os.path.isdir(P("var/apps", DRIVER_APP)) or os.path.isdir(
        P("vol1/@appcenter", DRIVER_APP))

    if gpu["found"]:
        if gpu["driver_major"] == DRIVER_MAJOR:
            d_status, d_msg, d_action = "ok", "驱动正常（%s）" % gpu["driver_version"], "none"
        else:
            d_status = "mismatch"
            d_msg = "显卡当前驱动版本 %s 不匹配，需切换到 %d.xx" % (
                gpu["driver_version"], DRIVER_MAJOR)
            d_action = "repair"
    elif app_installed:
        d_status, d_msg, d_action = "broken", "驱动应用已安装但未正常工作（nvidia-smi 不可用）", "repair"
    elif hw:
        d_status, d_msg, d_action = "missing", "检测到 NVIDIA 显卡，但驱动尚未安装", "install"
    else:
        d_status, d_msg, d_action = "no_gpu", "未检测到 NVIDIA 显卡", "none"

    if d_status in ("broken", "mismatch") and not switch:
        d_action = "install"

    bundled = _bundled_driver_info()
    driver = {
        "target_app": DRIVER_APP,
        "target_major": DRIVER_MAJOR,
        "app_installed": bool(app_installed),
        "switch_available": bool(switch),
        "status": d_status,
        "message": d_msg,
        "action": d_action,
        "bundled": bundled["available"],
        "bundled_version": bundled["version"],
        "bundled_path": bundled["path"],
    }

    mediasrv = {
        "exists": _unit_exists("mediasrv.service"),
        "active": _is_active("mediasrv"),
        "pid": _main_pid("mediasrv"),
        "version": _mediasrv_version(),
    }

    payload_exists = os.path.isfile(PAYLOAD)
    active_exists = os.path.isfile(ACTIVE_SO)
    payload_md5 = md5_file(PAYLOAD) if payload_exists else ""
    active_md5 = md5_file(ACTIVE_SO) if active_exists else ""
    stale = bool(payload_exists and active_exists and payload_md5 != active_md5)
    dropin_exists = os.path.isfile(DROPIN)
    dropin_text = read_text(DROPIN) if dropin_exists else ""
    dropin_fast = bool("HOME=/root" in dropin_text and "CUDA_CACHE_PATH=" in dropin_text)
    dropin_ok = bool(dropin_exists and "LD_PRELOAD" in dropin_text and "fnnv_shim.so" in dropin_text
                     and dropin_fast)
    loaded = _proc_loaded(mediasrv["pid"]) if mediasrv["active"] else False
    cache = _cuda_cache_state()

    shim = {
        "payload_exists": payload_exists,
        "payload_md5": payload_md5,
        "active_exists": active_exists,
        "active_md5": active_md5,
        "stale": stale,
        "dropin_exists": dropin_exists,
        "dropin_ok": dropin_ok,
        "dropin_fast_start": dropin_fast,
        "cuda_cache": cache,
        "process_loaded": loaded,
        "process_check_skipped": loaded is None,
        "active_path": ACTIVE_SO,
        "dropin_path": DROPIN,
        "payload_path": PAYLOAD,
    }

    logs = _session_errors()
    cpu = _cpu_decode_state()
    sel = _gpu_selection_state() if gpu["found"] else {
        "available": False, "error": "未检测到 NVIDIA 显卡", "devices": [],
        "expected_sequence": None, "configured_sequence": None,
        "configured_enable": False, "selected_list": [],
        "mediasrv_enable": None, "mediasrv_selected_sequence": None,
        "conf_path": MEDIASRV_CONF, "mismatch": False, "needed": False,
        "reason": "未检测到 NVIDIA 显卡",
    }

    # ---- verdict ------------------------------------------------------
    ver = {
        "code": "unknown", "title": "", "message": "",
        "repair_needed": False, "can_apply": False, "can_restore": False,
        "can_prewarm": False,
        "can_cpu_enable": False, "can_cpu_disable": False,
        "can_driver_install": False, "can_driver_repair": False,
        "can_fix_gpu": False,
    }
    if not mediasrv["exists"]:
        ver.update(code="unsupported", title="不适用",
                   message="未找到 mediasrv.service，本机不是受支持的飞牛影音环境。")
    elif not gpu["found"] and not hw:
        ver.update(code="no_gpu", title="无需修补",
                   message="未检测到 NVIDIA 显卡，飞牛影音硬件转码修复不适用。")
        if d_action == "install":
            ver["can_driver_install"] = True
    elif d_status != "ok":
        ver.update(code="driver_required", title="请先安装/修复显卡驱动",
                   message=d_msg + "。安装正确驱动（%s）后再启动修补。" % DRIVER_APP,
                   can_driver_install=(d_action == "install"),
                   can_driver_repair=(d_action == "repair"))
    else:
        # GPU + driver ready
        shim_ready = bool(shim["dropin_ok"] and shim["active_exists"]
                          and loaded is not False and not stale)
        if sel["needed"]:
            ver.update(code="gpu_sequence", title="GPU 选择序列不匹配，硬解不会生效",
                       message=sel["reason"] + "。飞牛影音启动时匹配不到该设备，会把 gpu.enable 强制改回 false，"
                               "驱动与 NVENC/NVDEC 都正常也照样不硬解。点击“修正 GPU 序列”自动改为实际 sequence 并重启影音服务。",
                       can_fix_gpu=True,
                       repair_needed=(not shim_ready), can_apply=(not shim_ready),
                       can_restore=bool(shim["dropin_ok"] or shim["active_exists"]),
                       can_prewarm=bool(shim_ready and not cache["warm"]))
        elif shim_ready:
            if cache["warm"]:
                fast_msg = "GPU 内核缓存已就绪，点击播放约 1 秒即可开始硬解/硬编。"
            else:
                fast_msg = "GPU 内核缓存尚未预热，首次播放仍会慢十几秒，建议点击“预热加速”（约 15 秒，仅一次）。"
            if cpu["allow_decoding"]:
                cpu_msg = "CPU 软解兜底已开启（NVDEC 不支持的片源自动软解）。"
            else:
                cpu_msg = "CPU 软解兜底未开启：H.264 10-bit 等 NVDEC 不支持的片源会播放失败，建议点击“允许 CPU 解码”。"
            ver.update(code="patched", title="修复层已生效，无需修补",
                       message="飞牛影音转码已走 GPU 硬解/硬编链路。" + fast_msg + cpu_msg
                               + "如要恢复系统默认行为可点击“停止修补并还原”。",
                       can_restore=True, can_prewarm=(not cache["warm"]))
        elif shim["dropin_exists"] or shim["active_exists"]:
            hint = ""
            if stale:
                hint = "检测到已部署的修复层不是最新版本（旧版 .so），"
            elif shim["dropin_exists"] and not shim["dropin_fast_start"] and "LD_PRELOAD" in dropin_text:
                hint = "检测到旧版启动配置（缺少快速启动环境变量），"
            ver.update(code="incomplete", title="检测到需要修补（修复层未生效）",
                       message=hint + "修复层文件或配置不完整，或 mediasrv 未加载修复层，请点击“启动修补”修复并重启服务。",
                       repair_needed=True, can_apply=True, can_restore=True)
        else:
            ver.update(code="needs_repair", title="检测完成：需要修补",
                       message="检测到 NVIDIA 显卡与正常驱动，但飞牛影音尚未启用硬解修复层。"
                               "点击“启动修补”手动应用（全程只改写转码滤镜链，不改动系统文件）。",
                       repair_needed=True, can_apply=True)

    if ver["code"] not in ("no_gpu", "unsupported"):
        if d_status == "missing":
            ver["can_driver_install"] = True
        elif d_status in ("broken", "mismatch"):
            ver["can_driver_repair"] = True
        ver["can_cpu_enable"] = not cpu["allow_decoding"]
        ver["can_cpu_disable"] = bool(cpu["allow_decoding"])

    return {
        "ok": True,
        "name": APP_NAME,
        "version": APP_VERSION,
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "gpu": gpu,
        "hw_present": bool(hw),
        "driver": driver,
        "bundled_driver": bundled,
        "mediasrv": mediasrv,
        "shim": shim,
        "cpu": cpu,
        "gpu_selection": sel,
        "logs": logs,
        "verdict": ver,
    }


# ---------------------------------------------------------------- tasks
TASKS = {}
TASKS_ORDER = []
TASKS_LOCK = threading.Lock()
CURRENT = {"id": None}


class Task(object):
    def __init__(self, kind):
        self.id = uuid.uuid4().hex[:10]
        self.kind = kind
        self.status = "running"
        self.log = []
        self.error = ""
        self.started_at = time.time()
        self.finished_at = None
        self.lock = threading.Lock()

    def add(self, line):
        stamp = datetime.now().strftime("%H:%M:%S")
        with self.lock:
            for part in str(line).splitlines() or [""]:
                self.log.append("[%s] %s" % (stamp, part))

    def snapshot(self):
        with self.lock:
            return {
                "id": self.id, "kind": self.kind, "status": self.status,
                "log": list(self.log), "error": self.error,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "running": self.status == "running",
            }


def start_task(kind, fn):
    with TASKS_LOCK:
        cur = CURRENT["id"]
        if cur and TASKS.get(cur) and TASKS[cur].status == "running":
            return None
        t = Task(kind)
        TASKS[t.id] = t
        TASKS_ORDER.append(t.id)
        if len(TASKS_ORDER) > 30:
            old = TASKS_ORDER.pop(0)
            TASKS.pop(old, None)
        CURRENT["id"] = t.id

    def runner():
        t.add("任务开始：%s" % kind)
        try:
            fn(t)
            if t.status == "running":
                t.status = "success"
                t.add("任务完成")
        except Exception as exc:
            t.status = "failed"
            t.error = str(exc)
            t.add("任务失败：%s" % exc)
        finally:
            t.finished_at = time.time()

    threading.Thread(target=runner, daemon=True).start()
    return t.id


def _wait_mediasrv(t, expect_loaded, timeout=15):
    t0 = time.time()
    last_report = 0.0
    state = {}
    while True:
        active = _is_active("mediasrv")
        pid = _main_pid("mediasrv")
        loaded = _proc_loaded(pid) if active else False
        state = {"active": active, "pid": pid, "loaded": loaded}
        if expect_loaded:
            ok_loaded = loaded is not False
        else:
            ok_loaded = loaded is not True
        elapsed = time.time() - t0
        if active and ok_loaded and elapsed >= 1.6:
            return True, state
        if elapsed >= timeout:
            return False, state
        if elapsed - last_report >= 3.0:
            last_report = elapsed
            t.add("等待 mediasrv %s ... active=%s pid=%s loaded=%s" % (
                "加载修复层" if expect_loaded else "卸载修复层",
                active, pid, {True: "是", False: "否", None: "未知"}[loaded]))
        time.sleep(0.6)


# ---------------------------------------------------------------- actions
def _prewarm_cuda_cache(t):
    """JIT-compile the CUDA filter kernels once into the on-disk cache.

    The CUDA driver compiles the PTX embedded in libavfilter (scale_cuda,
    tonemap_cuda) for this GPU.  Without a cache that takes ~15 s of CPU time
    on every playback (each playback is a fresh fork); with HOME /
    CUDA_CACHE_PATH exported the result is reused and startup is ~1 s.
    """
    ff = MEDIASRV_FFMPEG
    if not os.path.isfile(ff):
        t.add("未找到 %s，跳过 GPU 内核缓存预热" % ff)
        return False
    try:
        os.makedirs(CUDA_CACHE_DIR, exist_ok=True)
    except Exception:
        pass
    before = _cuda_cache_state()["entries"]
    t.add("预热 GPU 内核缓存（仅首次约需 15 秒，之后每次播放直接命中缓存）...")
    cmd = (
        'env HOME=/root CUDA_CACHE_PATH=%s CUDA_CACHE_MAXSIZE=%s LD_LIBRARY_PATH=%s "%s" '
        '-hide_banner -v error -init_hw_device cuda=cu -filter_complex "%s" '
        '-map "[o]" -frames:v 2 -f null -'
        % (CUDA_CACHE_ENV_PATH, CUDA_CACHE_MAXSIZE, MEDIASRV_LIB_PATH, ff, PREWARM_FILTER)
    )
    t0 = time.time()
    rc, out, err = sh(cmd, timeout=180)
    dt = time.time() - t0
    if rc != 0:
        msg = clean_output(out + "\n" + err, 500)
        t.add("预热命令返回 %s（%.1fs）%s" % (rc, dt, ("：" + msg) if msg else ""))
        return False
    after = _cuda_cache_state()
    t.add("GPU 内核缓存预热完成：%.1fs，缓存条目 %d -> %d（%s）" % (
        dt, before, after["entries"], after["dir"]))
    return True


def action_prewarm(t):
    if not _prewarm_cuda_cache(t):
        raise RuntimeError("GPU 内核缓存预热失败，请确认 NVIDIA 驱动正常（nvidia-smi 可用）")


def action_apply(t):
    if not os.path.isfile(PAYLOAD):
        raise RuntimeError("修复文件缺失：%s（请重新安装本应用）" % PAYLOAD)
    if not _unit_exists("mediasrv.service"):
        raise RuntimeError("未找到 mediasrv.service，无法修补")

    os.makedirs(LIB_DIR, exist_ok=True)
    shutil.copyfile(PAYLOAD, ACTIVE_SO)
    os.chmod(ACTIVE_SO, 0o755)
    t.add("已部署修复层：%s (md5=%s)" % (ACTIVE_SO, md5_file(ACTIVE_SO)))

    os.makedirs(DROPIN_DIR, exist_ok=True)
    with open(DROPIN, "w", encoding="utf-8") as f:
        f.write(DROPIN_BODY)
    t.add("已写入启动配置：%s" % DROPIN)

    sh("systemctl daemon-reload", timeout=30)
    t.add("正在重启 mediasrv.service ...")
    rc, out, err = sh("systemctl restart mediasrv.service", timeout=60)
    if rc != 0:
        t.add("重启命令返回 %s：%s" % (rc, clean_output(out + err, 400)))

    ok, state = _wait_mediasrv(t, expect_loaded=True, timeout=16)
    if ok:
        t.add("mediasrv 已加载修复层：active=%s pid=%s loaded=%s" % (
            state.get("active"), state.get("pid"), state.get("loaded")))
        # best-effort: fill the CUDA kernel cache so the first click is fast too
        try:
            if not _prewarm_cuda_cache(t):
                t.add("提示：内核缓存未预热成功，不影响硬解，仅首次播放会多等约 15 秒")
        except Exception as exc:
            t.add("提示：内核缓存预热异常（%s），不影响硬解" % exc)
        # best-effort: allow CPU decoding fallback (H.264 10-bit Hi10P etc.)
        try:
            okc, msgc = _ensure_cpu_decode(True)
            if okc:
                t.add("CPU 软解兜底：" + msgc)
            else:
                t.add("提示：自动开启 CPU 软解兜底失败（%s），可在面板点“允许 CPU 解码”" % msgc)
        except Exception as exc:
            t.add("提示：自动开启 CPU 软解兜底异常（%s）" % exc)
        return
    # rollback
    t.add("修补未生效，开始回滚：active=%s pid=%s loaded=%s" % (
        state.get("active"), state.get("pid"), state.get("loaded")))
    try:
        if os.path.exists(DROPIN):
            os.remove(DROPIN)
        if os.path.exists(ACTIVE_SO):
            os.remove(ACTIVE_SO)
        sh("systemctl daemon-reload", timeout=30)
        sh("systemctl restart mediasrv.service", timeout=60)
        time.sleep(2)
    except Exception:
        pass
    raise RuntimeError("修复层未能生效（mediasrv 未加载 fnnv_shim.so），已自动回滚")


def action_restore(t):
    removed = []
    if os.path.exists(DROPIN):
        os.remove(DROPIN)
        removed.append(DROPIN)
    if os.path.exists(ACTIVE_SO):
        os.remove(ACTIVE_SO)
        removed.append(ACTIVE_SO)
    if not removed:
        t.add("未发现已部署的修复层，无需还原")
    else:
        t.add("已移除：" + "，".join(removed))
    sh("systemctl daemon-reload", timeout=30)
    t.add("正在重启 mediasrv.service ...")
    sh("systemctl restart mediasrv.service", timeout=60)
    ok, state = _wait_mediasrv(t, expect_loaded=False, timeout=16)
    if not ok:
        raise RuntimeError("还原后 mediasrv 状态异常：active=%s pid=%s loaded=%s" % (
            state.get("active"), state.get("pid"), state.get("loaded")))
    t.add("已还原系统默认转码链路：active=%s pid=%s loaded=%s" % (
        state.get("active"), state.get("pid"), state.get("loaded")))


def action_cpu_enable(t):
    ok, msg = _ensure_cpu_decode(True)
    t.add(msg)
    if not ok:
        raise RuntimeError("开启 CPU 软解兜底失败：%s" % msg)
    t.add("NVDEC 不支持的片源（如 H.264 10-bit）将自动使用 CPU 软解 + GPU 编码")


def action_cpu_disable(t):
    ok, msg = _ensure_cpu_decode(False)
    t.add(msg)
    if not ok:
        raise RuntimeError("关闭 CPU 软解兜底失败：%s" % msg)


def action_gpu_fix(t):
    """Rewrite gpu.selectedGpuSequence / gpu.enable, then restart mediasrv."""
    before = _gpu_selection_state()
    t.add("读取 mediasrv GPU 信息（media.gpuInfo）：%s" % (
        "成功" if before["available"] else (before["error"] or "失败")))
    for dev in before["devices"]:
        t.add("  设备 sequence=%s %s working=%s state=%s reason=%s" % (
            dev["sequence"], dev["model"], "是" if dev["working"] else "否",
            dev["state"], dev["reason"]))
    if not before["available"]:
        raise RuntimeError("无法从 mediasrv 获取 GPU 信息：%s（请确认飞牛影音服务正在运行）"
                           % (before["error"] or "服务未响应"))
    target = before["expected_sequence"]
    if target is None:
        raise RuntimeError("mediasrv 未上报可用的 NVIDIA GPU，请先确认驱动正常（nvidia-smi 可用）")
    if not before["needed"]:
        t.add("GPU 选择序列已正确（sequence=%s，gpu.enable 已开启），无需修正" % target)
        return
    t.add("修正 GPU 选择：gpu.enable=true，gpu.selectedGpuSequence=%s（原配置 sequence=%s，enable=%s）" % (
        target, before["configured_sequence"], "true" if before["configured_enable"] else "false"))
    rc, out, err = sh("systemctl stop mediasrv", timeout=90)
    t.add("systemctl stop mediasrv -> rc=%s" % rc)
    backup = _write_gpu_selection_conf(target)
    t.add("已备份原配置：%s" % backup if backup else "原配置未能备份（文件不存在或不可读）")
    t.add("已写入配置：%s（服务启动后自动补全 selectedGpuList）" % MEDIASRV_CONF)
    rc, out, err = sh("systemctl start mediasrv", timeout=90)
    t.add("systemctl start mediasrv -> rc=%s" % rc)
    _wait_mediasrv(t, expect_loaded=bool(os.path.isfile(DROPIN)), timeout=16)
    hit = False
    for _ in range(40):
        tail = read_text(MEDIASRV_LOG, limit=40000)
        if re.search(r"gpu enable: true, selected sequence list: \[[^\]]*%d" % target, tail):
            hit = True
            break
        if re.search(r"gpu enable: false", tail):
            break
        time.sleep(0.5)
    if hit:
        t.add("mediasrv 日志确认：gpu enable: true, selected sequence list 含 %s" % target)
    after = _gpu_selection_state()
    if after["available"]:
        t.add("复查 media.gpuInfo：enable=%s，selectedSequence=%s" % (
            after["mediasrv_enable"], after["mediasrv_selected_sequence"]))
    if after["needed"]:
        raise RuntimeError("GPU 序列修正后仍未生效：%s" % (after["reason"] or "配置未生效"))
    t.add("GPU 已启用：飞牛影音将使用 NVIDIA 硬件解码/编码（播放时 nvidia-smi 可见 mediasrv 占用）")


def _start_core_services(t):
    for svc in ("resmon_service", "mediasrv"):
        rc, out, err = sh("systemctl start %s" % svc, timeout=30)
        t.add("systemctl start %s -> rc=%s" % (svc, rc))


def _verify_driver(t):
    gpu = _gpu_info()
    if gpu["found"] and gpu["driver_major"] == DRIVER_MAJOR:
        t.add("驱动验证通过：%s / %s" % (gpu["name"], gpu["driver_version"]))
        return True
    t.add("驱动验证未通过：%s" % (gpu["error"] or gpu["driver_version"] or "未知"))
    return False


def _install_bundled_driver(t, info):
    """Install the NVIDIA userspace driver from the bundled .run (offline)."""
    path = info.get("path", "")
    ver = info.get("version", "")
    if not path or not os.path.isfile(path):
        raise RuntimeError("内置驱动安装文件不存在：%s" % path)
    t.add("使用安装包内置驱动：NVIDIA %s（%s，%.1f MB，离线安装）" % (
        ver or "580", path, info.get("size", 0) / 1048576.0))
    t.add("停止 mediasrv / resmon_service ...")
    sh("systemctl stop mediasrv.service", timeout=30)
    sh("systemctl stop resmon_service.service", timeout=30)
    t.add("清理旧用户态驱动包（忽略失败）...")
    sh("dpkg -r nvidia-driver-lib-trim", timeout=120)
    t.add("执行静默安装（--no-kernel-modules -s），可能需要 1-3 分钟 ...")
    rc, out, err = sh('sh "%s" --no-kernel-modules -s' % path, timeout=1200)
    tail = clean_output(out + "\n" + err, 1400)
    if tail:
        t.add(tail)
    t.add("安装命令返回码：%s" % rc)

    kernel = sh("uname -r", timeout=15)[1].strip().splitlines()
    if kernel:
        alt_dir = P("usr/lib/modules_trim", kernel[0], "alternatives")
        try:
            os.makedirs(alt_dir, exist_ok=True)
            link = os.path.join(alt_dir, "nvidia-gpu")
            if os.path.lexists(link):
                os.unlink(link)
            os.symlink("../nvidia-gpu-proprietary", link)
            t.add("模块运行时链接已设置为 580：%s -> ../nvidia-gpu-proprietary" % link)
        except Exception as exc:
            t.add("设置模块运行时链接失败（可忽略）：%s" % exc)
    for cmd in ("depmod -a", "modprobe nvidia", "modprobe nvidia_modeset",
                "modprobe nvidia_uvm", "modprobe nvidia_drm"):
        sh(cmd, timeout=90)
    t.add("启动 mediasrv / resmon_service ...")
    sh("systemctl start resmon_service.service", timeout=30)
    sh("systemctl start mediasrv.service", timeout=30)
    time.sleep(1.0)
    if _verify_driver(t):
        return
    raise RuntimeError("内置驱动安装后 nvidia-smi 校验未通过（安装返回码 %s）" % rc)


def action_driver_install(t):
    bundle = _bundled_driver_info()
    if bundle["available"]:
        t.add("检测到安装包内置驱动，优先离线安装")
        _install_bundled_driver(t, bundle)
        return
    t.add("开始安装显卡驱动应用：%s" % DRIVER_APP)
    rc, out, err = sh("%s install %s" % (APPCENTER_CLI, DRIVER_APP), timeout=600)
    msg = clean_output(out + "\n" + err, 1200)
    if msg:
        t.add(msg)
    t.add("安装命令返回码：%s" % rc)
    switch = driver_switch_path()
    if switch:
        t.add("确保运行时切换为 %d.xx ..." % DRIVER_MAJOR)
        rc2, out2, err2 = sh('%s %d' % (switch, DRIVER_MAJOR), timeout=300)
        msg2 = clean_output(out2 + "\n" + err2, 800)
        if msg2:
            t.add(msg2)
        _start_core_services(t)
    if _verify_driver(t):
        return
    if rc != 0:
        raise RuntimeError("显卡驱动安装失败（返回码 %s），请检查应用中心或网络" % rc)
    raise RuntimeError("驱动命令已执行，但 nvidia-smi 仍不可用，请稍后重新检测")


def action_driver_repair(t):
    switch = driver_switch_path()
    if not switch:
        bundle = _bundled_driver_info()
        if bundle["available"]:
            t.add("未找到官方切换脚本，改用安装包内置驱动重装")
            _install_bundled_driver(t, bundle)
            return
        raise RuntimeError("未找到驱动切换脚本（%s 未安装）且无内置驱动，请先安装驱动应用" % DRIVER_APP)
    t.add("切换/修复驱动运行时：%d.xx（%s）" % (DRIVER_MAJOR, switch))
    rc, out, err = sh("%s %d" % (switch, DRIVER_MAJOR), timeout=300)
    msg = clean_output(out + "\n" + err, 1200)
    if msg:
        t.add(msg)
    t.add("切换命令返回码：%s" % rc)
    _start_core_services(t)
    if _verify_driver(t):
        return
    raise RuntimeError("驱动修复未通过验证（nvidia-smi 仍不可用），请查看任务日志")


# ---------------------------------------------------------------- http
PREFIX = "/app/fn-nvidia-shim"


def _strip_prefix(path):
    if path == PREFIX:
        return "/"
    if path.startswith(PREFIX + "/"):
        return path[len(PREFIX):]
    return path


INDEX_HTML = _first_file([
    os.environ.get("FNV_WWW", ""),
    os.path.join(TARGET_DIR, "www", "index.html"),
    os.path.join(_HERE, "..", "www", "index.html"),
    os.path.join(UI_DIR, "index.html"),
])


class Handler(BaseHTTPRequestHandler):
    server_version = "fnnv-shim-ui/" + APP_VERSION

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def address_string(self):
        try:
            host = self.client_address[0]
            if host:
                return host
        except Exception:
            pass
        return "local"

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        parsed = urlparse(self.path)
        path = _strip_prefix(parsed.path)
        try:
            if path in ("/", "/index.html"):
                html = read_text(INDEX_HTML)
                if not html:
                    self._send(500, "UI file missing", "text/plain; charset=utf-8")
                else:
                    self._send(200, html, "text/html; charset=utf-8")
                return
            if path == "/api/health":
                self._json({"ok": True, "name": APP_NAME, "version": APP_VERSION})
                return
            if path == "/api/status":
                self._json(detect())
                return
            if path == "/api/task":
                qs = parse_qs(parsed.query)
                tid = (qs.get("id") or [""])[0]
                with TASKS_LOCK:
                    t = TASKS.get(tid)
                if not t:
                    self._json({"ok": False, "error": "task not found"}, 404)
                else:
                    snap = t.snapshot()
                    snap["ok"] = True
                    self._json(snap)
                return
            self._json({"ok": False, "error": "not found"}, 404)
        except Exception as exc:
            self._json({"ok": False, "error": str(exc)}, 500)

    def do_POST(self):
        parsed = urlparse(self.path)
        if self.headers.get("X-FNNV", "") != "1":
            self._json({"ok": False, "error": "missing X-FNNV header"}, 403)
            return
        # drain body (optional json)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                self.rfile.read(min(length, 65536))
        except Exception:
            pass
        routes = {
            "/api/repair/apply": ("repair_apply", action_apply),
            "/api/repair/restore": ("repair_restore", action_restore),
            "/api/prewarm": ("prewarm", action_prewarm),
            "/api/cpu/enable": ("cpu_enable", action_cpu_enable),
            "/api/cpu/disable": ("cpu_disable", action_cpu_disable),
            "/api/driver/install": ("driver_install", action_driver_install),
            "/api/driver/repair": ("driver_repair", action_driver_repair),
            "/api/gpu/sequence/fix": ("gpu_seq_fix", action_gpu_fix),
        }
        item = routes.get(_strip_prefix(parsed.path))
        if not item:
            self._json({"ok": False, "error": "not found"}, 404)
            return
        kind, fn = item
        tid = start_task(kind, fn)
        if not tid:
            self._json({"ok": False, "error": "已有任务正在运行，请等待完成"}, 409)
            return
        self._json({"ok": True, "task_id": tid})


def main():
    host = os.environ.get("FNV_UI_HOST", "0.0.0.0")
    port = int(os.environ.get("FNV_UI_PORT", "18080"))
    for i, a in enumerate(sys.argv):
        if a == "--port" and i + 1 < len(sys.argv):
            port = int(sys.argv[i + 1])
        if a == "--host" and i + 1 < len(sys.argv):
            host = sys.argv[i + 1]

    sock_path = os.environ.get("FNV_SOCKET")
    if sock_path is None:
        sock_path = "" if ROOT else os.path.join(TARGET_DIR, "app.sock")

    def _cleanup():
        if sock_path:
            try:
                if os.path.exists(sock_path):
                    os.unlink(sock_path)
            except Exception:
                pass

    def _on_term(signum, frame):
        raise SystemExit(0)

    atexit.register(_cleanup)
    try:
        signal.signal(signal.SIGTERM, _on_term)
        signal.signal(signal.SIGINT, _on_term)
    except Exception:
        pass

    ThreadingHTTPServer.allow_reuse_address = True
    httpd = ThreadingHTTPServer((host, port), Handler)
    sys.stderr.write("%s %s listening on %s:%s, prefix=%s (root=%s)\n" % (
        APP_NAME, APP_VERSION, host, port, PREFIX, ROOT or "/"))

    if sock_path and hasattr(socket, "AF_UNIX"):
        try:
            os.makedirs(os.path.dirname(sock_path), exist_ok=True)
            if os.path.exists(sock_path):
                os.unlink(sock_path)

            class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
                daemon_threads = True
                allow_reuse_address = True

            unix_srv = UnixHTTPServer(sock_path, Handler)
            unix_srv.server_name = "localhost"
            unix_srv.server_port = port
            os.chmod(sock_path, 0o666)
            threading.Thread(target=unix_srv.serve_forever, daemon=True).start()
            sys.stderr.write("also listening on unix:%s\n" % sock_path)
        except Exception as exc:
            sys.stderr.write("unix socket failed: %s\n" % exc)

    sys.stderr.flush()
    try:
        httpd.serve_forever()
    except (KeyboardInterrupt, SystemExit):
        pass


def cli_ensure_gpu_sequence():
    """Called by install/upgrade hooks: align gpu.selectedGpuSequence."""
    state = _gpu_selection_state()
    if not state["available"] and not os.environ.get("FNV_MOCK_FILE"):
        # mediasrv may still be starting: start it and retry for a few seconds
        try:
            sh("systemctl start mediasrv.service", timeout=30)
        except Exception:
            pass
        for _ in range(12):
            if os.path.exists(MEDIASRV_SOCKET):
                state = _gpu_selection_state()
                if state["available"]:
                    break
            time.sleep(0.5)
    if not state["available"]:
        print("[fn-nvidia-shim] WARN: 读取 mediasrv GPU 信息失败（%s），可稍后在面板点“修正 GPU 序列”"
              % (state["error"] or "服务未响应"))
        return 1
    target = state["expected_sequence"]
    if target is None:
        print("[fn-nvidia-shim] WARN: mediasrv 未上报可用 GPU，跳过 GPU 选择序列检查")
        return 1
    if not state["needed"]:
        print("[fn-nvidia-shim] GPU 选择序列已正确（sequence=%s，gpu.enable=true）" % target)
        return 0
    backup = _write_gpu_selection_conf(target)
    print("[fn-nvidia-shim] 已修正 GPU 选择序列 -> %s（原 sequence=%s；备份：%s）" % (
        target, state["configured_sequence"], backup or "无"))
    try:
        sh("systemctl restart mediasrv.service", timeout=90)
    except Exception:
        pass
    for _ in range(24):
        time.sleep(0.5)
        now = _gpu_selection_state()
        if now["available"] and not now["needed"]:
            print("[fn-nvidia-shim] GPU 选择序列修正已生效（sequence=%s）" % target)
            return 0
    print("[fn-nvidia-shim] WARN: GPU 选择序列修正尚未确认生效，请在面板中重新检测/修正")
    return 1


def cli_ensure_cpu_decode():
    """Called by install/upgrade hooks: auto-enable CPU fallback on install."""
    state = _cpu_decode_state()
    if state["allow_decoding"]:
        print("[fn-nvidia-shim] CPU 软解兜底已开启（cpu.allowDecoding=true）")
        return 0
    ok, msg = _mediasrv_cpu_setting(True)
    if ok and _cpu_decode_state()["allow_decoding"]:
        print("[fn-nvidia-shim] 已自动开启 CPU 软解兜底（cpu.allowDecoding=true）")
        return 0
    # mediasrv may still be starting: start it and retry for a few seconds
    if not os.environ.get("FNV_MOCK_FILE"):
        try:
            sh("systemctl start mediasrv.service", timeout=30)
        except Exception:
            pass
        for _ in range(12):
            if os.path.exists(MEDIASRV_SOCKET):
                ok, msg = _mediasrv_cpu_setting(True)
                if ok and _cpu_decode_state()["allow_decoding"]:
                    print("[fn-nvidia-shim] 已自动开启 CPU 软解兜底（cpu.allowDecoding=true）")
                    return 0
            time.sleep(0.5)
    if _write_cpu_allow_conf(True):
        print("[fn-nvidia-shim] 已写入配置 cpu.allowDecoding=true（%s）" % MEDIASRV_CONF)
        return 0
    print("[fn-nvidia-shim] WARN: 开启 CPU 软解兜底失败：%s" % (msg or "mediasrv 未响应"))
    return 1


if __name__ == "__main__":
    if "--ensure-cpu-decode" in sys.argv[1:]:
        sys.exit(cli_ensure_cpu_decode())
    if "--ensure-gpu-sequence" in sys.argv[1:]:
        sys.exit(cli_ensure_gpu_sequence())
    main()
