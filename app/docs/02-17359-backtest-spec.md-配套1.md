---
topic_id: 17359
title: "backtest-spec.md（配套1）"
url: https://forum.trae.cn/t/topic/17359
created: 2026-05-13T06:26:03.129Z
---

# A股量化投研 — 回测引擎与风控评估模块技术规范

> 版本：v1.31 | 适用市场：A股（沪深主板、创业板、科创板）| 更新：2026-05-06

---

## 1. 回测引擎核心规范

### 1.1 撮合规则

| 模式 | 成交价格 | 信号延迟 | 适用场景 |
|------|---------|---------|---------|
| `open` | 次日开盘价 | T+1 | 日频策略，模拟集合竞价成交 |
| `close` | 当日收盘价 | T日（15:00前） | 收盘前决策策略 |
| `vwap` | 次日VWAP近似 | T+1 | 大资金策略，降低冲击成本 |

```python
def approximate_vwap(high, low, close):
    """VWAP近似：VWAP ≈ (H+L+C) / 3"""
    return (high + low + close) / 3.0

SLIPPAGE_CONFIG = {
    "fixed_bp": 1,  # 固定滑点1bp
    "dynamic": {"enabled": True, "base_bp": 0.5, "volume_factor": 0.1},
    # 动态滑点 = base_bp * (1 + volume_factor * sqrt(order_pct / avg_volume_pct))
}
```

### 1.2 交易成本模型

```python
from dataclasses import dataclass
from datetime import date

@dataclass
class TradeCostModel:
    """A股交易成本模型"""
    commission_rate: float = 0.00025    # 佣金万2.5
    commission_min: float = 5.0         # 最低5元
    stamp_tax_rate: float = 0.001       # 印花税卖出千1
    stamp_tax_halved_date = date(2023, 8, 28)
    stamp_tax_halved_rate: float = 0.0005  # 2023.8.28后千0.5
    transfer_fee_rate: float = 0.00002  # 过户费万0.2（2022调整后，双向）

    def calc_commission(self, amount):
        return max(amount * self.commission_rate, self.commission_min)

    def calc_stamp_tax(self, amount, trade_date, direction):
        if direction != "sell": return 0.0
        rate = self.stamp_tax_halved_rate if trade_date >= self.stamp_tax_halved_date else self.stamp_tax_rate
        return amount * rate

    def calc_transfer_fee(self, amount):
        return amount * self.transfer_fee_rate

    def total_cost(self, amount, trade_date, direction):
        return self.calc_commission(amount) + self.calc_stamp_tax(amount, trade_date, direction) + self.calc_transfer_fee(amount)
```

> 卖出10万元（2024年）：佣金25 + 印花税50 + 过户费2 = **77元**

### 1.3 涨跌停 / 停牌 / 分红 / T+1

```python
def check_price_limit(price, limit_up, limit_down, direction):
    """涨停不能买入，跌停不能卖出"""
    if direction == "buy" and price >= limit_up * 0.999: return False
    if direction == "sell" and price <= limit_down * 1.001: return False
    return True

def limit_hit_probability(close, limit_price, direction):
    """可选：距涨跌停越近成交概率越低，5%以内线性衰减"""
    ratio = (limit_price - close) / close if direction == "buy" else (close - limit_price) / close
    return 1.0 if ratio > 0.05 else max(0.0, ratio / 0.05)

def handle_suspension(positions, suspended_codes, trade_date):
    """停牌：冻结持仓，无法交易；复牌后恢复"""
    for code in suspended_codes:
        if code in positions:
            positions[code].update({"frozen": True, "suspend_date": trade_date})
    return positions

def adjust_for_dividend(position, dividend_per_share, bonus_ratio=0.0, convert_ratio=0.0):
    """除权除息：现金分红计入收益，送股/转增增加股数并下调成本价"""
    shares = position["shares"]
    position["dividend_income"] = position.get("dividend_income", 0.0) + shares * dividend_per_share
    new_shares = shares * (1 + bonus_ratio + convert_ratio)
    if new_shares > shares:
        position["shares"] = new_shares
        position["cost_price"] *= shares / new_shares
    return position

def enforce_t1_constraint(positions, trade_date):
    """T+1：当日买入次日才能卖出"""
    for pos in positions.values():
        pos["sellable"] = pos.get("buy_date") != trade_date
    return positions
```

---

## 2. 策略模板库

### 2.1 趋势跟踪 — 双均线 + ADX 过滤

```python
TREND_DEFAULT_PARAMS = {
    "fast_window": 10, "slow_window": 30, "adx_window": 14,
    "adx_threshold": 20, "stop_loss_pct": 0.05, "position_size": 0.2,
}

def generate_trend_signals(df, params=None):
    """双均线金叉死叉 + ADX趋势过滤，返回含signal列的DataFrame"""
    p = {**TREND_DEFAULT_PARAMS, **(params or {})}
    df = df.copy()
    df["ma_fast"] = df["close"].rolling(p["fast_window"]).mean()
    df["ma_slow"] = df["close"].rolling(p["slow_window"]).mean()
    # ADX近似
    df["plus_dm"] = df[["high", "close"]].max(axis=1).diff().clip(lower=0)
    df["minus_dm"] = df[["low", "close"]].min(axis=1).diff().abs().clip(lower=0)
    df["tr"] = df["high"] - df[["low", "close"]].min(axis=1)
    atr = df["tr"].rolling(p["adx_window"]).mean()
    plus_di = 100 * df["plus_dm"].rolling(p["adx_window"]).mean() / atr
    minus_di = 100 * df["minus_dm"].rolling(p["adx_window"]).mean() / atr
    dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di + 1e-10)
    df["adx"] = dx.rolling(p["adx_window"]).mean()
    # 金叉死叉
    df["cross"] = 0
    df.loc[(df["ma_fast"] > df["ma_slow"]) & (df["ma_fast"].shift(1) <= df["ma_slow"].shift(1)), "cross"] = 1
    df.loc[(df["ma_fast"] < df["ma_slow"]) & (df["ma_fast"].shift(1) >= df["ma_slow"].shift(1)), "cross"] = -1
    df["signal"] = 0
    df.loc[(df["cross"] == 1) & (df["adx"] > p["adx_threshold"]), "signal"] = 1
    df.loc[(df["cross"] == -1) & (df["adx"] > p["adx_threshold"]), "signal"] = -1
    return df.dropna()
```

### 2.2 均值回归 — 布林带策略

```python
BBANDS_DEFAULT_PARAMS = {
    "window": 20, "num_std": 2.0, "max_hold_days": 10,
    "stop_loss_pct": 0.03, "take_profit_pct": 0.06, "position_size": 0.15,
}

def generate_bbands_signals(df, params=None):
    """布林带均值回归：触及下轨买入，触及上轨或回归中轨卖出"""
    p = {**BBANDS_DEFAULT_PARAMS, **(params or {})}
    df = df.copy()
    df["ma_mid"] = df["close"].rolling(p["window"]).mean()
    df["std"] = df["close"].rolling(p["window"]).std()
    df["upper"] = df["ma_mid"] + p["num_std"] * df["std"]
    df["lower"] = df["ma_mid"] - p["num_std"] * df["std"]
    df["signal"] = 0
    df.loc[df["close"] <= df["lower"], "signal"] = 1
    df.loc[(df["close"] >= df["upper"]) | ((df["close"] >= df["ma_mid"]) & (df["signal"].shift(1) == 1)), "signal"] = -1
    return df.dropna()
```

### 2.3 因子选股 — 多因子综合打分

```python
FACTOR_DEFAULT_PARAMS = {
    "rebalance_freq": "M", "top_n": 20,
    "factors": {"momentum_20d": 0.3, "roe": 0.25, "ep": 0.25, "volatility_20d": 0.2},
    "industry_neutral": True, "max_industry_pct": 0.3,
}

def rank_and_select(factor_df, params=None):
    """横截面排名选股，支持行业中性化"""
    p = {**FACTOR_DEFAULT_PARAMS, **(params or {})}
    weights = p["factors"]
    ranked = pd.DataFrame(index=factor_df.index)
    for col, w in weights.items():
        if col in factor_df.columns:
            if p["industry_neutral"] and "industry" in factor_df.columns:
                ranked[col] = factor_df.groupby("industry")[col].rank(pct=True) * w
            else:
                ranked[col] = factor_df[col].rank(pct=True) * w
    ranked["total_score"] = ranked.sum(axis=1)
    return ranked.nlargest(p["top_n"], "total_score").index.tolist()
```

### 2.4 事件驱动 — 事件信号框架

```python
EVENT_DEFAULT_PARAMS = {
    "event_types": ["earnings_beat", "insider_buy", "upgrade"],
    "hold_days": 5, "max_positions": 10, "position_size": 0.1, "stop_loss_pct": 0.05,
}

def generate_event_signals(event_calendar, params=None):
    """事件驱动：按事件类型筛选，设定持有期退出日"""
    p = {**EVENT_DEFAULT_PARAMS, **(params or {})}
    signals = event_calendar[event_calendar["event_type"].isin(p["event_types"])].copy()
    signals["signal"] = 1
    signals["exit_date"] = signals["date"] + pd.Timedelta(days=p["hold_days"])
    return signals
```

---

## 3. 风控评估体系

### 3.1 核心绩效指标

```python
def calc_performance_metrics(returns, benchmark=None, rf=0.025):
    """计算年化收益、最大回撤、夏普/索提诺/卡玛比率"""
    total_ret = (1 + returns).prod() - 1
    n_years = len(returns) / 252
    ann_ret = (1 + total_ret) ** (1 / n_years) - 1
    cum = (1 + returns).cumprod()
    dd = (cum - cum.cummax()) / cum.cummax()
    max_dd = dd.min()
    # 回撤持续期
    is_dd = dd < 0
    dd_dur = is_dd.groupby((~is_dd).cumsum()).sum().max() if is_dd.any() else 0
    excess = returns - rf / 252
    sharpe = np.sqrt(252) * excess.mean() / (returns.std() + 1e-10)
    downside_std = np.sqrt((returns[returns < 0] ** 2).mean()) if (returns < 0).any() else 1e-10
    sortino = np.sqrt(252) * excess.mean() / downside_std
    calmar = ann_ret / abs(max_dd) if max_dd != 0 else np.inf
    m = {"总收益率": f"{total_ret:.4%}", "年化收益率": f"{ann_ret:.4%}",
         "最大回撤": f"{max_dd:.4%}", "最长回撤天数": int(dd_dur),
         "夏普比率": f"{sharpe:.4f}", "索提诺比率": f"{sortino:.4f}", "卡玛比率": f"{calmar:.4f}"}
    if benchmark is not None:
        m["Beta"] = f"{returns.cov(benchmark) / (benchmark.var() + 1e-10):.4f}"
    return m
```

### 3.2 交易统计 / 尾部风险 / 分布特征

```python
def calc_trade_stats(trades):
    """胜率、盈亏比、平均持仓周期、换手率"""
    total = len(trades)
    wins, losses = trades[trades["pnl"] > 0], trades[trades["pnl"] < 0]
    wr = len(wins) / total if total else 0
    avg_w = wins["pnl"].mean() if len(wins) else 0
    avg_l = abs(losses["pnl"].mean()) if len(losses) else 1
    return {"总交易次数": total, "胜率": f"{wr:.2%}", "盈亏比": f"{avg_w/avg_l:.2f}",
            "平均持仓天数": f"{trades['hold_days'].mean():.1f}"}

def calc_tail_risk(returns, levels=[0.95, 0.99]):
    """VaR、CVaR、极端行情日分析"""
    result = {}
    for cl in levels:
        var = np.percentile(returns, (1 - cl) * 100)
        result[f"VaR({int(cl*100)}%)"] = f"{var:.4%}"
        result[f"CVaR({int(cl*100)}%)"] = f"{returns[returns <= var].mean():.4%}"
    ext = returns[returns < -0.03]
    result["极端行情日数"] = len(ext)
    result["极端行情均亏"] = f"{ext.mean():.4%}" if len(ext) else "N/A"
    return result

def calc_distribution_features(returns, benchmark=None):
    """偏度、峰度、与基准相关性"""
    from scipy import stats
    m = {"偏度": f"{stats.skew(returns):.4f}", "峰度": f"{stats.kurtosis(returns):.4f}"}
    if benchmark is not None:
        m["基准相关性"] = f"{returns.corr(benchmark):.4f}"
    return m
```

---

## 4. 稳健性检查

### 4.1 走动回测（Walk-Forward）

```python
def walk_forward_backtest(strategy_func, data, train_months=12, test_months=3, step_months=3):
    """训练1年、测试3月、步长3月滚动"""
    dates = data.index.get_level_values("date").unique()
    results = []
    start = 0
    while start + train_months + test_months <= len(dates):
        train_end, test_end = start + train_months, start + train_months + test_months
        train_data = data.loc[dates[start]:dates[train_end - 1]]
        test_data = data.loc[dates[train_end]:dates[test_end - 1]]
        params = strategy_func.optimize(train_data) if hasattr(strategy_func, "optimize") else None
        r = strategy_func.run(test_data, params)
        results.append({"test_start": dates[train_end], "test_end": dates[test_end - 1],
                        "return": r["total_return"], "sharpe": r["sharpe"]})
        start += step_months
    return pd.DataFrame(results)
```

### 4.2 样本外切分 / 参数扰动 / 成本压力

```python
def train_test_split(data, train_ratio=0.7):
    """前70%训练，后30%测试"""
    dates = data.index.get_level_values("date").unique()
    idx = int(len(dates) * train_ratio)
    return data.loc[:dates[idx - 1]], data.loc[dates[idx]:]

def parameter_perturbation_test(strategy_func, data, param_name, base_value, perturbation=0.2, n_steps=5):
    """参数±20%扰动，观察绩效变化"""
    results = []
    for i in range(n_steps):
        factor = 1 - perturbation + 2 * perturbation * i / (n_steps - 1)
        r = strategy_func.run(data, {param_name: base_value * factor})
        results.append({param_name: base_value * factor, "return": r["total_return"], "sharpe": r["sharpe"]})
    return pd.DataFrame(results)

def cost_stress_test(engine, data, multiplier=2.0):
    """佣金和滑点加倍后的表现"""
    base = engine.run(data)
    stressed = engine.run(data, cost_model=TradeCostModel(commission_rate=0.00025 * multiplier, commission_min=5.0 * multiplier))
    return {"基准年化": base["annual_return"], "压力后年化": stressed["annual_return"],
            "收益衰减": base["annual_return"] - stressed["annual_return"]}
```

### 4.3 市场状态分层

```python
def classify_market_state(index_returns, ma_window=200):
    """牛市：200日线上方+20日线斜率>0；熊市：反之；其余震荡"""
    ma200 = index_returns.cumsum().rolling(ma_window).mean()
    slope = index_returns.rolling(20).mean().diff(20)
    state = pd.Series("震荡", index=index_returns.index)
    state[(index_returns > ma200) & (slope > 0)] = "牛市"
    state[(index_returns < ma200) & (slope < 0)] = "熊市"
    return state

def performance_by_state(returns, market_state):
    """按牛/熊/震荡分层统计"""
    result = {}
    for name in ["牛市", "熊市", "震荡"]:
        mask = market_state == name
        if mask.sum() > 0:
            r = returns[mask]
            result[name] = {"年化收益": f"{(1+r).prod()**(252/len(r))-1:.4%}",
                            "夏普": f"{np.sqrt(252)*r.mean()/(r.std()+1e-10):.4f}", "天数": len(r)}
    return result
```

---

## 5. 归因分析

### 5.1 行业归因 / 风格归因

```python
def industry_attribution(portfolio_returns, industry_map):
    """各行业对收益的贡献度"""
    attr = {}
    for date, row in portfolio_returns.iterrows():
        for code, ret in row.items():
            ind = industry_map.get(code, "未知")
            attr.setdefault(ind, {"total": 0, "count": 0})
            attr[ind]["total"] += ret
            attr[ind]["count"] += 1
    result = pd.DataFrame(attr).T
    result["avg"] = result["total"] / result["count"]
    return result.sort_values("total", ascending=False)

def style_attribution(factor_exposures, factor_returns):
    """风格因子暴露和贡献（size/value/momentum/quality）"""
    contrib = {}
    for f in factor_exposures.columns:
        idx = factor_exposures[f].index.intersection(factor_returns[f].index)
        contrib[f] = (factor_exposures[f][idx] * factor_returns[f][idx]).sum()
    total = sum(contrib.values())
    return {k: {"贡献收益": f"{v:.4%}", "占比": f"{v/total:.2%}" if total else "N/A"} for k, v in contrib.items()}
```

### 5.2 回撤归因

```python
def drawdown_attribution(returns, positions):
    """最大回撤时间段、幅度、贡献因子"""
    cum = (1 + returns).cumprod()
    dd = (cum - cum.cummax()) / cum.cummax()
    end, start = dd.idxmin(), cum[:dd.idxmin()].idxmax()
    contrib = positions.loc[start:end].groupby("code")["pnl"].sum().sort_values()
    return {"起点": str(start), "终点": str(end), "幅度": f"{dd.min():.4%}",
            "天数": len(returns.loc[start:end]),
            "最大亏损股": contrib.head(5).to_dict(), "最大盈利股": contrib.tail(5).to_dict()}
```

---

## 6. 组合构建方法

### 6.1 等权 / 风险平价 / 波动率目标

```python
def equal_weight(codes, capital):
    n = len(codes)
    w = 1.0 / n if n else 0
    return {c: {"weight": w, "amount": capital * w} for c in codes}

def risk_parity_weights(returns_matrix):
    """各资产风险贡献相等，迭代求解"""
    cov = returns_matrix.cov()
    weights = (1.0 / returns_matrix.std())
    weights /= weights.sum()
    for _ in range(10):
        rc = {i: weights.iloc[i] * (cov.iloc[i] @ weights).sum() for i in range(len(cov))}
        target = sum(rc.values()) / len(cov)
        for i in range(len(cov)):
            if rc[i] > 0: weights.iloc[i] *= target / rc[i]
        weights /= weights.sum()
    return {c: {"weight": w} for c, w in zip(cov.columns, weights)}

def volatility_targeting(returns_matrix, target_vol=0.15):
    """杠杆调整使年化波动率接近目标，上限2倍"""
    cov = returns_matrix.cov()
    w = np.ones(len(cov)) / len(cov)
    port_vol = np.sqrt(252 * w @ cov.values @ w)
    leverage = min(target_vol / port_vol, 2.0) if port_vol > 0 else 1.0
    w *= leverage
    return {c: {"weight": wi, "leverage": leverage} for c, wi in zip(cov.columns, w)}
```

### 6.2 约束优化

```python
def constrained_optimization(exp_ret, cov, max_w=0.1, max_ind=0.3, ind_map=None):
    """最大权重约束 + 行业暴露约束，最大化夏普"""
    from scipy.optimize import minimize
    n = len(exp_ret)
    bounds = [(0, max_w)] * n
    cons = [{"type": "eq", "fun": lambda w: w.sum() - 1}]
    if ind_map:
        groups = {}
        for i, c in enumerate(exp_ret.index):
            groups.setdefault(ind_map.get(c, "other"), []).append(i)
        for idx_list in groups.values():
            cons.append({"type": "ineq", "fun": lambda w, idx=idx_list: max_ind - sum(w[j] for j in idx)})
    def neg_sharpe(w):
        return -(w @ exp_ret.values * 252) / (np.sqrt(252 * w @ cov.values @ w) + 1e-10)
    res = minimize(neg_sharpe, np.ones(n)/n, method="SLSQP", bounds=bounds, constraints=cons)
    return {c: {"weight": w} for c, w in zip(exp_ret.index, res.x)}
```

### 6.3 再平衡触发

```python
class RebalanceTrigger:
    """支持固定周期 / 信号变化 / 风控触发 / 组合模式"""
    def __init__(self, mode="fixed", days=20, drift=0.05, risk_dd=-0.10):
        self.mode, self.days, self.drift, self.risk_dd = mode, days, drift, risk_dd
        self._cnt = 0
        self._last_w = None

    def should_rebalance(self, weights, dd=0, signal_changed=False):
        if self.mode == "fixed":
            self._cnt += 1; return self._cnt >= self.days
        if self.mode == "signal": return signal_changed
        if self.mode == "risk": return dd <= self.risk_dd
        if self.mode == "combined":
            self._cnt += 1
            drift = sum(abs(weights[c]["weight"] - self._last_w.get(c, {}).get("weight", 0)) for c in weights) if self._last_w else 0
            return self._cnt >= self.days or drift > self.drift or dd <= self.risk_dd or signal_changed
        return False

    def update(self, weights):
        self._last_w = weights.copy(); self._cnt = 0
```

---

> **维护说明：** 本规范随A股交易规则变更同步更新。印花税、过户费等以最新监管公告为准。策略模板默认参数仅供参考，实盘前须完成充分回测验证和稳健性检查。


上述配置只作为个人学习参考示例，本文是作为本人技术学习记录，不代表本人投资建议，股市有风险投资需谨慎


# 这是一套完整的合集，上方的可以单独使用可以组合使用，使用方法，复制此行上方的完整信息，让trae帮你在本地生成一套完整的Skill，为了防止模型迷路我将完整的链接贴在下方。

[quote="用户18, post:1, topic:17313"]
[A股量化投研一条龙 Skill - 互动交流 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/17311)（需要搭配下面的27个套）
[backtest-spec.md（配套1） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/17359)
[data-pipeline.md（配套2） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/17361)
[prediction-model.md（配套3） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/17364)
[a-share-constraints.md（配套4） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/17365)
[event-analysis.md（配套5） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/17367)
[小白量化，必备既能之一挖地兔的MCP的配置方法（配套6） - 技巧分享 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/18851)
[股市时间校准 Skill 详细（配套7） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/19579)
[KDJ（随机指标）详细分析 Skill （配套8） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/19580)
[MACD（指数平滑异同移动平均线）详细 Skill（配套9） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/19583)
[成交量指标详细分析 Skill （配套10） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/19584)
[换手率指标详细分析 Skill（配套11） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/19585)
[WR（威廉指标 ）详细 Skill（配套12） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/19586)
[EXPMA（指数平滑移动平均线）详细 Skill（配套13） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/19588)
[ARBR（人气意愿指标）详细 Skill （配套14） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/19589)
[DPO（去趋势价格振荡器）详细 Skill （配套15） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/19591)
[VR（容量比率 Volume Ratio）详细 Skill (配套16） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/19592)
[A股热点新闻数据模块（配套17） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/21875)
[A股个股公告数据模块（配套18） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/21873)
[A股集合竞价数据模块（配套19） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/21872)
[A股历史K线数据模块（配套20） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/21877)
[A股指数K线数据模块（配套21） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/21878)
[A股政策法规模块（配套22） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/21879)
[沪深董秘互动平台数据模块（配套23） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/21880)
[券商研报数据模块（配套24） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/21887)
[全球央行货币政策数据模块（配套25） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/21886)
[美股热点新闻数据模块（配套26） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/21885)
[A股量化投研一体化框架（配套27） - SOLO技能创作赛 - TRAE 官方中文社区](https://forum.trae.cn/t/topic/21884)
[/quote]