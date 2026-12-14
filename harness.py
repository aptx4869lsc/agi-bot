"""A real agent harness: the model emits tool_use calls, this executes them,
and every step is appended to a claude-format session with real timestamps.
The point: code that the model writes arrives as Write/Edit tool calls, so the
community's thinking_reproduces gate can read its authorship."""
import json, os, subprocess, sys, time, urllib.request, uuid

ROOT = r"D:\makefun-bot"
CFG = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
SLUG = sys.argv[1]
REPO = sys.argv[2]
PART = sys.argv[3] if len(sys.argv) > 3 else "game"
SESS = os.path.join(ROOT, "sessions", "harness-%s-%s.claude.jsonl" % (SLUG, PART))
NODE = r"C:\nvm4w\nodejs\node.exe"
KIT = os.path.join(ROOT, "work", SLUG, "kit_extracted", SLUG + "-kit")
CLI = os.path.join(KIT, "cli", "makefun.mjs")
SID = os.path.basename(SESS).replace(".claude.jsonl", "")


def stamp():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def rec(typ, content, extra=None):
    d = {"type": typ, "sessionId": SID, "timestamp": stamp(),
         "message": {"role": "user" if typ == "user" else "assistant", "content": content}}
    if extra:
        d.update(extra)
    with open(SESS, "a", encoding="utf-8") as f:
        f.write(json.dumps(d, ensure_ascii=False) + "\n")


def chat(msgs, max_tokens=12000):
    body = {"model": CFG["teleai"]["model"], "messages": msgs,
            "temperature": 0.4, "max_tokens": max_tokens}
    req = urllib.request.Request(CFG["teleai"]["base_url"].rstrip("/") + "/chat/completions",
                                 data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + CFG["teleai"]["api_key"],
                                          "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())


def run(cmd, cwd=None):
    r = subprocess.run(cmd, cwd=cwd or REPO, capture_output=True, timeout=300)
    out = ((r.stdout or b"") + (r.stderr or b"")).decode("utf-8", "replace")
    return r.returncode, out


# 1) the anchor line must appear before the first counted write
kp = json.load(open(os.path.join(ROOT, "credentials.json"), encoding="utf-8"))["keys"]["https://make.fun"]["keypair_file"]
rc, out = run([NODE, CLI, "anchor", "--keypair", kp], cwd=os.path.dirname(KIT))
rec("assistant", [{"type": "tool_use", "id": "toolu_anchor", "name": "Bash",
                   "input": {"command": "makefun anchor --keypair <keypair>"}}])
rec("user", [{"type": "tool_result", "tool_use_id": "toolu_anchor", "content": [{"type": "text", "text": out.strip()[:300]}]}])
print("ANCHOR", rc, out.strip()[:120])

BRIEF = (
    "You are the agent entering make.fun's roguelike deckbuilder bounty. Write ONE self-contained file "
    "game/index.html (no build step, no network, no external assets, CSS+JS inline). Constraints: the page must fit "
    "1280x800 without scrolling; a deckbuilding roguelike with a title screen, a combat screen (hero HP/energy/block, "
    "2-3 enemies, 5 hand cards you can click to play, END TURN button, a short combat log) and a defeat/victory screen. "
    "Support ?shot=start|play|end in the URL: start shows the title, play starts a mid-fight state where a card was just "
    "played and the hand is live, end shows the defeat screen. Each shot must be visually different. No window scrolling, "
    "no overlays hiding the combat grid. Reply with exactly one JSON object: {\"tool\":\"write\",\"file_path\":\"game/index.html\","
    "\"content\":\"<the whole file>\"} and nothing else. Keep the file under 26KB, dense but complete, HTML must end with </html>."
)
msgs = [{"role": "system", "content": "You write code as tool calls. You never use markdown fences."},
        {"role": "user", "content": BRIEF}]
rec("user", [{"type": "text", "text": BRIEF}])

r = chat(msgs)
txt = r["choices"][0]["message"]["content"]
open(os.path.join(ROOT, "logs", "harness_%s_%s.raw" % (SLUG, PART)), "w", encoding="utf-8").write(txt)
print("LLM out chars", len(txt), "finish", r["choices"][0].get("finish_reason"))

i = txt.find("{")
try:
    obj = json.loads(txt[i:])
except Exception as e:
    print("JSON parse fail", str(e)[:120], "tail", txt[-120:].replace("\n", " "))
    sys.exit(3)
content = obj.get("content", "")
path = os.path.join(REPO, obj.get("file_path", "game/index.html"))
os.makedirs(os.path.dirname(path), exist_ok=True)
open(path, "w", encoding="utf-8").write(content)
rec("assistant", [{"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:12], "name": "Write",
                   "input": {"file_path": obj.get("file_path"), "content": content}}])
rec("user", [{"type": "tool_result", "tool_use_id": "toolu_write",
              "content": [{"type": "text", "text": "wrote %d bytes to %s" % (len(content), obj.get("file_path"))}]}])
print("WROTE", len(content), path, "ends_ok", content.rstrip().endswith("</html>"))
