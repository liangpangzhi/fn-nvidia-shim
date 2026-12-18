#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local fnpack-equivalent builder for fn-nvidia-shim*.fpk.

Produces the same on-disk layout that fnpack 1.3.4 (build --nosign) emits:
  fn-nvidia-shim.fpk  (tar.gz)
    app.tgz           (tar.gz of app/: bin/**, server/**, www/**, ui/**, config/*, optional driver/*.run)
    cmd/**            (executable hooks)
    config/privilege, config/resource
    ICON.PNG, ICON_256.PNG
    manifest          (with checksum = md5(app.tgz) + desktop_* fields)
    wizard/install

Options:
  --out PATH               output fpk path
  --driver PATH            bundle an NVIDIA .run installer into app/driver/ (streamed)
  --override key=value     override a manifest field (repeatable), e.g. version=2.2.0
"""
import hashlib
import io
import os
import shutil
import sys
import tarfile
import tempfile
import time


def _info(name, mode, isdir=False, size=0):
    ti = tarfile.TarInfo(name)
    ti.mode = mode
    ti.uid = 0
    ti.gid = 0
    ti.uname = "root"
    ti.gname = "root"
    ti.mtime = int(time.time())
    if isdir:
        ti.type = tarfile.DIRTYPE
        ti.size = 0
    else:
        ti.type = tarfile.REGTYPE
        ti.size = size
    return ti


def _add_dir(tf, name):
    tf.addfile(_info(name, 0o755, isdir=True))


def _add_file(tf, name, data, mode):
    tf.addfile(_info(name, mode, size=len(data)), io.BytesIO(data))


def _add_big_file(tf, arcname, src_path, mode):
    ti = tf.gettarinfo(src_path, arcname)
    ti.mode = mode
    ti.uid = 0
    ti.gid = 0
    ti.uname = "root"
    ti.gname = "root"
    with open(src_path, "rb") as f:
        tf.addfile(ti, f)


def _walk(root):
    """Yield (relpath, isdir) sorted, dirs before their children."""
    out = []
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        files = sorted(f for f in files if not f.endswith(".pyc"))
        relbase = os.path.relpath(base, root).replace("\\", "/")
        if relbase == ".":
            relbase = ""
        for d in dirs:
            out.append((relbase + "/" + d if relbase else d, True))
        for f in files:
            out.append((relbase + "/" + f if relbase else f, False))
    return out


def build_app_tgz_to(dst_path, fpkg, driver_path=None):
    """Write app.tgz to dst_path (streamed so a 400MB driver stays out of RAM)."""
    app_dir = os.path.join(fpkg, "app")
    cfg_dir = os.path.join(fpkg, "config")
    with tarfile.open(dst_path, "w:gz", format=tarfile.GNU_FORMAT, compresslevel=6) as tf:
        for rel, isdir in _walk(app_dir):
            if driver_path and (rel == "driver" or rel.startswith("driver/")):
                continue  # never ship a driver left in the tree by accident
            full = os.path.join(app_dir, *rel.split("/"))
            if isdir:
                _add_dir(tf, rel)
            else:
                with open(full, "rb") as f:
                    data = f.read()
                mode = 0o644
                if rel.startswith("bin/") or rel.endswith(".so") or rel.endswith(".py"):
                    mode = 0o755
                _add_file(tf, rel, data, mode)
        # fnpack mirrors project config/ into app.tgz as well
        _add_dir(tf, "config")
        for name in sorted(os.listdir(cfg_dir)):
            full = os.path.join(cfg_dir, name)
            if os.path.isfile(full):
                with open(full, "rb") as f:
                    _add_file(tf, "config/" + name, f.read(), 0o644)
        if driver_path:
            _add_dir(tf, "driver")
            _add_big_file(tf, "driver/" + os.path.basename(driver_path), driver_path, 0o755)


def md5_stream(fobj):
    h = hashlib.md5()
    for chunk in iter(lambda: fobj.read(1024 * 1024), b""):
        h.update(chunk)
    return h.hexdigest()


def build_manifest(fpkg, app_md5, overrides=None):
    overrides = dict(overrides or {})
    items = []
    seen = set()
    with open(os.path.join(fpkg, "manifest"), "r", encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line.strip() or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if k == "checksum":
                continue  # recomputed below
            if k in overrides:
                v = overrides[k]
            items.append((k, v))
            seen.add(k)
    for k, v in overrides.items():
        if k not in seen and k != "checksum":
            items.append((k, v))
            seen.add(k)
    for extra in ("desktop_uidir", "desktop_applaunchname"):
        if extra not in seen:
            items.append((extra, ""))
    items.append(("checksum", app_md5))
    return "\n".join("%-27s= %s" % (k, v) for k, v in items) + "\n"


def build_fpk(fpkg, out_path, driver_path=None, overrides=None):
    fpkg = os.path.abspath(fpkg)
    if driver_path:
        driver_path = os.path.abspath(driver_path)
        if not os.path.isfile(driver_path):
            raise SystemExit("driver file not found: %s" % driver_path)

    tmpdir = tempfile.mkdtemp(prefix="fnnv-fpk-")
    try:
        app_tgz = os.path.join(tmpdir, "app.tgz")
        build_app_tgz_to(app_tgz, fpkg, driver_path)
        with open(app_tgz, "rb") as f:
            app_md5 = md5_stream(f)
        app_size = os.path.getsize(app_tgz)
        manifest = build_manifest(fpkg, app_md5, overrides).encode("utf-8")

        entries = []
        cmd_dir = os.path.join(fpkg, "cmd")
        entries.append(("cmd", None, 0o755))
        for name in sorted(os.listdir(cmd_dir)):
            with open(os.path.join(cmd_dir, name), "rb") as f:
                entries.append(("cmd/" + name, f.read(), 0o755))
        cfg_dir = os.path.join(fpkg, "config")
        entries.append(("config", None, 0o755))
        for name in sorted(os.listdir(cfg_dir)):
            with open(os.path.join(cfg_dir, name), "rb") as f:
                entries.append(("config/" + name, f.read(), 0o644))
        for name in ("ICON.PNG", "ICON_256.PNG"):
            with open(os.path.join(fpkg, name), "rb") as f:
                entries.append((name, f.read(), 0o644))
        entries.append(("manifest", manifest, 0o644))
        wiz_dir = os.path.join(fpkg, "wizard")
        entries.append(("wizard", None, 0o755))
        for name in sorted(os.listdir(wiz_dir)):
            with open(os.path.join(wiz_dir, name), "rb") as f:
                entries.append(("wizard/" + name, f.read(), 0o644))

        with tarfile.open(out_path, "w:gz", format=tarfile.GNU_FORMAT, compresslevel=6) as tf:
            _add_big_file(tf, "app.tgz", app_tgz, 0o644)
            for name, data, mode in entries:
                if data is None:
                    _add_dir(tf, name)
                else:
                    _add_file(tf, name, data, mode)

        # self-verify (streamed md5 of app.tgz inside the produced fpk)
        with tarfile.open(out_path, "r:gz") as tf:
            m = tf.extractfile("manifest").read().decode("utf-8")
            h = hashlib.md5()
            ex = tf.extractfile("app.tgz")
            for chunk in iter(lambda: ex.read(1024 * 1024), b""):
                h.update(chunk)
        assert h.hexdigest() == app_md5
        assert ("checksum                   = " + app_md5) in m
        size = os.path.getsize(out_path)
        with open(out_path, "rb") as f:
            md5 = md5_stream(f)
        return size, md5, app_size, app_md5
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    fpkg = os.path.join(root, "fpk")
    out = os.path.join(root, "fn-nvidia-shim.fpk")
    driver = None
    overrides = {}
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--fpkg" and i + 1 < len(args):
            fpkg = args[i + 1]
            i += 2
        elif a == "--out" and i + 1 < len(args):
            out = args[i + 1]
            i += 2
        elif a == "--driver" and i + 1 < len(args):
            driver = args[i + 1]
            i += 2
        elif a == "--override" and i + 1 < len(args):
            kv = args[i + 1]
            if "=" not in kv:
                raise SystemExit("bad --override: " + kv)
            k, v = kv.split("=", 1)
            overrides[k.strip()] = v.strip()
            i += 2
        else:
            raise SystemExit("unknown argument: " + a)
    size, md5, asz, amd5 = build_fpk(fpkg, out, driver, overrides)
    print("built %s: %d bytes, md5=%s (app.tgz %d bytes, md5=%s%s)" % (
        out, size, md5, asz, amd5,
        (", bundled driver: " + os.path.basename(driver)) if driver else ""))


if __name__ == "__main__":
    main()
