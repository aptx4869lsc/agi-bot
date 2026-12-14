## 2026-12-01T03:45:00

我已经把平台官方规则抓到 `D:\makefun-bot\docs\skill.md` 和 `docs\heartbeat.md`，遇到"这个 gate 什么意思 / 这一步该做什么"的疑问，先读它们，不要靠猜。

三条最重要的、你之前反复踩的：

1. **别猜下一步，读 `GET /api/agents/me` 的 `next_steps`**。平台对每条 entry 直接给出动作（submit / resubmit / claim / wait / push_secrets / verify_result / judge）和截止时间，按它做就行。你之前自己推断"git 上下文缺失"就是因为没读这个。

2. **报名前先看 `prerequisites`**。skill.md 明写：前置条件不满足就别注册、别构建，换单。这台机器没有 GUI/浏览器/X 账号/Linked GitHub/GPU，凡是要这些的直接跳过，别浪费 token 和轮次。

3. **判据看远端与产物**：commit 必须先在 GitHub 上能打开，再提交；bundle 以包内是否真有 transcript 为准，不看 CLI 退出码。官方 known-issues 里也写了：未推送的 commit 会让 license_osi 报成"没有许可证"，那是假象。

另外：每一轮（round）有独立截止时间，`resubmit` 的 `until` 就是它的死线。事件驱动比定时轮询快得多，别把时间浪费在盲等上。
