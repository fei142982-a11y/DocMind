# 订单与支付分布式事务对账指南

## 1. 订单状态机与严格流转矩阵

星云电商交易中台的订单状态流转采用严格有限状态机校验，禁止跨态非法跳转（例如由 `CREATED` 直接跳至 `SHIPPED`）：

| 当前状态 | 允许流转目标状态 | 触发事件 | 关键不变量与并发锁 |
| :--- | :--- | :--- | :--- |
| `CREATED` | `PAYING` / `CLOSED` | 用户发起支付 / 15 分钟超时关单 | 乐观锁 `version` + 库存预占凭证 |
| `PAYING` | `PAID` / `CLOSED` | 第三方支付回调成功 / 支付失败关闭 | 幂等唯一键 `uk_order_pay_req` 防重复扣款 |
| `PAID` | `SHIPPED` / `REFUNDING` | 仓库出库回传 / 发货前用户取消 | 扣减真实库存，写审计流水 |
| `SHIPPED` | `COMPLETED` / `REFUNDING` | 确认收货或 7 天自动完成 / 售后申请 | 物流单号不可为空 |
| `REFUNDING` | `REFUNDED` / `PAID` | 渠道退款成功 / 售后审核驳回 | 累计退款金额严禁大于实付金额 |

## 2. 支付回调幂等设计与防重放

第三方支付渠道（微信支付 / 支付宝）存在至少一次投递（At-Least-Once）语义，同一笔支付成功通知可能在网络抖动时并发到达多次。

服务侧必须实施「Redis 短期防重锁 + 数据库唯一约束」双保险幂等：
1. 支付请求生成全局唯一 `Idempotency-Key`（格式 `pay:{order_id}:{attempt_no}`），并在支付流水表建立唯一索引 `uk_order_pay_req(order_id, channel_trade_no)`。
2. 回调处理入口使用数据库行级锁 `SELECT ... FOR UPDATE` 锁定订单记录，若订单状态已为 `PAID` 直接返回 `200 SUCCESS` 幂等应答，严禁重复发券或重复扣减库存。

```sql
-- 支付回调核心幂等事务模板
BEGIN;
SELECT status, total_amount
FROM orders
WHERE order_id = $1
FOR UPDATE;

-- 若已支付直接跳过，避免重复记账
INSERT INTO payment_ledger (order_id, channel_trade_no, paid_amount, paid_at)
VALUES ($1, $2, $3, NOW())
ON CONFLICT (order_id, channel_trade_no) DO NOTHING;

UPDATE orders
SET status = 'PAID', updated_at = NOW()
WHERE order_id = $1 AND status IN ('CREATED', 'PAYING');
COMMIT;
```

## 3. T+1 自动对账与差异补偿机制

每日凌晨 `02:30` 对账调度任务自动拉取各支付渠道前一日全量清算对账单，与本地 `payment_ledger` 执行逐笔核对：
- **`LONG_CHANNEL`（渠道长款：渠道已扣款、本地未入账）**：系统自动向渠道二次查单核实，确认成功后触发异步补单流程将订单推进至 `PAID`；若订单已超时关闭则自动发起原路退款。
- **`SHORT_CHANNEL`（渠道短款：本地已入账、渠道无记录）**：立即冻结该笔订单发货与提现权限，并派发 P1 资损排查单。
- **`AMOUNT_MISMATCH`（金额不符）**：全部进入挂账队列并阻断自动结算。

审批红线：单笔自动补偿金额 `< 5000 元` 可由对账系统按规则自动修复并邮件日报备案；单笔或当日累计差异 `≥ 5000 元` 必须冻结自动补偿，经**交易研发负责人 + 财务主管双签审批**后方可执行人工调账。
