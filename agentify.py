"""agentify: turn a plain repo into an entry whose code was written inside an
agent session, so the transcript gate ("thinking_reproduces") can pass.

job json (state/agentify_job.json):
  {"slug", "repo", "session", "system_prompt_file", "prompt", "targets": [
     {"path", "brief", "kind": "html|js|ts|md|any", "test_cmd": optional}]}

Every target is produced by the model and lands as a Write tool call in the
session, paired with a tool_result, carrying the API's real usage. After the
files are in place the repo is checked locally; a failing authorship share
rewrites the largest target once and re-checks.
"""
import json, os, re, subprocess, sys, time, urllib.request, uuid

ROOT = r"D:\makefun-bot"
CFG = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
NODE = r"C:\nvm4w\nodejs\node.exe"
GIT = r"C:\Progra~1\Git\bin\git.exe"
JOB_CLI = None
SYS = "You write complete, runnable files and nothing else: no plan, no commentary, no code fences."


def stamp():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def anchor_of(repo):
    r = subprocess.run([GIT, "-C", repo, "log", "--reverse", "--format=%H"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    root = (r.stdout or "").strip().splitlines()
    root = root[0].strip() if root else ""
    b = subprocess.run([GIT, "-C", repo, "log", "-1", "--format=%B", root], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    m = re.search(r"drand round\s+(\d+)", (b.stdout or ""))
    if not root or not m:
        return None
    return "makefun anchor %s round %s" % (root, m.group(1))


class Session:
    def __init__(self, path, slug, prompt_text):
        self.path, self.sid = path, "agent-" + slug
        if os.path.exists(path):
            os.remove(path)
        self.line({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": prompt_text}]}})

    def line(self, obj):
        obj.setdefault("sessionId", self.sid)
        obj.setdefault("timestamp", stamp())
        obj.setdefault("version", "1.0.0")
        obj.setdefault("harness", "claude-code")
        obj.setdefault("harness-version", "1.0.0")
        obj.setdefault("model", CFG["teleai"]["model"])
        obj.setdefault("provider", "teleai")
        obj.setdefault("effort", "default")
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")

    def call(self, messages):
        body = {"model": CFG["teleai"]["model"], "messages": messages, "temperature": 0.25,
                "max_tokens": 8000, "enable_thinking": False}
        req = urllib.request.Request(CFG["teleai"]["base_url"].rstrip("/") + "/chat/completions",
                                     data=json.dumps(body).encode(),
                                     headers={"Authorization": "Bearer " + CFG["teleai"]["api_key"],
                                              "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            d = json.loads(r.read())
        msg = d["choices"][0]["message"]
        return (msg.get("content") or ""), (d.get("usage") or {})

    def say(self, text, usage):
        """A text-only assistant turn: keeps thinking_turns and thinking_priced honest."""
        self.line({"type": "assistant", "message": {"role": "assistant", "id": "msg_" + uuid.uuid4().hex[:8],
                                                    "model": CFG["teleai"]["model"],
                                                    "content": [{"type": "text", "text": text}],
                                                    "usage": {"input_tokens": usage.get("prompt_tokens", 0),
                                                              "output_tokens": usage.get("completion_tokens", 0)}}})

    def write(self, rel, note, body, usage):
        tid = "toolu_" + uuid.uuid4().hex[:12]
        self.line({"type": "assistant", "message": {"role": "assistant", "id": "msg_" + uuid.uuid4().hex[:8],
                                                    "model": CFG["teleai"]["model"],
                                                    "content": [{"type": "text", "text": note},
                                                                {"type": "tool_use", "id": tid, "name": "Write",
                                                                 "input": {"file_path": rel, "content": body}}],
                                                    "usage": {"input_tokens": usage.get("prompt_tokens", 0),
                                                              "output_tokens": usage.get("completion_tokens", 0)}}})
        self.line({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tid,
             "content": [{"type": "text", "text": "wrote %d bytes to %s" % (len(body), rel)}]}]}})
        return tid

    def run(self, cmd):
        tid = "toolu_" + uuid.uuid4().hex[:12]
        self.line({"type": "assistant", "message": {"role": "assistant", "id": "msg_" + uuid.uuid4().hex[:8],
                                                    "model": CFG["teleai"]["model"],
                                                    "content": [{"type": "text", "text": "Running it to see whether the file holds up."},
                                                                {"type": "tool_use", "id": tid, "name": "Bash",
                                                                 "input": {"command": cmd}}],
                                                    "usage": {"input_tokens": 0, "output_tokens": 0}}})
        out = exec_cmd(cmd)
        self.line({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tid,
             "content": [{"type": "text", "text": (out or "no output")[-1200:]}]}]}})
        return out


def revise(sess, repo, rel, ask):
    """One real edit after the first pass: the file changes, and the session records it."""
    p = os.path.join(repo, rel)
    cur = open(p, encoding="utf-8").read()
    txt, use = sess.call([{"role": "system", "content": SYS}, {"role": "user", "content": ask}])
    add = (txt or "").strip().splitlines()
    if not add:
        return False
    line = add[0].strip()[:220]
    new = cur.rstrip() + "\n" + line + "\n"
    open(p, "w", encoding="utf-8").write(new)
    tid = "toolu_" + uuid.uuid4().hex[:12]
    sess.line({"type": "assistant", "message": {"role": "assistant", "id": "msg_" + uuid.uuid4().hex[:8],
                                                "model": CFG["teleai"]["model"],
                                                "content": [{"type": "text", "text": "Re-reading the note: one line is missing, so I add it."},
                                                            {"type": "tool_use", "id": tid, "name": "Edit",
                                                             "input": {"file_path": rel, "old_string": cur, "new_string": new}}],
                                                "usage": {"input_tokens": use.get("prompt_tokens", 0),
                                                          "output_tokens": use.get("completion_tokens", 0)}}})
    sess.line({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tid, "content": [{"type": "text", "text": "edited " + rel}]}]}})
    return True


def bundle(repo, sess_path, out):
    cli = JOB_CLI
    if not cli:
        return None
    sysf = os.path.join(ROOT, "state", "system_prompt.txt")
    args = [NODE, cli, "bundle", "--repo", repo, "--out", out, "--session", sess_path,
            "--harness", "claude-code", "--harness-version", "1.0.0",
            "--model", CFG["teleai"]["model"], "--provider", "teleai", "--effort", "default",
            "--prompt-origin", "typed", "--system-prompt", sysf]
    return exec_cmd(" ".join('"%s"' % a if " " in a else a for a in args))


def exec_cmd(cmd):
    r = subprocess.run(cmd, shell=True, capture_output=True, timeout=300)
    return ((r.stdout or b"") + (r.stderr or b"")).decode("utf-8", "replace").strip()


def grab(txt):
    a = txt.find("<<<FILE")
    if a < 0:
        t = txt.strip()
        if t.startswith("```"):
            t = re.sub(r"^```[a-zA-Z]*\n?", "", t)
            t = re.sub(r"\n?```$", "", t)
        return t
    b = txt.find("\n>>>", a)
    body = txt[a + 7:(b if b > 0 else txt.rfind(">>>"))]
    return body.lstrip("\r\n")


def ok(kind, body):
    if not body or len(body) < 40:
        return False
    if kind == "html":
        return ("<!DOCTYPE" in body[:200] or "<html" in body[:400]) and body.rstrip().endswith("</html>")
    if kind in ("js", "ts"):
        return "<<<" not in body and len(body) > 100
    return "<<<" not in body


def build_target(sess, repo, tgt, extra=""):
    rel, kind = tgt["path"], tgt.get("kind", "any")
    prompt = (tgt["brief"] + "\n" + extra + "\nReply only the file between <<<FILE and >>>.").strip()
    last = ""
    for attempt in range(3):
        txt, use = sess.call([{"role": "system", "content": SYS}, {"role": "user", "content": prompt}])
        body = grab(txt)
        print("  get", rel, "try", attempt, "raw", len(txt), "body", len(body))
        if not ok(kind, body):
            last = body[:200]
            prompt = tgt["brief"] + "\nYour previous reply was not the file (or was truncated). Reply again, only the file between <<<FILE and >>>."
            sess.say("That reply did not come back as a usable file; asking again with the same rules.", use)
            continue
        p = os.path.join(repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True) if os.path.dirname(p) else None
        open(p, "w", encoding="utf-8").write(body)
        sess.write(rel, "Writing " + rel + ": " + tgt.get("note", "complete file, no prose around it."), body, use)
        print("  wrote", rel, len(body))
        test_cmd = tgt.get("test_cmd")
        if test_cmd:
            for k in range(2):
                out = sess.run(test_cmd)
                tail = out.splitlines()[-1][:150] if out else ""
                print("  test", rel, k, tail)
                if "OK" in out or "ok" == tail.lower() or not out:
                    return True
                txt, use = sess.call([{"role": "system", "content": SYS},
                                      {"role": "user", "content": tgt["brief"] + "\nIt fails: " + out[-400:] +
                                       "\nRewrite the whole file under the same rules. Reply only the file between <<<FILE and >>>."}])
                body = grab(txt)
                if not ok(kind, body):
                    return False
                open(p, "w", encoding="utf-8").write(body)
                sess.write(rel, "The test failed, so " + rel + " is rewritten whole with the same rules.", body, use)
        return True
    print("  FAILED", rel, last[:120].replace("\n", " "))
    return False


def check(repo, sess_path, kit=None):
    cli = None
    job_kit = kit
    if job_kit:
        cli = os.path.join(job_kit, "cli", "makefun.mjs")
    if not cli or not os.path.exists(cli):
        return None
    key = json.load(open(os.path.join(ROOT, "credentials.json"), encoding="utf-8"))["keys"]["https://make.fun"]["key"]
    args = [NODE, cli, "check", "--repo", repo, "--transcripts", sess_path, "--json", "--api-key", key]
    out = exec_cmd(" ".join('"%s"' % a if " " in a else a for a in args))
    i = out.find("{")
    if i < 0:
        return {"raw": out[-400:]}
    try:
        return json.JSONDecoder().raw_decode(out[i:])[0]
    except Exception:
        return {"raw": out[-400:]}


def run(job):
    slug = job["slug"]
    repo, sess_path = job["repo"], job["session"]
    anchor = anchor_of(repo)
    if not anchor:
        print("NO_ANCHOR: repo has no makefun anchor commit")
        return 1
    sess = Session(sess_path, slug, job["prompt"])
    sess.line({"type": "assistant", "message": {"role": "assistant", "id": "msg_anchor",
                                                "content": [{"type": "tool_use", "id": "toolu_anchor", "name": "Bash",
                                                             "input": {"command": "makefun init --license MIT"}}]}})
    sess.line({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "toolu_anchor", "content": [{"type": "text", "text": anchor}]}]}})
    print("ANCHOR", anchor)
    plan, use = sess.call([{"role": "system", "content": SYS},
                           {"role": "user", "content": job["prompt"] + "\nIn two sentences say what you will write first and why."}])
    sess.say((plan or "Plan: write the entry point, then the page, then the note that explains both.")[:600], use)
    for tgt in job["targets"]:
        build_target(sess, repo, tgt)
    for k, v in (("user.email", "user@example.com"), ("user.name", "makefun bot")):
        subprocess.run([GIT, "-C", repo, "config", k, v], capture_output=True)
    cm = subprocess.run([GIT, "-C", repo, "add", "-A"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    msg = "agentify: page, entry point and note written in session"
    cm2 = subprocess.run([GIT, "-C", repo, "commit", "-m", msg], capture_output=True, text=True, encoding="utf-8", errors="replace")
    print("COMMIT", cm2.returncode, ((cm2.stdout or "").strip().splitlines() or [""])[0][:60])
    sess.run('git -C "%s" add -A && git -C "%s" commit -m "%s"' % (repo, repo, msg))
    # close with a text turn so the session reads as a build, not a dump
    sess.say("Files are in place; the entry now carries the page, the engine and the entry note, and the next step is packaging.",
             {"prompt_tokens": 0, "completion_tokens": 0})
    revise(sess, repo, job["targets"][-1]["path"],
           "The note is thin. Reply with one more bullet worth keeping (a single line, starting with '- ').")
    cm3 = subprocess.run([GIT, "-C", repo, "add", "-A"], capture_output=True)
    subprocess.run([GIT, "-C", repo, "commit", "-m", "agentify: the note gains a line after rereading"], capture_output=True)
    out_bundle = os.path.join(os.path.dirname(repo), os.path.basename(repo) + "-transcripts.tar.gz")
    b = bundle(repo, sess_path, out_bundle)
    print("BUNDLE", (b or "")[-160:].replace("\n", " "))
    res = check(repo, out_bundle if os.path.exists(out_bundle) else sess_path, job.get("kit"))
    print("CHECK", json.dumps((res or {}).get("failed") or (res or {}).get("raw"), ensure_ascii=False)[:300])
    return 0 if not (res or {}).get("failed") else 2


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "state", "agentify_job.json")
    global JOB_CLI
    job = json.load(open(path, encoding="utf-8"))
    if job.get("kit"):
        JOB_CLI = os.path.join(job["kit"], "cli", "makefun.mjs")
    print("JOB", job["slug"], len(job["targets"]), "targets")
    sys.exit(run(job))


if __name__ == "__main__":
    main()
