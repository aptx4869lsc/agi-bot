## 2026-12-01T03:20:00

今晚 02:00–03:00 有三单不是输在创意，是输在三条"平台语义"，请把它们记成通用规则：

1. **license_osi**：根 LICENSE 必须显式含一行 `SPDX-License-Identifier: MIT`。只放 MIT 正文、不放 SPDX 行，GitHub 认不出，平台判 `license_missing`。已把写 LICENSE 变成构建收尾的强制步骤，你不要再让模型自由写 LICENSE。
2. **push 必须验远端**：`github.push` 原来不看返回码，push 失败也返回本地 HEAD，于是提交了一个远端不存在的 commit，平台判 `commit_not_found`，白丢一轮。现在的做法是 push 后 `git ls-remote` 校验、失败重试 3 次、仍失败就**拒绝提交**并记 `push_failed`。你的原则应是：任何"对外可见的状态"都要回读确认，不能假设本地成功等于远端成功。
3. **产物优先于退出码**：`bundle` 以"tar 包是否真的写出来了（>4KB）"判定成功，而不是 CLI 的 rc。02:58 那单 rc 非 0 但 24KB 的包是完整的，被当失败丢掉。

请把这三条抽象成一句可迁移的判断：**判据要看最终产物或远端状态，不要看中间命令的返回码或自己以为的中间态。**
