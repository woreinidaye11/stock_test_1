# Martin Luk 的多空交易与复盘笔记

[v68 首小时六种多空形态](luk-opening.md) 已接入观察区，独立验证截图中的止损、选股和分批退出规则。下文整理的其他方法继续作为研究资料。

2027-01-01 整理 · [50 场直播的 144 个时间点](martin-luk-streams.csv) · [冠军赛数据和本项目原回测](martin-luk.md) · [看板筛选与费用](cash-pick.md)

**最值得学的地方是用市场环境和关键价位缩小风险，再看价格是否按预想行动。** 他能容忍多次小亏，靠少数走远的交易获取收益。我们选择「胜率和平均收益同时领先」属于另一项账户筛选实验，不能据此推断他本人会选哪只股票。

## 证据范围

- 直播入口为 [Martin 的 YouTube 频道](https://www.youtube.com/@martinlukkt/streams)，个人文字入口为 [@martinlukkt](https://x.com/martinlukkt)。CSV 从[社区整理的直播问答](https://martinluk.com/qa/)提取日期、分类和原视频定位，覆盖 2025-12-15 至 2026-11-30。每一行可以跳回当时的图表与上下文。社区站[声明由粉丝运营](https://martinluk.com/)，回答有编辑。本文根据公开片段索引、可读问答、访谈说明和文章交叉整理。没有逐分钟看完所有视频，也没有获取私密、删除或付费内容。
- [主办方历史榜单](https://financial-competitions.com/previousstandings)列出 2025 年股票组年度 +969.8%。[计分规则](https://financial-competitions.com/rules)和[按月份整理的累计值](martin-luk-usic.csv)可核对期间。累计收益、季度区间收益、单笔收益与胜率分别计算。视频标题中的业绩数字会变化，不能直接用于回测。
- [Market Wizard Study](https://marketwizardstudy.com/martin-luk)本次访问展示 118 场公开直播、603 笔整理交易。[整理方法](https://marketwizardstudy.com/studies/methodology)涉及直播外交易估算。这是另一套样本，与 CSV 有重叠，不相加，不当作券商逐笔成交。

## 从早期突破到双向回踩

| 阅读或观看顺序 | 具体看什么 | 放进自己的复盘时要记录什么 |
|---|---|---|
| [早期访谈 36:00](https://www.youtube.com/watch?v=lS9zbnLi1Gg&t=2160s)，[40:45](https://www.youtube.com/watch?v=lS9zbnLi1Gg&t=2445s) | 窄幅整理、内包日、开盘区间和前高，强势兑现与跟踪止盈 | 突破前波动是否收紧，突破瞬间到失效点有多远 |
| [次年访谈 13:05](https://www.youtube.com/watch?v=VKNEJA5r8zw&t=785s)，[J Law 粤语对谈](https://www.youtube.com/watch?v=xVXB5AIg9dk) | 突破常失败时，把寻找位置提前到强股第一轮回踩。用相对强弱、行业、波动和 AVWAP 缩小名单 | 回踩次数、行业和指数是否共振、预先标出的支撑有没有反应 |
| [DELL 43:40](https://www.youtube.com/watch?v=-XRflzsd2H0&t=2620s)，[均线汇合 59:06](https://www.youtube.com/watch?v=-XRflzsd2H0&t=3546s)，[Corning 1:09:50](https://www.youtube.com/watch?v=-XRflzsd2H0&t=4190s) | 比较首次突破、假突破与回踩后收回。多种支撑落在相近区域时，更容易定义失败 | 区域宽度、第一次收回时间、买价离低点的距离、没成交的限价 |
| [7 月半导体 1:28:17](https://www.youtube.com/watch?v=-XRflzsd2H0&t=5297s)，[SK 海力士 1:40:47](https://www.youtube.com/watch?v=-XRflzsd2H0&t=6047s)，[SNDK 1:51:15](https://www.youtube.com/watch?v=-XRflzsd2H0&t=6675s) | 原领涨股走坏、板块同跌、冲高后收回突破位。注意周线下方是否很快遇到支撑 | 当时哪些同板块股票已经先走弱，反弹高点能否继续抬高 |
| [SOXS 2:18:22](https://www.youtube.com/watch?v=-XRflzsd2H0&t=8302s)，[SOXL 2:30:57](https://www.youtube.com/watch?v=-XRflzsd2H0&t=9057s) | 同一板块的不同阶段可以表达相反方向。顺势空头和超跌反弹的预期持有期不同 | 正向标的触发条件、实际交易工具报价、两者止损偏差、首次反弹目标 |
| [金银加速见顶](https://www.youtube.com/watch?v=BI7GKA_sQEk)，[13:03](https://www.youtube.com/watch?v=-XRflzsd2H0&t=783s)，[22:35](https://www.youtube.com/watch?v=-XRflzsd2H0&t=1355s) | 加速远离周线均线、反复跳空后出现低周期转弱。连续跳空和极端距离只描述该案例 | 冲顶前有无长时间加速，开盘后冲高失败还是正常整理，是否已经离支撑过近 |

## 每场先判断环境，再分四种交易

**盘前筛选。** 用周线看大级别方向和最近阻力，日线看 9、21、50 等均线的斜率与相互位置。先找成交活跃、强于指数与同业的股票。若指数反弹而原领涨股仍频繁失败，降低对突破延续的预期。[流动性与选股](https://www.youtube.com/watch?v=603RKPXwd3Y&t=7674s) · [观察名单分组](https://www.youtube.com/watch?v=ufN4u_ncWZg&t=8690s) · [市场健康度](https://www.youtube.com/watch?v=lS9zbnLi1Gg&t=5722s)

1. **强股顺势回踩。** 启动后第一次有序回落，检查上升均线、前高、缺口边缘和锚定均价是否接近。先定锚，财报日、重要跳空、波段高低点和上市日都有可能。锚越多越容易事后找理由，记录当时实际使用的锚点及依据。[支撑汇合](https://www.youtube.com/watch?v=NhlSoNsb5vg&t=6493s) · [如何选锚](https://www.youtube.com/watch?v=enPWrvGoE60&t=8780s)
2. **弱股反弹失败。** 市场走弱、均线下斜、高点不断降低，反弹到旧支撑或下降均线附近受阻才有案例可比。跌了一大段再追空，容易正好撞上反抽。首次强力反弹直接冲向 21 日线时，他也有先等整理的例子。[下移高点案例](https://www.youtube.com/watch?v=cu2qxjXIfPc&t=4118s) · [为什么不在第一次反弹就空黄金](https://www.youtube.com/watch?v=NUT6d6Hvbmw&t=2009s)
3. **急跌后的逆势反弹。** 急跌只将股票放进观察区。关注重要支撑附近的下探收复、同板块相对强弱和上方可用空间。11 月 30 日的 SOXL、SNDK 案例把行业 ETF、此前低点和上方均线一起考虑，反弹到阻力附近就考虑减仓。[CRWD 下探收回](https://www.youtube.com/watch?v=NUT6d6Hvbmw&t=2181s) · [SOXL 与 SNDK 的退出](https://www.youtube.com/watch?v=QGPxe8TH27Y&t=4098s)
4. **急涨加速后的反转。** 先区分新趋势刚突破与一段大涨后的最后冲刺。只有前期走势、跳空、离均线距离和当日转弱相互印证时，才进入见顶研究。涨幅榜第二、成交量放大、单根红 K 都不能单独证明反转。[加速与量价](https://www.youtube.com/watch?v=lS9zbnLi1Gg&t=4593s) · [金银案例](https://www.youtube.com/watch?v=-XRflzsd2H0&t=431s)

## 入场、止损和止盈

| 决策点 | 公开材料支持的做法 | 在 Kantu 怎么验证 |
|---|---|---|
| 何时入场 | 可用低周期反转，也可等回测。错过第一笔后的再次尝试独立计算。[9 月 16 日重入](https://www.youtube.com/watch?v=qAbZe_GD42w&t=5605s) | 日线定位，15 分钟看结构，5 分钟确认，再比较 1 分钟触发与回踩限价。这个固定顺序是本项目实验，未声称他每次都按此顺序 |
| 初始风险 | 先确定哪一处破坏意味着判断失效。仓位大小和止损宽度共同决定账户风险。极窄的距离会受到滑点影响。[10 月 22 日](https://www.youtube.com/watch?v=9pHwI23h-aI&t=5667s) | 1R 是计划入场价与初始止损价之差乘股数。把跳空穿价、费用、再入场成本逐笔记到实际结果，不把 1R 当亏损上限 |
| 杠杆工具 | 可以依据正向标的判断方向，保护价看实际交易工具本身，两者可能不同步。[11 月 3 日](https://www.youtube.com/watch?v=enPWrvGoE60&t=6168s) | SMH 作为行业参考，SOXS 用自身成交价。严禁以 SOXL 涨跌简单取负推算 SOXS 收益 |
| 浮盈管理 | 过度延伸时可以先兑现部分。提前推到保本可能被正常回踩洗出，并无每次到 2R 都卖一半的通用规则。[6 月 10 日](https://www.youtube.com/watch?v=E24lil89pj8&t=2028s) · [11 月 2 日](https://www.youtube.com/watch?v=CTHrTYHqZTw&t=5927s) | 对照分批、均线退出、原规则，比较让出的上涨和减少的回撤 |
| 空头与逆势单 | 空头遇快速下跌、跳空或周线支撑时常更快兑现，对冲动性反抽保持警惕。[11 月 3 日](https://www.youtube.com/watch?v=enPWrvGoE60&t=8977s) · [周线支撑](https://www.youtube.com/watch?v=CTHrTYHqZTw&t=3168s) | 记录急跌时的最大浮盈和回补延迟。反向 ETF 多日收益受每日重置影响 |
| 连亏处理 | 他谈过回撤后缩小风险、分阶段恢复，也谈过暂时离开市场。[5 月 8 日](https://www.youtube.com/watch?v=HbBRhvwW6tM&t=6414s) · [5 月 26 日](https://www.youtube.com/watch?v=yvaMXQfOEWI&t=7923s) | 除了胜率，同时比较平均赚亏、连续亏损、最大回撤和每个行业的共同暴露 |

## 文章和复盘方法

[Kyna Kosling 与 Martin 的研究过程文章](https://tradingresourcehub.substack.com/p/martin-luk-study-process)解释了他如何从早期做空失误出发，回看完整下跌趋势，寻找最靠近失效位的反弹受阻位置。实操时可以先收集同一形态的成功与失败案例，再遮住后续 K 线逐根回放，提前记录方向、触发、撤销条件、风险和退出。把事前计划与盘中临时起意分开统计。

[早期访谈笔记](https://tradingresourcehub.substack.com/p/martin-luk-283-usic-2024-key-lessons)、[中文进出场整理](https://etrading.substack.com/p/martin-luk-ep3)与[跳空策略独立回测](https://thestratlab.substack.com/p/all-about-gaps-part-3-backtesting)适合对照。第三方回测固定的分批比例、保本移动和成交假设只属于各自的实验。比赛收益不能推导下一笔的胜率，也不能验证稳定日收益。

**本次落地。** 看板新增不受六只候选名额限制的涨跌前三、独立反向 ETF 观察、同一口径的单笔统计及新仓筛选。已实现的 EMA9 反弹失败只是一种简化代理。尚未把上述所有形态变成实盘入场信号。观察候选保留失败样本，后续检验时应在事先冻结的规则下按日期向前滚动。
