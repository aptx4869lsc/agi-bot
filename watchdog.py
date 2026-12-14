# -*- coding: utf-8 -*-
"""Keep the shipping loop and DNS pin alive; log a heartbeat."""
import pathlib, subprocess, time, json

LOG = pathlib.Path(r"D:\makefun-bot\logs\watchdog.log")
PY = r"C:\Progra~1\Python312\python.exe"


def w(s):
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), s))


def procs():
    o = subprocess.run(["wmic", "process", "get", "ProcessId,CommandLine", "/format:csv"], capture_output=True)
    return (o.stdout or b"").decode("utf-8", "replace")


def ensure_retry():
    if "retry_ship.py" in procs():
        return "retry alive"
    subprocess.run(["wmic", "process", "call", "create", PY + r" -u D:\makefun-bot\retry_ship.py"], capture_output=True)
    return "retry restarted"


def ensure_dns():
    import urllib.request
    try:
        socket_free_check()
        return "dns ok"
    except Exception:
        subprocess.run([PY, "-u", r"D:\makefun-bot\pin_hosts.py"], capture_output=True)
        return "dns repinned"


def socket_free_check():
    import socket
    socket.getaddrinfo("make.fun", 443)[0]


if __name__ == "__main__":
    r = {"retry": ensure_retry(), "dns": ensure_dns()}
    w(json.dumps(r))
    print(r)
