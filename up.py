#!/usr/bin/env python3
"""Minimal SSH upload-and-exec helper for deploying to a fnOS NAS.

All connection details come from environment variables so nothing secret
lives in the repository:

    export FN_NAS_HOST=192.168.x.x
    export FN_NAS_USER=your-user
    export FN_NAS_PASS=your-password        # optional: omit if using a key
    export FN_NAS_KEY=~/.ssh/id_ed25519     # optional: private key path

Usage:
    python up.py <local-file> <remote-path> [command] [timeout] [sudo]

Example:
    python up.py fn-nvidia-shim.fpk /tmp/fn-nvidia-shim.fpk \
        "/usr/trim/bin/appcenter-cli install-fpk /tmp/fn-nvidia-shim.fpk" 180 sudo

The file is base64-written over an exec channel, so no scp/sftp is needed on
the NAS side. `command` defaults to `bash <remote-path>`; use `-` to only
upload.
"""
import base64
import os
import shlex
import sys


def _connect():
    import paramiko

    host = os.environ.get("FN_NAS_HOST", "")
    user = os.environ.get("FN_NAS_USER", "")
    password = os.environ.get("FN_NAS_PASS", "")
    key_path = os.environ.get("FN_NAS_KEY", "")
    port = int(os.environ.get("FN_NAS_PORT", "22"))
    if not host or not user:
        raise SystemExit("FN_NAS_HOST and FN_NAS_USER must be set")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    kwargs = {"timeout": 20, "allow_agent": False, "look_for_keys": False}
    if key_path:
        kwargs["key_filename"] = os.path.expanduser(key_path)
    elif password:
        kwargs["password"] = password
    client.connect(host, port, user, **kwargs)

    def run(cmd, timeout=120, sudo=False):
        if sudo:
            if not password:
                raise SystemExit("sudo requires FN_NAS_PASS")
            quoted = "'" + cmd.replace("'", "'\"'\"'") + "'"
            cmd = "echo %s | sudo -S bash -c %s" % (shlex.quote(password), quoted)
        _, out_f, err_f = client.exec_command(cmd, timeout=timeout)
        out = out_f.read().decode("utf-8", "ignore")
        err = err_f.read().decode("utf-8", "ignore")
        return out + ("\n[ERR] " + err if err.strip() else "")

    return client, run


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    local, remote = sys.argv[1], sys.argv[2]
    command = sys.argv[3] if len(sys.argv) > 3 else "bash %s" % remote
    timeout = int(sys.argv[4]) if len(sys.argv) > 4 else 120
    sudo = len(sys.argv) > 5 and sys.argv[5] == "sudo"

    client, run = _connect()
    try:
        payload = base64.b64encode(open(local, "rb").read()).decode()
        chunk = 180000  # keep each remote command well below ARG_MAX
        b64_remote = remote + ".b64"
        first = True
        for i in range(0, len(payload), chunk):
            part = payload[i:i + chunk]
            op = ">" if first else ">>"
            cmd = "printf '%%s' %s %s %s" % (shlex.quote(part), op, shlex.quote(b64_remote))
            res = run(cmd, timeout=60)
            if "[ERR]" in res and "No such" not in res and "print" not in res:
                print("UPLOAD FAILED:\n" + res)
                sys.exit(1)
            first = False
        res = run("base64 -d %s > %s && rm -f %s" % (
            shlex.quote(b64_remote), shlex.quote(remote), shlex.quote(b64_remote)), timeout=120)
        if "[ERR]" in res:
            print("DECODE FAILED:\n" + res)
            sys.exit(1)
        print("[uploaded] %s (%d bytes)" % (remote, os.path.getsize(local)))
        if command == "-":
            return
        print(run(command, timeout=timeout, sudo=sudo))
    finally:
        client.close()


if __name__ == "__main__":
    main()
