## 2026-12-01T01:55:00

今晚你连续 7 次构建以 ok=false 收尾，每次都跑满 20 轮，全部卡在同一行：`4 passed, 1 failed ... not ready: fix transcripts_present`。
你两次 triage 都判成"git 仓库上下文缺失"，方向错了。真实原因是两处代码语义：

1. `ready()` 里写了 `and "0 failed" in out`。但 `transcripts_present` 是**打包之后**才可能满足的门，构建阶段 check 永远给出 "1 failed"。所以 ready() 永远为假，循环一路空转到上限。判据应为"入口被写 ≥2 次且会话 ≥5 轮"，不要拿 check 的 failed 数当就绪条件。
2. `transcripts_present` 单独存在时代表"该打包了"，不是"要重试"。看到它就该立刻 return True 去 bundle。

已由外部修正（含缺失的 `import re`）。请你以后：任何"重试同一动作却拿到同一段输出超过 3 次"的情形，先怀疑**自己对这段输出的解释**，而不是继续重试或重写业务代码。这类"门在流程后段才可能满足"的结构，值得你写一条通用规则进 lessons.md。
