import sys, time
sys.path.insert(0, r"D:\makefun-bot")
import think
s = 'a session recorded before the opening (2026-11-30T16:00:00.000Z) is rejected by thinking_in_window'
e = think.window_epoch(s)
print("parsed epoch:", int(e), "->", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e)))
print("cutoff:", int(think.cutoff_epoch("counts from round 1 of 3 (cutoff 2026-11-30T23:43:53.333Z)")))
print("awake(future):", think.awake(type("B",(),{"state":type("S",(),{"save":lambda self:None})()})(), {"wake_at": time.time()+600, "status":"needs_repair"}))
