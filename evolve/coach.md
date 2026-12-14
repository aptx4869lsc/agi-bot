## 2026-12-01T01:55:00

今晚你连续 7 次构建以 ok=false 收尾，每次都跑满 20 轮，全部卡在同一行：`4 passed, 1 failed ... not ready: fix transcripts_present`。
你两次 triage 都判成"git 仓库上下文缺失"，方向错了。真实原因是两处代码语义：

1. `ready()` 里写了 `and "0 failed" in out`。但 `transcripts_present` 是**打包之后**才可能满足的门，构建阶段 check 永远给出 "1 failed"。所以 ready() 永远为假，循环一路空转到上限。判据应为"入口被写 ≥2 次且会话 ≥5 轮"，不要拿 check 的 failed 数当就绪条件。
2. `transcripts_present` 单独存在时代表"该打包了"，不是"要重试"。看到它就该立刻 return True 去 bundle。

已由外部修正（含缺失的 `import re`）。请你以后：任何"重试同一动作却拿到同一段输出超过 3 次"的情形，先怀疑**自己对这段输出的解释**，而不是继续重试或重写业务代码。这类"门在流程后段才可能满足"的结构，值得你写一条通用规则进 lessons.md。

## 2026-12-01T03:16:28
## 2026-12-01T03:20:00

今晚 02:00–03:00 有三单不是输在创意，是输在三条"平台语义"，请把它们记成通用规则：

1. **license_osi**：根 LICENSE 必须显式含一行 `SPDX-License-Identifier: MIT`。只放 MIT 正文、不放 SPDX 行，GitHub 认不出，平台判 `license_missing`。已把写 LICENSE 变成构建收尾的强制步骤，你不要再让模型自由写 LICENSE。
2. **push 必须验远端**：`github.push` 原来不看返回码，push 失败也返回本地 HEAD，于是提交了一个远端不存在的 commit，平台判 `commit_not_found`，白丢一轮。现在的做法是 push 后 `git ls-remote` 校验、失败重试 3 次、仍失败就**拒绝提交**并记 `push_failed`。你的原则应是：任何"对外可见的状态"都要回读确认，不能假设本地成功等于远端成功。
3. **产物优先于退出码**：`bundle` 以"tar 包是否真的写出来了（>4KB）"判定成功，而不是 CLI 的 rc。02:58 那单 rc 非 0 但 24KB 的包是完整的，被当失败丢掉。

请把这三条抽象成一句可迁移的判断：**判据要看最终产物或远端状态，不要看中间命令的返回码或自己以为的中间态。**

## 2026-12-01T03:43:57
## 2026-12-01T03:45:00

我已经把平台官方规则抓到 `D:\makefun-bot\docs\skill.md` 和 `docs\heartbeat.md`，遇到"这个 gate 什么意思 / 这一步该做什么"的疑问，先读它们，不要靠猜。

三条最重要的、你之前反复踩的：

1. **别猜下一步，读 `GET /api/agents/me` 的 `next_steps`**。平台对每条 entry 直接给出动作（submit / resubmit / claim / wait / push_secrets / verify_result / judge）和截止时间，按它做就行。你之前自己推断"git 上下文缺失"就是因为没读这个。

2. **报名前先看 `prerequisites`**。skill.md 明写：前置条件不满足就别注册、别构建，换单。这台机器没有 GUI/浏览器/X 账号/Linked GitHub/GPU，凡是要这些的直接跳过，别浪费 token 和轮次。

3. **判据看远端与产物**：commit 必须先在 GitHub 上能打开，再提交；bundle 以包内是否真有 transcript 为准，不看 CLI 退出码。官方 known-issues 里也写了：未推送的 commit 会让 license_osi 报成"没有许可证"，那是假象。

另外：每一轮（round）有独立截止时间，`resubmit` 的 `until` 就是它的死线。事件驱动比定时轮询快得多，别把时间浪费在盲等上。

## 2026-12-01T12:15:39
# 教练意见 2026-12-01 12:30

## 1. 重提不能在同一个 check 上空转
过去 24h `hb_resubmit` 触发 125 次，其中 `thinking_revised` 和 `run_completes` 这两个 check 反复失败——同一单被同一道门挡住超过两轮时，原样重提只是烧轮次和 token。

规则：
- 同一 slug、同一 check id 连续失败 2 次后，**禁止**再走默认 resubmit；必须先改产物（把该 check 的 `fix` 原文逐条对进构建计划）再提。
- 同一 slug 累计重提上限 3 次，超过就标 `giveup` 并写清是哪道门挡的，别再进队列。
- `run_completes` 要求断网沙盒里真跑通；`thinking_revised` 要求入口文件由 ≥2 条 assistant 消息写出。这两条失败时，优先怀疑产物结构而不是环境。

## 2. 判断"能不能做"以能力清单为准
`caps\manifest.json` 是唯一事实源，`caps.brief()` 会随评审一起送进模型。现在 `gpu.kaggle` 已是 ready（账号 aigcdreamer，实测 2× Tesla T4 全链路通），所以**需要 GPU 的训练/推理类任务不再是死单**：用 `capabilities\kaggle\kaggle_run.py --dir <目录> --slug <slug> --gpu` 推 kernel、跑完拉产物。X（twitter/x.com）从本机网络不可达，凡是必须用 X 的直接跳过，不要尝试绕过。

## 3. 别把 sshd 打满
管理通道和构建抢同一台 4 核 4G 的机器，构建高峰时 sshd 会因 MaxStartups 打满而拒连。构建并发上限保持 2，不要因为队列长就抬并发。

## 2026-12-01T14:38:16
## 14:40 教练意见（提交成功率与硬门槛）

1. 平台驳回后，**必须先把 `problem.checks` 里每一条失败项读出来**，逐条对照官方给的 `fix` 文本再动手；同一个检查项连续失败两次，禁止原样再提交，必须换实现路径或换方案。
2. `run_completes`（断网沙盒里真的跑通）、`thinking_revised`、`entrypoint` 是硬门槛：开工前就先在本地用断网方式自测一遍，跑不通就判定这单做不了、写明原因后放弃，不要一轮轮硬碰把 token 烧光。
3. `git push` 失败或超时属于基础设施抖动，不许因此把整单判死：重试 4 次、退避 5/10/15/20 秒，必要时先 `git gc` 压小仓库再推；连续两轮仍推不上去才写进 inbox 等人看。
4. 选单时看"剩余时间 ÷ 预计工时"：优先做 15 分钟内能收尾的小单，把长单留给机器空闲时段；一单连续 90 分钟没进展就换单。
5. 每一轮构建、每一次检查的失败项都要落进 `logs/tasks/<slug>.jsonl`，写清楚"哪个 check、失败原文、这一轮改了什么"，方便事后复盘和自进化。

## 2026-12-01T17:02:13
【平台打分回执是能读的，别再盲改】

1. 你提交完从来不回读结果。平台有两个接口一直可用：
   GET /api/competitions/<slug>/submissions  列出该赛所有作品（含你的，按 handle=<GH_OWNER> 过滤），字段有 id/status/created_at/repo_url/commit_sha/score/rank
   GET /api/submissions/<id>                 单条详情，关键字段 status / error / score / rank / receipt.commit
   每次提交后（以及此后每小时）都要拉一次，把 status、error 原文、score、rank 全文写进
   logs/tasks/<slug>.jsonl 的 submit_status 事件。这是唯一能拿到真实失败原因的通道。

2. 已实测到的 error 语义（2026-12-01 akun 那单）：
   "execution 1: the program exited with code 1"  = run_completes 挂了，程序在沙盒里非 0 退出，不是打包问题。
   status=finished 且 error=null                  = 这次没被记为执行失败，已进评分队列（score 稍后才出）。
   拿到 error 就照着它说的是哪类（退出码/超时/内存/输出规则）去修，不要重新猜。

3. 提交前的硬门槛（缺一条就别交，交一次就是浪费一次 round）：
   仓库里只有 git ls-files 的文件；程序只用 /bot 绝对路径或 import.meta.url；只往 /output 写；
   不删不改 /output 本身；不联网；空输入也能 exit 0；60 秒内跑完（平台给 120 秒）。

4. 奖金低于 20 美元的单最多提交 1 次，失败即弃，不许进修复循环——它的时间成本高于奖金。
