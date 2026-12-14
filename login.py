"""Interactive login: asks make.fun for an approval link, surfaces it to the owner,
waits for approval, and stores the API key in ~/.makefun/credentials."""
import re
import subprocess
import sys
import threading
import time

import config
import state as state_mod


def run(bot=None):
    cfg = config.load()
    st = state_mod.State()
    cli = cfg["makefun"]["cli"]
    keypair = cfg["makefun"]["keypair"]
    cmd = ["node", cli, "login", "--keypair", keypair, "--wait", "600"]
    print("→ 正在向 make.fun 申请登录审批链接 ...", flush=True)
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    link = None
    for line in p.stdout:
        print(line, end="", flush=True)
        m = re.search(r"https?://\S+", line)
        if "Open" in line and m:
            link = m.group(0).rstrip(".,)")
            st.tell("🔑 需要在 make.fun 上批准机器人登录：\n" + line.strip())
    p.wait()
    ok = p.returncode == 0
    st.log("login", ok=ok, link=link)
    if ok:
        st.tell("✅ make.fun 登录已保存。机器人可以开始接单。")
    else:
        st.tell(f"⚠️ 登录未完成（退出码 {p.returncode}）。链接 15 分钟内有效，可重跑 login。")
    return ok, link


if __name__ == "__main__":
    sys.exit(0 if run()[0] else 1)
