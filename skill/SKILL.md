---
name: amazon-seller-api
description: 通过亚马逊官方店铺接口（SP-API）查用户自己店铺的真实数据：FBA 库存、销量和销售额、流量和转化、Listing 清单、退货、结算、费用、商品目录。只读，改不了店铺。用户说“查一下库存/销量/流量/退货/结算”“拉业务报告”“店铺接口体检”时使用。不用于：改 Listing、改价、建货件、拉广告报表。
---

# 亚马逊店铺接口（只读）

在这个仓库的根目录里运行。第一次用先跑“体检”。

```bash
python3 sp.py 体检 --谁 claude
```

## 查什么用什么

| 想知道 | 命令 |
|---|---|
| 能不能用、开通了哪些站点 | `体检` |
| FBA 库存 | `库存` |
| 订单数、件数、销售额 | `销量 --天 30 --按 周`，单个加 `--asin B0…` 或 `--sku …` |
| 全部 Listing | `商品表` |
| 流量、转化率、购买按钮占比 | `报表 GET_SALES_AND_TRAFFIC_REPORT --天 30 --选项 asinGranularity=CHILD --选项 dateGranularity=DAY` |
| 买家搜什么词看到、点了、买了（只限自家品牌，按整周） | `搜索词 --asin B0…`，再往前一周加 `--周 2` |
| 任何 ASIN 的现价 | `查 /products/pricing/v0/competitivePrice MarketplaceId=@ ItemType=Asin Asins=B0…` |
| 按关键词搜商品 | `查 /catalog/2022-04-01/items marketplaceIds=@ "keywords=…" includedData=summaries,salesRanks pageSize=20` |
| 每个 SKU 的 FBA 费用 | `报表 GET_FBA_ESTIMATED_FBA_FEES_TXT_DATA --天 30` |
| 退货和原因 | `报表 GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA --天 60` |
| 库龄、滞销 | `报表 GET_FBA_INVENTORY_PLANNING_DATA` |
| 账户状况 | `报表 GET_V2_SELLER_PERFORMANCE_REPORT` |
| 别的只读接口 | `查 <路径> 名字=值 …`，`@` 会换成站点编号 |

共用选项：`--店`（有好几个店时必写，没说是哪个店就问用户）、`--站点 US`、`--谁 <你的名字>`。

## 规矩

1. **只读。** 工具拦住了会改店铺的调用，不要绕过它自己写代码调。
2. **钥匙不看、不打印、不复制。** 不要自己跑取钥匙的命令，也不要让用户把钥匙发过来。报“没找到钥匙”，先申请在沙箱外运行。
3. **不取买家个人信息。**
4. **数据只给用户在申请表里写过的几家看。** 不要放进会公开的文件夹。`local/` 已经在 `.gitignore` 里。
5. 报“太频繁”（429）就停几分钟，别连着重试。
6. 报表类型不确定时查官方清单，不要猜。报表超过 7 分钟没好，会给一个编号，过会儿跑 `取报表 <编号>`。

完整结果在 `local/数据/`，屏幕只打摘要。要细看就读文件，不要重复查。
