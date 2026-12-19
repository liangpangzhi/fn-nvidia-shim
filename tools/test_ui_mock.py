#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local mock tests for the fn-nvidia-shim Web UI backend (no root, no NAS)."""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(HERE)
APP = os.path.join(ROOT_DIR, "fpk", "app", "server", "app.py")
PORT = 18099
BASE = "http://127.0.0.1:%d" % PORT


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def http(path, method="GET", headers=None):
    req = urllib.request.Request(BASE + path, method=method, data=(b"{}" if method == "POST" else None))
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")


def status():
    code, body = http("/api/status")
    assert code == 200, body
    return json.loads(body)


def wait_task(tid):
    for _ in range(200):
        code, body = http("/api/task?id=" + tid)
        assert code == 200, body
        t = json.loads(body)
        if t["status"] != "running":
            return t
        time.sleep(0.1)
    raise AssertionError("task timeout")


def start_server(root, mock, log):
    env = dict(os.environ)
    env.update({
        "FNV_ROOT": root, "FNV_MOCK_FILE": mock, "FNV_MOCK_LOG": log,
        "FNV_UI_PORT": str(PORT), "PYTHONIOENCODING": "utf-8",
        "FNV_SOCKET": "", "FNV_APPDIR": os.path.join(root, "vol1", "@appcenter", "fn-nvidia-shim"),
        "FNV_PAYLOAD": os.path.join(root, "usr", "local", "lib", "fnnv", "payload", "fnnv_shim.so"),
        "FNV_WWW": os.path.join(ROOT_DIR, "fpk", "app", "www", "index.html"),
    })
    p = subprocess.Popen([sys.executable, APP], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        try:
            with urllib.request.urlopen(BASE + "/api/health", timeout=1) as r:
                if r.status == 200:
                    return p
        except Exception:
            time.sleep(0.15)
    p.kill()
    raise AssertionError("server did not start")


def stop_server(p):
    p.terminate()
    try:
        p.wait(timeout=5)
    except Exception:
        p.kill()


SYS_SYSTEMCTL = [
    {"match": "systemctl is-active mediasrv", "rc": 0, "out": "active\n"},
    {"match": "systemctl is-active fnnv-shim-ui", "rc": 0, "out": "active\n"},
    {"match": "systemctl cat mediasrv.service", "rc": 0, "out": "[Unit]\nDescription=mediasrv\n"},
    {"match": "systemctl show -p MainPID --value mediasrv", "rc": 0, "out": "4242\n"},
    {"match": "systemctl", "rc": 0, "out": ""},
]


def make_root(base, with_payload=True, driver_installed=True, driver_ok=True):
    if os.path.exists(base):
        shutil.rmtree(base)
    write(os.path.join(base, "sys", "bus", "pci", "devices", "000001000", "vendor"), "0x10de\n")
    write(os.path.join(base, "usr", "trim", "logs", "mediasrv.log"),
          "[12-18 08:00:00.000] [info] version 0.8.46\n"
          "[12-18 08:00:01.000] [info] gpu enable: true\n")
    write(os.path.join(base, "usr", "trim", "lib", "mediasrv", "ffmpeg"), "#!/bin/sh\n")
    write(os.path.join(base, "usr", "trim", "etc", "mediasrv.conf"),
          '{"cpu":{"allowDecoding":false},"cache":"/vol1/mediasrv.transcode"}\n')
    if with_payload:
        write(os.path.join(base, "usr", "local", "lib", "fnnv", "payload", "fnnv_shim.so"), "ELF-FAKE-PAYLOAD")
    if driver_installed:
        write(os.path.join(base, "var", "apps", "Nvidia-Driver-580", "manifest"), "appname = Nvidia-Driver-580\n")
        write(os.path.join(base, "vol1", "@appcenter", "Nvidia-Driver-580", "nvidia-runtime-switch"), "#!/bin/sh\n")
    return base


def mock_file(base, rules):
    p = os.path.join(base, "mock.json")
    write(p, json.dumps({"rules": rules}, ensure_ascii=False))
    return p


def test_normal_flow(root):
    # --- initial: gpu ok, driver installed, shim not applied -> needs_repair
    root = make_root(root)
    cpu_conf_true = '{"cpu":{"allowDecoding":true},"cache":"/vol1/mediasrv.transcode"}\n'
    mock = mock_file(root, [
        {"match": "nvidia-smi --query-gpu", "out": "Quadro P620, 580.142, 2048 MiB, 0 MiB, 0 %\n"},
        {"match": "CUDA_CACHE_MAXSIZE", "rc": 0, "out": "prewarm ok\n",
         "touch": ["root/.nv/ComputeCache/8/a/k1", "root/.nv/ComputeCache/8/b/k2"]},
        {"match": "mediasrv cpuSetting allowDecoding=true", "rc": 0, "out": '{"result":"succ","reqid":"N/A"}',
         "write": {"usr/trim/etc/mediasrv.conf": cpu_conf_true}},
    ] + SYS_SYSTEMCTL)
    log = os.path.join(root, "cmds.log")
    srv = start_server(root, mock, log)
    try:
        code, html = http("/")
        assert code == 200 and "启动修补" in html and "/api/status" in html
        code, html2 = http("/app/fn-nvidia-shim")
        assert code == 200 and "启动修补" in html2
        code, body2 = http("/app/fn-nvidia-shim/api/health")
        assert code == 200 and '"ok": true' in body2, body2
        s = status()
        assert s["verdict"]["code"] == "needs_repair", s["verdict"]
        assert s["verdict"]["can_apply"] is True and s["verdict"]["can_restore"] is False
        assert s["driver"]["status"] == "ok" and s["gpu"]["driver_version"] == "580.142"
        assert s["shim"]["payload_exists"] and not s["shim"]["active_exists"]

        # POST without header must be rejected
        code, _ = http("/api/repair/apply", "POST")
        assert code == 403, code

        code, body = http("/api/repair/apply", "POST", {"X-FNNV": "1"})
        assert code == 200, body
        tid = json.loads(body)["task_id"]
        t = wait_task(tid)
        assert t["status"] == "success", t
        dropin = os.path.join(root, "etc", "systemd", "system", "mediasrv.service.d", "10-fnnv-shim.conf")
        active = os.path.join(root, "usr", "local", "lib", "fnnv", "fnnv_shim.so")
        dtext = open(dropin, encoding="utf-8").read()
        assert os.path.isfile(dropin) and "LD_PRELOAD" in dtext
        # fast-start env must be written so the CUDA JIT cache is used
        assert "HOME=/root" in dtext and "CUDA_CACHE_PATH=/root/.nv/ComputeCache" in dtext, dtext
        assert "CUDA_CACHE_MAXSIZE=" in dtext, dtext
        assert os.path.isfile(active) and open(active).read() == "ELF-FAKE-PAYLOAD"
        assert "CUDA_CACHE_MAXSIZE" in open(log, encoding="utf-8").read()

        s = status()
        assert s["verdict"]["code"] == "patched", s["verdict"]
        assert s["shim"]["dropin_ok"] and s["shim"]["active_exists"]
        assert s["shim"]["dropin_fast_start"] is True
        assert s["shim"]["cuda_cache"]["warm"] is True, s["shim"]["cuda_cache"]
        assert s["verdict"]["can_apply"] is False and s["verdict"]["can_restore"] is True
        assert s["verdict"]["can_prewarm"] is False
        # apply must auto-enable the CPU software-decode fallback
        assert s["cpu"]["allow_decoding"] is True, s["cpu"]
        assert s["verdict"]["can_cpu_disable"] is True and s["verdict"]["can_cpu_enable"] is False

        # restore
        code, body = http("/api/repair/restore", "POST", {"X-FNNV": "1"})
        t = wait_task(json.loads(body)["task_id"])
        assert t["status"] == "success", t
        assert not os.path.exists(dropin) and not os.path.exists(active)
        s = status()
        assert s["verdict"]["code"] == "needs_repair", s["verdict"]
        cmds = open(log, encoding="utf-8").read()
        assert "systemctl restart mediasrv.service" in cmds
        print("PASS normal flow: detect -> apply -> patched -> restore")
    finally:
        stop_server(srv)


def test_incomplete_flow(root):
    root = make_root(root)
    # partial state: drop-in present but .so missing
    write(os.path.join(root, "etc", "systemd", "system", "mediasrv.service.d", "10-fnnv-shim.conf"),
          '[Service]\nEnvironment="LD_PRELOAD=/usr/local/lib/fnnv/fnnv_shim.so"\n')
    mock = mock_file(root, [
        {"match": "nvidia-smi --query-gpu", "out": "Quadro P620, 580.142, 2048 MiB, 0 MiB, 0 %\n"},
    ] + SYS_SYSTEMCTL)
    srv = start_server(root, mock, os.path.join(root, "cmds.log"))
    try:
        s = status()
        assert s["verdict"]["code"] == "incomplete", s["verdict"]
        assert s["verdict"]["can_apply"] and s["verdict"]["can_restore"]
        print("PASS incomplete state detected")
    finally:
        stop_server(srv)


def test_driver_missing_install(root):
    root = make_root(root, driver_installed=False, driver_ok=False)
    # hw exists, no driver app, nvidia-smi fails until install+switch marker appears
    mock = mock_file(root, [
        {"match": "nvidia-smi --query-gpu", "when_file_exists": "tmp/driver_ok.marker",
         "out": "Quadro P620, 580.142, 2048 MiB, 0 MiB, 0 %\n"},
        {"match": "nvidia-smi --query-gpu", "rc": 1, "err": "NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver\n"},
        {"match": "appcenter-cli install Nvidia-Driver-580", "rc": 0, "out": "Application [Nvidia-Driver-580] installed\n",
         "touch": ["vol1/@appcenter/Nvidia-Driver-580/nvidia-runtime-switch"]},
        {"match": "nvidia-runtime-switch 580", "rc": 0, "out": "runtime switched to 580\n",
         "touch": ["tmp/driver_ok.marker"]},
    ] + SYS_SYSTEMCTL)
    srv = start_server(root, mock, os.path.join(root, "cmds.log"))
    try:
        s = status()
        assert s["driver"]["status"] == "missing", s["driver"]
        assert s["verdict"]["code"] == "driver_required", s["verdict"]
        assert s["verdict"]["can_driver_install"] and not s["verdict"]["can_apply"]
        code, body = http("/api/driver/install", "POST", {"X-FNNV": "1"})
        t = wait_task(json.loads(body)["task_id"])
        assert t["status"] == "success", t
        s = status()
        assert s["driver"]["status"] == "ok" and s["gpu"]["driver_version"] == "580.142"
        assert s["verdict"]["code"] == "needs_repair", s["verdict"]
        print("PASS driver missing -> install -> detect needs_repair")
    finally:
        stop_server(srv)


def test_driver_broken_repair(root):
    root = make_root(root, driver_installed=True, driver_ok=False)
    mock = mock_file(root, [
        {"match": "nvidia-smi --query-gpu", "when_file_exists": "tmp/driver_ok.marker",
         "out": "Quadro P620, 580.142, 2048 MiB, 0 MiB, 0 %\n"},
        {"match": "nvidia-smi --query-gpu", "rc": 1, "err": "Driver/library version mismatch\n"},
        {"match": "nvidia-runtime-switch 580", "rc": 0, "out": "sanity check passed\n",
         "touch": ["tmp/driver_ok.marker"]},
    ] + SYS_SYSTEMCTL)
    srv = start_server(root, mock, os.path.join(root, "cmds.log"))
    try:
        s = status()
        assert s["driver"]["status"] == "broken", s["driver"]
        assert s["verdict"]["code"] == "driver_required" and s["verdict"]["can_driver_repair"]
        code, body = http("/api/driver/repair", "POST", {"X-FNNV": "1"})
        t = wait_task(json.loads(body)["task_id"])
        assert t["status"] == "success", t
        assert status()["driver"]["status"] == "ok"
        print("PASS driver broken -> repair -> ok")
    finally:
        stop_server(srv)




def test_bundled_driver_offline(root):
    root = make_root(root, driver_installed=False)
    write(os.path.join(root, "vol1", "@appcenter", "fn-nvidia-shim", "driver",
                       "NVIDIA-Linux-x86_64-580.142.run"), "#!/bin/sh\necho fake\n")
    mock = mock_file(root, [
        {"match": "nvidia-smi --query-gpu", "when_file_exists": "tmp/driver_ok.marker",
         "out": "Quadro P620, 580.142, 2048 MiB, 0 MiB, 0 %\n"},
        {"match": "nvidia-smi --query-gpu", "rc": 1, "err": "NVIDIA-SMI has failed\n"},
        {"match": "--no-kernel-modules -s", "rc": 0, "out": "Installing NVIDIA driver...\nDone\n",
         "touch": ["tmp/driver_ok.marker"]},
        {"match": "uname -r", "rc": 0, "out": "6.12.0-test\n"},
        {"match": "dpkg -r", "rc": 0, "out": ""},
        {"match": "depmod", "rc": 0, "out": ""},
        {"match": "modprobe", "rc": 0, "out": ""},
    ] + SYS_SYSTEMCTL)
    log = os.path.join(root, "cmds.log")
    srv = start_server(root, mock, log)
    try:
        s = status()
        assert s["driver"]["status"] == "missing", s["driver"]
        assert s["driver"]["bundled"] is True and s["driver"]["bundled_version"] == "580.142", s["driver"]
        assert s["verdict"]["code"] == "driver_required" and s["verdict"]["can_driver_install"]
        code, body = http("/api/driver/install", "POST", {"X-FNNV": "1"})
        t = wait_task(json.loads(body)["task_id"])
        assert t["status"] == "success", t
        cmds = open(log, encoding="utf-8").read()
        assert "--no-kernel-modules -s" in cmds, cmds
        assert "nvidia-driver-lib-trim" in cmds
        s = status()
        assert s["driver"]["status"] == "ok", s["driver"]
        assert s["verdict"]["code"] == "needs_repair", s["verdict"]
        print("PASS bundled driver offline install -> ok")
    finally:
        stop_server(srv)


def test_prewarm_action_and_legacy_dropin(root):
    # legacy (2.2.1) drop-in: has LD_PRELOAD but no fast-start env -> incomplete
    root = make_root(root)
    dropin = os.path.join(root, "etc", "systemd", "system", "mediasrv.service.d", "10-fnnv-shim.conf")
    active = os.path.join(root, "usr", "local", "lib", "fnnv", "fnnv_shim.so")
    legacy = ('[Service]\nEnvironment="LD_PRELOAD=/usr/local/lib/fnnv/fnnv_shim.so"\n'
              'Environment="FN_SHIM_MODE=rewrite"\nEnvironment="FN_SHIM_SWO=1"\n')
    write(dropin, legacy)
    write(active, "ELF-FAKE-PAYLOAD")
    mock = mock_file(root, [
        {"match": "nvidia-smi --query-gpu", "out": "Quadro P620, 580.142, 2048 MiB, 0 MiB, 0 %\n"},
        {"match": "CUDA_CACHE_MAXSIZE", "rc": 0, "out": "prewarm ok\n",
         "touch": ["root/.nv/ComputeCache/0/a/k1", "root/.nv/ComputeCache/0/b/k2"]},
    ] + SYS_SYSTEMCTL)
    log = os.path.join(root, "cmds.log")
    srv = start_server(root, mock, log)
    try:
        s = status()
        assert s["verdict"]["code"] == "incomplete", s["verdict"]
        assert s["shim"]["dropin_fast_start"] is False
        assert s["verdict"]["can_apply"] is True
        print("PASS legacy drop-in flagged as incomplete (offers re-apply)")
    finally:
        stop_server(srv)

    # new drop-in applied, but kernel cache empty -> patched + can_prewarm
    write(dropin, legacy + 'Environment="HOME=/root"\n'
          'Environment="CUDA_CACHE_PATH=/root/.nv/ComputeCache"\n'
          'Environment="CUDA_CACHE_MAXSIZE=1073741824"\n')
    srv = start_server(root, mock, log)
    try:
        s = status()
        assert s["verdict"]["code"] == "patched", s["verdict"]
        assert s["verdict"]["can_prewarm"] is True, s["verdict"]
        assert s["shim"]["cuda_cache"]["warm"] is False
        code, body = http("/api/prewarm", "POST", {"X-FNNV": "1"})
        assert code == 200, body
        t = wait_task(json.loads(body)["task_id"])
        assert t["status"] == "success", t
        s = status()
        assert s["shim"]["cuda_cache"]["warm"] is True, s["shim"]["cuda_cache"]
        assert s["verdict"]["can_prewarm"] is False, s["verdict"]
        print("PASS prewarm action fills CUDA cache -> can_prewarm clears")
    finally:
        stop_server(srv)


def test_cpu_toggle_and_cli(root):
    root = make_root(root)
    conf_true = '{"cpu":{"allowDecoding":true},"cache":"/vol1/mediasrv.transcode"}\n'
    conf_false = '{"cpu":{"allowDecoding":false},"cache":"/vol1/mediasrv.transcode"}\n'
    mock = mock_file(root, [
        {"match": "nvidia-smi --query-gpu", "out": "Quadro P620, 580.142, 2048 MiB, 0 MiB, 0 %\n"},
        {"match": "mediasrv cpuSetting allowDecoding=true", "rc": 0, "out": '{"result":"succ"}',
         "write": {"usr/trim/etc/mediasrv.conf": conf_true}},
        {"match": "mediasrv cpuSetting allowDecoding=false", "rc": 0, "out": '{"result":"succ"}',
         "write": {"usr/trim/etc/mediasrv.conf": conf_false}},
    ] + SYS_SYSTEMCTL)
    log = os.path.join(root, "cmds.log")
    srv = start_server(root, mock, log)
    try:
        code, html = http("/")
        assert code == 200 and "chipCpu" in html and "/api/cpu/enable" in html
        s = status()
        assert s["cpu"]["allow_decoding"] is False, s["cpu"]
        assert s["verdict"]["can_cpu_enable"] is True and s["verdict"]["can_cpu_disable"] is False
        assert s["verdict"]["code"] == "needs_repair"
        code, body = http("/api/cpu/enable", "POST", {"X-FNNV": "1"})
        assert code == 200, body
        t = wait_task(json.loads(body)["task_id"])
        assert t["status"] == "success", t
        s = status()
        assert s["cpu"]["allow_decoding"] is True, s["cpu"]
        assert s["verdict"]["can_cpu_disable"] is True and s["verdict"]["can_cpu_enable"] is False
        code, body = http("/api/cpu/disable", "POST", {"X-FNNV": "1"})
        t = wait_task(json.loads(body)["task_id"])
        assert t["status"] == "success", t
        s = status()
        assert s["cpu"]["allow_decoding"] is False, s["cpu"]
        print("PASS CPU decode fallback toggle (enable/disable)")
    finally:
        stop_server(srv)

    # CLI used by install_callback: fresh root with allowDecoding=false -> true
    root2 = make_root(root + "_cli")
    mock2 = mock_file(root2, [
        {"match": "mediasrv cpuSetting allowDecoding=true", "rc": 0, "out": '{"result":"succ"}',
         "write": {"usr/trim/etc/mediasrv.conf": conf_true}},
    ] + SYS_SYSTEMCTL)
    env = dict(os.environ, FNV_ROOT=root2, FNV_MOCK_FILE=mock2, PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, APP, "--ensure-cpu-decode"], env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    out = p.stdout.decode("utf-8", "replace")
    assert p.returncode == 0 and "已自动开启" in out, (p.returncode, out)
    assert json.loads(open(os.path.join(root2, "usr", "trim", "etc", "mediasrv.conf"),
                           encoding="utf-8").read())["cpu"]["allowDecoding"] is True
    # idempotent second run
    p = subprocess.run([sys.executable, APP, "--ensure-cpu-decode"], env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    out = p.stdout.decode("utf-8", "replace")
    assert p.returncode == 0 and "已开启" in out, (p.returncode, out)

    # CLI fallback: mediasrv API unreachable -> config written directly
    root3 = make_root(root + "_cli2")
    mock3 = mock_file(root3, [] + SYS_SYSTEMCTL)
    env3 = dict(os.environ, FNV_ROOT=root3, FNV_MOCK_FILE=mock3, PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, APP, "--ensure-cpu-decode"], env=env3,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    out = p.stdout.decode("utf-8", "replace")
    assert p.returncode == 0 and "已写入配置" in out, (p.returncode, out)
    assert json.loads(open(os.path.join(root3, "usr", "trim", "etc", "mediasrv.conf"),
                           encoding="utf-8").read())["cpu"]["allowDecoding"] is True
    print("PASS CLI --ensure-cpu-decode (auto-enable on install + idempotent + conf fallback)")


def test_stale_shim_update(root):
    root = make_root(root)
    dropin = os.path.join(root, "etc", "systemd", "system", "mediasrv.service.d", "10-fnnv-shim.conf")
    active = os.path.join(root, "usr", "local", "lib", "fnnv", "fnnv_shim.so")
    write(dropin, '[Service]\nEnvironment="LD_PRELOAD=/usr/local/lib/fnnv/fnnv_shim.so"\n'
                  'Environment="FN_SHIM_MODE=rewrite"\nEnvironment="FN_SHIM_SWO=1"\n'
                  'Environment="HOME=/root"\nEnvironment="CUDA_CACHE_PATH=/root/.nv/ComputeCache"\n'
                  'Environment="CUDA_CACHE_MAXSIZE=1073741824"\n')
    write(active, "OLD-SHIM-BUILD")
    conf_true = '{"cpu":{"allowDecoding":true},"cache":"/vol1/mediasrv.transcode"}\n'
    mock = mock_file(root, [
        {"match": "nvidia-smi --query-gpu", "out": "Quadro P620, 580.142, 2048 MiB, 0 MiB, 0 %\n"},
        {"match": "CUDA_CACHE_MAXSIZE", "rc": 0, "out": "prewarm ok\n",
         "touch": ["root/.nv/ComputeCache/8/a/k1", "root/.nv/ComputeCache/8/b/k2"]},
        {"match": "mediasrv cpuSetting allowDecoding=true", "rc": 0, "out": '{"result":"succ"}',
         "write": {"usr/trim/etc/mediasrv.conf": conf_true}},
    ] + SYS_SYSTEMCTL)
    srv = start_server(root, mock, os.path.join(root, "cmds.log"))
    try:
        s = status()
        assert s["shim"]["stale"] is True, s["shim"]
        assert s["verdict"]["code"] == "incomplete", s["verdict"]
        assert s["verdict"]["can_apply"] is True
        assert "不是最新版本" in s["verdict"]["message"], s["verdict"]["message"]
        code, body = http("/api/repair/apply", "POST", {"X-FNNV": "1"})
        t = wait_task(json.loads(body)["task_id"])
        assert t["status"] == "success", t
        s = status()
        assert s["shim"]["stale"] is False, s["shim"]
        assert s["verdict"]["code"] == "patched", s["verdict"]
        assert open(active).read() == "ELF-FAKE-PAYLOAD"
        print("PASS stale active .so detected -> apply updates it -> patched")
    finally:
        stop_server(srv)


def main():
    base = os.path.join(ROOT_DIR, "scratch", "mockroot")
    try:
        test_normal_flow(os.path.join(base, "a"))
        test_incomplete_flow(os.path.join(base, "b"))
        test_driver_missing_install(os.path.join(base, "c"))
        test_driver_broken_repair(os.path.join(base, "d"))
        test_bundled_driver_offline(os.path.join(base, "e"))
        test_prewarm_action_and_legacy_dropin(os.path.join(base, "f"))
        test_cpu_toggle_and_cli(os.path.join(base, "g"))
        test_stale_shim_update(os.path.join(base, "h"))
        print("ALL MOCK TESTS PASSED")
    finally:
        if os.path.exists(base):
            shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    main()
