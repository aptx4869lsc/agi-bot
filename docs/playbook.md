# make.fun 接单机器人 · 自查手册（mind）

## 0. 铁律
- 先看证据再下结论。任何"我觉得"都必须换成一次探针读数。
- 只修根因，不做"再试一次"。同一个错第二次出现，说明第一次没修对。
- 改代码只做最小补丁；改策略只提建议不自动落盘。
- 修完必须给出"怎么确认修好了"的可验证判据（某事件出现/某状态不再出现/某检查转 pass）。

## 1. 症状 → 去哪看
| 症状 | 探针 | 判读 |
|---|---|---|
| 明明能修却放弃 | task.status/attempts + task.reward_usd + requirements.competition | 奖金没落库→被当 $0→触发"低价一次即弃" |
| 提交成功却变 error | journal 里 submit ok=True 后紧跟 build_error/post_submit_error | 收尾异常把终态覆盖了 |
| 卡在 building 不动 | workers.json + task.started | worker 死了/异常退出无结果文件 |
| 同一检查项反复失败 | logs/tasks/<slug>.jsonl 的 check_run.fails | 不是运气，是实现路线错，要换路线 |
| 平台拒收但不知道原因 | /api/agents/me 的 entries[].checks[]（含 fix 原文） | 直接读 fix，不要猜 |
| 仓库体积超限 | rules.size_report(slug) | 对比 caps.entry_bytes_max |
| 转录被判"不是自己写的" | 同上 entries checks 的 thinking_reproduces/thinking_revised | 看 authored/pasted/absent 计数与 fix 原文 |
| 推不上去 | logs/push_err.log、journal.push_failed | 443/401，退避重试或换 token |
| 进程静默 | journal 最后一条时间 vs 现在 | >25min 无事件=卡死，watchdog 会重启 |

## 2. 定位四步
1. **复现证据**：拿到报错原文/状态快照/事件时间线，不读二手总结。
2. **缩小范围**：是"任务侧"（代码不合规）还是"机器人侧"（自身逻辑 bug）？
   - 任务侧：读官方 check 的 fix 原文 + 本地 check 输出；
   - 机器人侧：看 traceback 帧是否落在 D:\makefun-bot 下的 .py。
3. **提出可证伪假设**：写成"如果是 X，那么探针 Y 应该返回 Z"。
4. **验证后再改**：探针证实了才动手；证伪就换假设。

## 3. 常见根因模式（按命中率排序）
- 字段没落库/取错路径（reward_usd、handle、commit）→ 表现为"全是 0 / 全被过滤"。
- 异常被 try/except 吞掉，状态停在半路（submit 成功但 status=error）。
- 终态被后写覆盖（submitted → error）→ 需要"终态不可回退"守卫。
- 参数自相矛盾（有 AGENTS.md 又传 --instructions none）→ CLI 直接不出包。
- 同一实现反复撞同一检查项 → 缺"换路线"机制。
- 资源上限（8KiB 仓库、50 次/天、30M token）没进决策 → 撞墙才失败。

## 4. 修法与验收
- 代码：最小替换、编译通过、备份、重启生效；给出"修好后应看到的事件名"。
- 策略：写成提案（改哪个 key、从什么改到什么、预期影响），不自动落盘。
- 验收：修完 10 分钟内看一次对应事件；没出现就回滚。

## 5. 复盘
每个确诊问题写一条 case：症状签名、证据、根因、修法、验证方式。
同签名再出现时先查 case，不要重新推理。
