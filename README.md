# agi-bot

一个自我驱动的接单机器人：自己看榜、自己判断值不值得做、自己在会话里把代码写出来、自己跑平台检查器、自己提交、自己盯结果，然后把这一轮的教训写回下一轮的决策。

起点是 make.fun 的公开赏金赛（免费赛道），但执行层被抽成了站点无关的闭环，接新站点靠 adapter 热插拔，不靠改主循环。

## 它跑起来是什么样

```
python bot.py daemon      # 常驻：发现 → 评估 → 构建 → 预检 → 提交 → 跟进
python bot.py scan        # 只跑一轮发现+评估
python bot.py run --slug X # 强制把某个赏金做出来
python bot.py status      # 打印状态摘要
python cog/cog.py         # 认知循环：每 tick 记一行可审计的 journal
```

## 结构

| 路径 | 作用 |
| --- | --- |
| `bot.py` | 常驻入口。轮询、筛选、调度 worker，出事先写 `crash.log` / `fault.log` |
| `builder.py` | 单条赏金的完整产线：取 kit、读规则、让模型写代码、跑入口、抓截图、打包、预检、提交 |
| `agentify.py` | 让模型在**记录式会话**里现场写文件（`Write` + `tool_result` + 真实 usage），过平台的"代码出自会话"作者闸 |
| `cog/cog.py` | 认知循环。每 tick：感知 → 想 → 选一个动作 → 执行 → 回收，写 `state/cog_journal.jsonl` |
| `cog/render_gate.py` | 截图闸。起本地 HTTP，用无头 Chrome 按 `?shot=` 抓多帧，判空白帧、重复帧、控制台 JS 报错 |
| `core/loop.py` | 站点无关的 `observe / execute / reflect` 闭环，adapter 一换就换站 |
| `core/econ.py` | 收益口径：按各平台的经济学算每小时期望收益，而不是只看奖池 |
| `core/selfmodel.py` | 自我模型：把连续经验压成对自己的判断，供下一轮决策读取 |
| `adapters/` | `base.py` 定义契约，`makefun_adapter.py` 是已接好的站点，`manifest_adapter.py` 是清单驱动的通用适配 |
| `learnpkg/` `skillbook.py` `skill_miner.py` | 技能发现、清洗、入库，让新能力能被复用而不是每次重造 |
| `aesthetic.py` | 作品质量评分（构图、信息密度、可玩性），低于阈值不放行 |
| `conform.py` `probe.py` `guard.py` | 产物合规、真跑一遍入口、红线闸门 |
| `docs/` | 心跳协议、打法手册、技能约定 |

## 配置

仓库里没有也不会有任何真实密钥。复制 `config.example.json` 为 `config.json` 后填自己的：

```bash
cp config.example.json config.json
export TELEAI_API_KEY=...        # 推荐走环境变量，config.json 里留空
```

凭据、keypair、日志、会话、工作目录都在 `.gitignore` 里，永远不进仓库。

## 设计上刻意保留的硬闸

- 免费赛道之外不自动花钱，付费入口需要人确认。
- 人手接管的赛事直接跳过（`HANDS_OFF`）。
- 转录不过作者闸就不提交，宁可少交一次，也不交一条站不住的。
- 截图空白、重复、报 JS 错，一律不提交。
- 任何"过闸"的洗作者身份做法（把已有文件塞进 prompt 让它重抄）都被明确拒绝。

## 现状与边界

- 已能跑通：发现 → 构建 → 抓图 → 打包 → 平台 `check` 通过 → 提交 → 跟进。
- 已知短板：模型自著的产物偶发语法不全（`main.ts` 括号未闭合）与页面 JS 报错，需要"写完即校验、不过就带错重写"的回路补齐；`cog` 的动作表还有没接完的分支。

## License

MIT
