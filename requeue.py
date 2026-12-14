import io, json
p = r"state\state.json"
d = json.load(io.open(p, encoding="utf-8"))
slug = "tiny-spreadsheet-01-run-20261201"
t = d["tasks"][slug]
t["status"] = "needs_repair"
t["attempts"] = 0
t["gh_tries"] = 0
t["last"] = "kit 校验+attempts 归零，重排重试"
io.open(p, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False, indent=1))
print("requeued", t["status"], t["attempts"])
