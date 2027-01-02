# 个股多空 · Long or short?

[查 MU](http://127.0.0.1:8765/?ask=MU#direction) · [查 SOXL](http://127.0.0.1:8765/?ask=SOXL#direction) · [查 SOXS](http://127.0.0.1:8765/?ask=SOXS#direction)

在看板顶部输入一个美股或 ETF 代码，也可以问「美光现在做多还是做空？」或「MU long or short?」。支持 BRK.B 和 NASDAQ:NVDA。中文公司名只覆盖部分常用股票，重名或查不到时请用代码。自选外的查询只会临时缓存在本机，不会挤掉自选股、加入定时扫描或改变仓位。只把代码发给行情源。

**先看标的方向，再看有没有入场条件。** 例如 SOXS 偏多对应半导体偏空。看空 SOXL 时可以对照 SOXS，SOXS 的条件要单独查询。两只 ETF 无需同时出现信号。反向产品追踪单日目标，多日收益会随路径变化。参见 [Direxion 半导体 ETF](https://www.direxion.com/product/daily-semiconductor-bull-bear-3x-etfs) 和 [ProShares SQQQ](https://www.proshares.com/our-etfs/leveraged-and-inverse/sqqq)。

## 如何判断

| 数据 | 面板显示 |
|---|---|
| 常规盘 | 最近两根完整 15 分钟线高低点均抬高，最新 5 分钟收盘和现价都在当日 VWAP 上方，标为偏多。均降低且在 VWAP 下方标为偏空。其余观望。开盘前半小时等完整结构。 |
| 等回踩或反抽 | 还需通过原有 v42 检查。前一交易日收盘和 EMA10 在 EMA21 同一侧，最近 15 分钟和 5 分钟线同向，5 分钟量至少为前五根均量的 1.2 倍，收线越过前三根高点或低点。有板块映射时还要核对相对 QQQ 的强弱。 |
| 回到观察区 | 价格回到突破或跌破关口与 VWAP 之间。触及或反穿 VWAP 撤销当前方向，下一根收线重新计算。显示的是当下条件，不追溯虚拟成交。 |
| 盘前、盘后、隔夜 | 只读相应时段的报价或实际成交样本。盘外相对最近常规收盘的绝对涨跌幅达到 0.5% 才标方向。若近 30 分钟反向，单独提示反弹或回落，不追价。 |
| 常规和盘外数据都休市 | 有同名周末永续合约时，用合约中间价相对自身前值的变化，沿用上述 0.5% 过滤。合约价不可当作股票价格、IBKR 报价或开盘预测。无合约覆盖时只显示标注日期的完整日线趋势。 |

0.5% 是便于阅读的过滤值，尚未做收益验证。近 30 分钟对照缺失时会注明。常规盘和盘外报价超过 120 秒、周末样本过期或行情源失败时暂停相应判断。服务只分析，不验证可借券、点差或实际成交。周末行情、新闻和估算价不会触发常规盘交易条件。原策略、现金单选、每日复盘和 Claude 推送独立运行。

## Local API

Use the same read-only endpoint as the dashboard for a conversation about one symbol. Quote the timestamp and distinguish the instrument from its underlying exposure. Check fresh news separately for event-driven questions.

- [GET /api/direction?symbol=MU](http://127.0.0.1:8765/api/direction?symbol=MU) returns one canonical ticker. The alternative query parameter is [q=MU long or short](http://127.0.0.1:8765/api/direction?q=MU+long+or+short). A malformed or multi-ticker request returns HTTP 400.
- Read **bias** for the instrument and **exposure** for paired index funds. **basis**, **asOf** and **tapeEnd** identify the source session and Unix timestamps in seconds. A **contract** or **daily** reading is observation only.
- Only **setup** indicates a current regular-session retest. It is null outside that session, on stale or incomplete data, or when the checks fail. **state** explains the result. **level** and **invalidation** apply only to this snapshot. **frame** carries both sides of the completed-bar analysis. A score is not a probability.
- The page checks every 15 seconds while visible, or every 30 seconds when closed. The underlying news service samples weekend quotes roughly every three minutes. Five-minute candles update only after closing. The mobile view uses the same Tailscale-protected service as the watchlist.
