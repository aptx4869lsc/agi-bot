import pathlib, py_compile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(r"D:\makefun-bot")

# ---- 1. github.push: 校验 + 重试 ----
g = ROOT / "github.py"
t = g.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in t else "\n"
if "def push" in t and "ls-remote" not in t:
    start = t.find("def push")
    end = t.find("def set_meta")
    new_fn = nl.join([
        'def push(repo_dir, token, full_name, branch="submission"):',
        '    """push 并校验远端确实有该 commit；失败重试 3 次，仍失败返回空串。"""',
        '    url = f"https://x-access-token:{token}@github.com/{full_name}.git"',
        '    subprocess.run(["git", "remote", "remove", "origin"], cwd=str(repo_dir), capture_output=True, text=True, timeout=120)',
        '    subprocess.run(["git", "remote", "add", "origin", url], cwd=str(repo_dir), capture_output=True, text=True, timeout=120)',
        '    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(repo_dir), capture_output=True, text=True).stdout.strip()',
        '    for _ in range(3):',
        '        subprocess.run(["git", "push", "-f", "origin", "HEAD:refs/heads/" + branch],',
        '                       cwd=str(repo_dir), capture_output=True, text=True, timeout=300)',
        '        ls = subprocess.run(["git", "ls-remote", "origin"], cwd=str(repo_dir),',
        '                            capture_output=True, text=True, timeout=120).stdout',
        '        if head and head in ls:',
        '            return head',
        '        time.sleep(3)',
        '    return ""',
        '', '']).replace(nl, nl)
    t = t[:start] + new_fn + t[end:]
    if not any(l.strip() == "import time" for l in t.split(nl)[:30]):
        t = "import time" + nl + t
    g.write_bytes(t.encode("utf-8"))
    py_compile.compile(str(g), doraise=True)
    print("github.push hardened + compile OK")
else:
    print("github.push already hardened")

# ---- 2. builder: LICENSE(SPDX) + push 失败不提交 ----
b = ROOT / "builder.py"
t = b.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in t else "\n"
MIT = ("SPDX-License-Identifier: MIT" + nl + nl + "MIT License" + nl + nl +
       "Copyright (c) 2026 make.fun entry authors" + nl + nl +
       "Permission is hereby granted, free of charge, to any person obtaining a copy" + nl +
       "of this software and associated documentation files (the \"Software\"), to deal" + nl +
       "in the Software without restriction, including without limitation the rights" + nl +
       "to use, copy, modify, merge, publish, distribute, sublicense, and/or sell" + nl +
       "copies of the Software, and to permit persons to whom the Software is" + nl +
       "furnished to do so, subject to the following conditions:" + nl + nl +
       "The above copyright notice and this permission notice shall be included in all" + nl +
       "copies or substantial portions of the Software." + nl + nl +
       "THE SOFTWARE IS PROVIDED \"AS IS\", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR" + nl +
       "IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY," + nl +
       "FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE" + nl +
       "AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER" + nl +
       "LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM," + nl +
       "OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE" + nl +
       "SOFTWARE." + nl)

if "ensure_license" not in t:
    old = '        self.write_readme(full, title)'
    new = ('        self.ensure_license()' + nl + old)
    assert old in t
    t = t.replace(old, new, 1)
    helper = nl.join([
        '    def ensure_license(self):',
        '        """平台硬要求：根 LICENSE 必须带 SPDX-License-Identifier 行，否则 license_osi 判 license_missing。"""',
        '        lic = self.repo / "LICENSE"',
        '        body = ""',
        '        if lic.exists():',
        '            body = lic.read_text(encoding="utf-8", errors="ignore")',
        '        if "SPDX-License-Identifier:" in body:',
        '            return',
        '        lic.write_text(_MIT_LICENSE, encoding="utf-8")',
        '', ''])
    anchor = '    def ship(self'
    i = t.find(anchor)
    assert i > 0
    t = t[:i] + helper.replace(nl, nl) + t[i:]
    # 常量放在模块级：第一个 import 后
    lines = t.split(nl)
    idx = 0
    for k, l in enumerate(lines[:40]):
        if l.startswith("import ") or l.startswith("from "):
            idx = k + 1
    const = ["_MIT_LICENSE = " + repr(MIT)]
    lines[idx:idx] = const
    t = nl.join(lines)
    b.write_bytes(t.encode("utf-8"))
    py_compile.compile(str(b), doraise=True)
    print("LICENSE(SPDX) enforced + compile OK")
else:
    print("ensure_license already present")

t = b.read_text(encoding="utf-8")
if "github push failed" not in t:
    old = '        sha = gh.push(self.repo, tok, full)'
    new = ('        sha = gh.push(self.repo, tok, full)' + nl +
           '        if not sha:' + nl +
           '            self.bot.state.log("push_failed", slug=self.slug)' + nl +
           '            return False, "github push failed: commit not on remote; refused to submit"')
    assert old in t
    t = t.replace(old, new, 1)
    b.write_bytes(t.encode("utf-8"))
    py_compile.compile(str(b), doraise=True)
    print("push guard added + compile OK")
else:
    print("push guard already present")
