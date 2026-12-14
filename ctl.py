import io, json, pathlib
p = pathlib.Path(r"state") / "control.json"
p.write_text(json.dumps({"tasks": {"tiny-spreadsheet-01-run-20261201": {
    "status": "needs_repair", "attempts": 0, "gh_tries": 0,
    "epoch": "", "force_rebuild": True,
    "last": "kit 等级 92 重做：清缓存、强制重建"}}}, ensure_ascii=False), encoding="utf-8")
print("control written")
