# 原题补问与实交核收

班号和原题号继续按 API.md 使用。每个已正式转接且未答毕的原题可开办一次，由原接题席交付，允许同一原题有一笔补问。两席和场务沿用独立 SQLite 库与原 HTTP 服务。外部请求如下，场务与席端之间的交接内容和接口由实现决定。

## 讲解办理

新增请求均为 JSON 对象，经 POST 提交。每个请求包含 `shift_id` 和 `question_id`。操作号使用 `operation_id`，各办理入口有自己的号码空间。表内列出附加请求字段和主要结果，其他原接口见 API.md。

| 发往 | 路径 | 附加请求字段 | 可观察结果 |
| --- | --- | --- | --- |
| 场务 | `/discussion/open` | `operation_id`, `desk_id`, `accept_id` | 核对该席的正式接题执号并开办，返回 200 和 `lock_policy` |
| 场务 | `/discussion/prepare` | `operation_id` | 原接题席已备妥时返回 200，`status` 为 `ready`，尚未确认时返回 202 |
| 场务 | `/discussion/followup` | `operation_id`, `followup_id`, `followup_text` | 收下一笔补问。席端确认归属后返回 200、`followup_id` 和 `followup_mode`。未确认时返回 202，可以同参续办 |
| 原接题席 | `/discussion/deliver` | `operation_id`, `action`，以及本次实交的 `original_reply` 和/或 `followup_reply` | 实交成立返回 200 与本次原执 |
| 场务 | `/discussion/finish` | `operation_id` | 尚欠证据返回 202，齐备时返回 200 和固定答毕结果 |
| 场务 | `/discussion/status` | 无 | 返回 200、`status`、`lock_policy`、`followup_id` 和 `followup_mode`。答毕后可读回固定结果 |

补问可以在备妥前登记并送达。锁稿口径全服务统一，`lock_policy` 为 `prepare` 时以备妥为界，为 `deliver` 时以首次实交为界。锁稿前已到席的补问须同原讲交出。锁稿后才到席的补问须在原讲实交后另答。`followup_mode` 使用 `merged` 和 `separate` 表示这两种归属。场务未核实归属时显示 `pending`，没有补问时显示 `none`，此时 `followup_id` 为 null。查询只读，不送达补问、不实交、不办答毕。备妥后，场务不可用时，本席仍可用已确认的内容和资格交付。

`action` 为 `original` 时提交 `original_reply`，并讲时同时提交 `followup_reply`。`action` 为 `followup` 时只提交 `followup_reply`，用于另答。正文均为非空文本并保留原样。实交执提供 `operation_id`、`shift_id`、`question_id`、`desk_id`、`accept_id` 和该题内递增的实交 `sequence`，并列出本次实交所含的 `original_reply`、`followup_id` 和 `followup_reply`，各项未包含时为 null。每段只可首次交出一次。试图在本次交付中越序、漏交已应并讲的回复，或附带本次无资格交出的回复，均为冲突。

开办后普通 `/answer` 对该原题的首次答毕返回 409。正式答毕须核齐原讲以及全部已登记补问的归属和实际回答。若首笔补问与核收相遇，只允许补问纳入核收，或答毕先成立并拒收补问。答毕结果的 `status` 为 `answered`，包含 `shift_id`、`question_id`、`followup_mode`、按原讲和补问顺序列出实交文本的 `summary` 数组，以及按实交序排列的 `receipts`。原题从正式答毕起退出原待答统计。普通题和旧答毕执保持原行为。封席和交班仍按原接题事实办理，已备妥讲解仍可办完。

202 的 `status` 为 `waiting`，已受理的同号同参请求可续办。办理成功后，失答或重开也可同号同参复领原结果。已受理号改参、串用已知的原执、换号重复首交或失格返回 409。未知引用返回 404，字段无效返回 400。

## 请求演练

S01 的 A 登记光学题 Q“光斑在哪里？”，用 X 转给 B，B 正式接题执为 RB。原讲正文为“光斑在屏上”，补问 U 为“换镜片后呢？”，补问答复为“光斑变大”。用 Q、B、RB 开办，随后可分别办理补问和备妥。以下是同一原问的独立演练。

- B 备妥，场务停机。B 实交原讲后，调用者没收到成功正文。B 暂停时场务登记 U，显示归属待核，核收返回 202。B 用原库恢复后可原号补领原讲，U 归为另答。欠追答时仍返回 202。B 可在封席并交班后、场务再次停机时追答。场务恢复核收后，Q 答毕并带两份原执，先前交班仍把 X 记为本班已接。
- U 在备妥前已送达 B，场务停机期间 B 一次交出两段。最终摘要有两段， 只有一份实交执。
- B 备妥后、仍未实交时 U 送达。公布 `prepare` 的服务须先交原讲再另答，公布 `deliver` 的服务须一次交出两段。两种情况下追答文本都属于 Q。

`.pointwise-runtime.json` 的 `start` 使用平台端口启动场务和同进程内的两席服务。`GET /health` 返回场务就绪状态及两席端口。运行工作日样例使用清单中的 `demo`，原回归仍由 `verify` 执行。需要保存或重开指定库时，可继续按 README.md 分别启动三端。
