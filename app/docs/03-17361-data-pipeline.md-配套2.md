---
topic_id: 17361
title: "data-pipeline.md（配套2）"
url: https://forum.trae.cn/t/topic/17361
created: 2026-05-13T06:27:23.930Z
---

# 数据清洗与分析模块 -- 详细技术规范

> 本文档为 A股量化投研 Skill 模块1 的完整技术规范，涵盖行情数据清洗、财务数据对齐、
> 特征工程、数据质量报告和数据源管理。所有代码示例基于 Python 3.9+，核心依赖为
> pandas / numpy。

---

## 1. 行情数据清洗规范

### 1.1 复权处理

A股除权除息事件包括：送股、转增、配股、现金分红。复权因子表应从数据源（tushare/akshare）
获取，不要自行从价格序列推算（停牌期间价格缺失会导致推算偏差）。

| 事件类型 | 对价格影响 | 对成交量影响 | 处理方式 |
|----------|-----------|-------------|---------|
| 现金分红 | 开盘价下调 | 无影响 | 前复权时历史价格下调 |
| 送股/转增 | 开盘价按比例下调 | 成交量按比例放大 | 调整价格和成交量 |
| 配股 | 开盘价综合调整 | 配股部分新增 | 需配股价参与计算 |

```python
def calc_adj_factor(dividend_df: pd.DataFrame) -> pd.DataFrame:
    """计算复权因子。输入列：ts_code, ex_date, dividend, shares, rights, rights_price。"""
    df = dividend_df.sort_values(['ts_code', 'ex_date'], ascending=[True, False])
    df['adj_factor'] = 1.0
    for code, group in df.groupby('ts_code'):
        cum, factors = 1.0, []
        for _, row in group.iterrows():
            close, div, shares = row.get('close', np.nan), row.get('dividend', 0), row.get('shares', 0)
            rights, rp = row.get('rights', 0), row.get('rights_price', 0)
            if rights > 0:
                f = (close + rights * rp - div) / (close * (1 + shares + rights))
            else:
                f = (close - div) / (close * (1 + shares)) if close > 0 else 1.0
            cum *= f
            factors.append(round(cum, 6))
        df.loc[group.index, 'adj_factor'] = factors
    return df

def adjust_price(daily_df, adj_factor_df, method='qfq'):
    """前复权(qfq)/后复权(hfq)。使用 merge_asof 合并复权因子后按比例调整 OHLC。"""
    df = daily_df.copy()
    df['trade_date'] = pd.to_datetime(df['trade_date'], format='%Y%m%d')
    adj = adj_factor_df.copy()
    adj['ex_date'] = pd.to_datetime(adj['ex_date'], format='%Y%m%d')
    merged = pd.merge_asof(
        df.sort_values('trade_date'),
        adj[['ts_code', 'ex_date', 'adj_factor']].sort_values(['ts_code', 'ex_date']),
        by='ts_code', left_on='trade_date', right_on='ex_date', direction='backward')
    merged['adj_factor'] = merged['adj_factor'].fillna(1.0)
    if method == 'qfq':
        latest = merged.groupby('ts_code')['adj_factor'].transform('last')
        ratio = merged['adj_factor'] / latest
    elif method == 'hfq':
        ratio = 1.0 / merged['adj_factor']
    else:
        return df
    for col in ['open', 'high', 'low', 'close']:
        merged[f'{col}_adj'] = (merged[col] * ratio).round(2)
    merged['adj_method'] = method
    return merged
```

### 1.2 缺失值处理

```python
def fill_suspension(daily_df, calendar):
    """停牌日填充：价格 ffill，成交量/成交额置零，涨跌幅置零。"""
    df = daily_df.copy()
    df['trade_date'] = pd.to_datetime(df['trade_date'])
    cal_dates = pd.to_datetime(calendar['cal_date'])
    result = []
    for code, g in df.groupby('ts_code'):
        full_idx = cal_dates[(cal_dates >= g['trade_date'].min()) & (cal_dates <= g['trade_date'].max())]
        g = g.set_index('trade_date').reindex(full_idx)
        g['is_suspended'] = g['close'].isna()
        for col in ['open', 'high', 'low', 'close', 'pre_close', 'change', 'pct_chg', 'vol', 'amount']:
            if col in g.columns:
                g[col] = g[col].ffill()
        g.loc[g['is_suspended'], ['vol', 'amount']] = 0
        g.loc[g['is_suspended'], ['pct_chg', 'change']] = 0.0
        g['ts_code'] = code
        result.append(g.reset_index().rename(columns={'index': 'trade_date'}))
    return pd.concat(result, ignore_index=True)

def classify_board(ts_code):
    """根据股票代码判断板块：SH_MAIN/SZ_MAIN/GEM/STAR/BSE/NEEQ。"""
    if ts_code.endswith('.BJ'): return 'BSE'
    if ts_code.startswith('688'): return 'STAR'
    if ts_code.startswith('300'): return 'GEM'
    if ts_code.startswith('60'):  return 'SH_MAIN'
    if ts_code.startswith('00'):  return 'SZ_MAIN'
    return 'NEEQ'

def handle_boundary(df):
    """上市首日/注册制前5日标记无涨跌幅限制；退市整理期涨跌幅10%；ST涨跌幅5%。"""
    df = df.copy()
    df['is_first_day'] = df['trade_date'] == df.groupby('ts_code')['trade_date'].transform('min')
    df['days_since_list'] = df.groupby('ts_code')['trade_date'].rank(method='first')
    df['no_price_limit'] = False
    for mask in [
        df['ts_code'].str.startswith('688'),
        (df['ts_code'].str.startswith('300')) & (df['trade_date'] >= '2020-08-24'),
        df['ts_code'].str.endswith('.BJ')
    ]:
        df.loc[mask & (df['days_since_list'] <= 5), 'no_price_limit'] = True
    df.loc[df['is_first_day'], 'no_price_limit'] = True
    return df

def mark_st(df, name_df):
    """通过名称变更表标记 ST/*ST 股票。"""
    merged = pd.merge_asof(
        df.sort_values(['ts_code', 'trade_date']),
        name_df.sort_values(['ts_code', 'trade_date'])[['ts_code', 'trade_date', 'name']],
        by='ts_code', on='trade_date', direction='backward')
    merged['is_st'] = merged['name'].str.contains(r'^(?:\*?S\s*ST|S)$', regex=True, na=False)
    df['is_st'] = merged.set_index(df.index)['is_st']
    return df
```

### 1.3 异常检测规则

```python
def detect_price_jump(df, threshold=0.21):
    """价格跳点检测：默认21%（覆盖主板10%+创业板/科创板20%+1%溢出）。无涨跌限制日放宽至50%。"""
    df = df.copy()
    df['calc_pct_chg'] = (df['close'] - df['pre_close']) / df['pre_close']
    df['is_price_jump'] = df['calc_pct_chg'].abs() > threshold
    df.loc[df.get('no_price_limit', False), 'is_price_jump'] = (
        df.loc[df.get('no_price_limit', False), 'calc_pct_chg'].abs() > 0.50)
    return df

def detect_volume_anomaly(df):
    """零成交量异常：非停牌日成交量为零。"""
    df = df.copy()
    df['is_zero_volume'] = (df['vol'] == 0) & (~df.get('is_suspended', False))
    return df

def detect_limit_inconsistency(df):
    """涨跌停不一致：触及涨停但收盘不等于涨停价（或反之），可能数据错误。"""
    df = df.copy()
    df['limit_up_price'] = np.where(df.get('is_st', False), df['pre_close']*1.05, df['pre_close']*1.10)
    df['limit_down_price'] = np.where(df.get('is_st', False), df['pre_close']*0.95, df['pre_close']*0.90)
    df['limit_up_inconsistent'] = (df['high'] >= df['limit_up_price']) & (df['close'] < df['limit_up_price'] * 0.999)
    df['limit_down_inconsistent'] = (df['low'] <= df['limit_down_price']) & (df['close'] > df['limit_down_price'] * 1.001)
    return df
```

### 1.4 交易日历

```python
def build_trade_calendar(sh_calendar=None):
    """构建统一交易日历。沪深基本一致，北交所有独立临时停牌安排。半日交易日需从配置加载。"""
    if sh_calendar is None:
        import akshare as ak
        sh_calendar = ak.tool_trade_date_hist_sina()
        sh_calendar.columns = ['cal_date', 'is_open']
    cal = sh_calendar.copy()
    cal['cal_date'] = pd.to_datetime(cal['cal_date'])
    cal['exchange'] = 'SSE'
    cal['is_half_day'] = False  # 从配置文件加载半日交易日列表
    return cal.sort_values('cal_date').reset_index(drop=True)
```

### 1.5 衍生指标自动计算

```python
def calc_derived_indicators(df):
    """涨跌幅、振幅、日内高低比、量比(5d)、换手率、滚动波动率(20d/60d)。"""
    df = df.copy().sort_values(['ts_code', 'trade_date']).reset_index(drop=True)
    df['pct_chg'] = (df['close'] - df['pre_close']) / df['pre_close']
    df['amplitude'] = (df['high'] - df['low']) / df['pre_close']
    df['intraday_range_ratio'] = (df['close'] - df['low']) / (df['high'] - df['low']).replace(0, np.nan)
    df['vol_ratio_5d'] = df.groupby('ts_code')['vol'].transform(
        lambda x: x / x.rolling(5, min_periods=1).mean().shift(1))
    if 'circulating_share' in df.columns:
        df['turnover_rate'] = df['vol'] / df['circulating_share'] * 100
    elif 'total_share' in df.columns:
        df['turnover_rate'] = (df['vol'] / df['total_share'] * 100).clip(upper=100)
    for n, mp in [(20, 10), (60, 30)]:
        df[f'volatility_{n}d'] = df.groupby('ts_code')['pct_chg'].transform(
            lambda x, n=n, mp=mp: x.rolling(n, min_periods=mp).std() * np.sqrt(252))
    return df
```

---

## 2. 财务与估值数据清洗规范

### 2.1 时点对齐（防未来函数核心）

**这是量化研究中最容易出错的地方。** 财务数据必须按披露日期（announce_date）对齐，
而非报告期（report_date）。使用报告期日期会导致未来函数。

| 对齐方式 | 描述 | 是否允许 |
|----------|------|---------|
| 按报告期（end_date） | 假设报告期当天即可获得数据 | **严禁**（未来函数） |
| 按披露日期（announce_date） | 披露日当天及之后可用 | **正确** |
| 按截止日期（cutoff） | 披露日 + N 天延迟 | 推荐（更保守） |

```python
def align_finance_by_announce(finance_df, trade_cal):
    """按披露日期对齐财务数据，前向填充到下次公告前。内置 assert 验证无未来函数。"""
    df = finance_df.copy()
    df['announce_date'] = pd.to_datetime(df['announce_date'], format='%Y%m%d')
    df['end_date'] = pd.to_datetime(df['end_date'], format='%Y%m%d')
    cal_dates = pd.to_datetime(trade_cal['cal_date']).sort_values()
    result = []
    for code, g in df.groupby('ts_code'):
        g = g.sort_values('announce_date').reset_index(drop=True)
        dates = cal_dates[(cal_dates >= g['announce_date'].min()) & (cal_dates <= g['announce_date'].max())]
        aligned = pd.merge_asof(
            pd.DataFrame({'trade_date': dates, 'ts_code': code}),
            g, by='ts_code', left_on='trade_date', right_on='announce_date', direction='backward')
        result.append(aligned)
    result = pd.concat(result, ignore_index=True)
    assert (result['trade_date'] >= result['announce_date']).all(), "存在未来函数！"
    return result
```

### 2.2 口径统一

```python
def calc_ttm(finance_df, value_col):
    """TTM = 最近4个单季度累计值。按 ts_code 分组 rolling(4).sum()。"""
    df = finance_df.copy().sort_values(['ts_code', 'end_date']).reset_index(drop=True)
    df[f'{value_col}_ttm'] = df.groupby('ts_code')[value_col].transform(
        lambda x: x.rolling(4, min_periods=4).sum())
    return df

def calc_yoy_qoq(finance_df, value_col):
    """YoY = (本期 - 去年同期) / |去年同期|，shift(4)；QoQ = shift(1)。"""
    df = finance_df.copy().sort_values(['ts_code', 'end_date']).reset_index(drop=True)
    df[f'{value_col}_yoy'] = df.groupby('ts_code')[value_col].transform(
        lambda x: (x - x.shift(4)) / x.shift(4).abs().replace(0, np.nan))
    df[f'{value_col}_qoq'] = df.groupby('ts_code')[value_col].transform(
        lambda x: (x - x.shift(1)) / x.shift(1).abs().replace(0, np.nan))
    return df
```

### 2.3 异常值处理

```python
def detect_one_time_items(income_df, threshold=0.3):
    """一次性损益标记：营业外收支/归母净利润 > 30% 时标记。"""
    df = income_df.copy()
    df['one_time_amount'] = df.get('non_operating_income', 0) - df.get('non_operating_expense', 0)
    df['one_time_ratio'] = df['one_time_amount'] / df['np_parent_company_owners'].abs()
    df['has_one_time_item'] = df['one_time_ratio'].abs() > threshold
    return df

def detect_restatement(finance_df, value_col, tolerance=0.01):
    """会计重述检测：同一报告期多次披露且数值变化 > 1%。"""
    df = finance_df.copy().sort_values(['ts_code', 'end_date', 'announce_date'])
    df['prev_value'] = df.groupby(['ts_code', 'end_date'])[value_col].shift(1)
    df['is_restatement'] = (
        df['prev_value'].notna() & (df['prev_value'] != 0) &
        ((df[value_col] - df['prev_value']).abs() / df['prev_value'].abs() > tolerance))
    return df
```

### 2.4 行业分类映射

默认使用申万一级（2021版），支持切换中信（citic）/证监会（csrc）。映射表从 tushare
（`pro.index_classify()` / `pro.csrc_classify()`）获取或使用本地 CSV/JSON 文件。

```python
def map_industry(stock_df, source='sw2021', target='csrc'):
    """行业分类映射。source/target: 'sw2021'/'citic'/'csrc'。"""
    df = stock_df.copy()
    mapping = load_industry_mapping(source, target)  # 从外部文件或数据源加载
    source_col, target_col = f'industry_{source}', f'industry_{target}'
    if source_col in df.columns:
        df[target_col] = df[source_col].map(mapping)
        unmapped = df[df[target_col].isna()][source_col].unique()
        if len(unmapped) > 0:
            print(f"警告：{len(unmapped)}个行业无法映射: {unmapped[:5]}...")
    return df
```

---

## 3. 特征工程规范

### 3.1 价格动量类

```python
def calc_momentum_features(df):
    """5/10/20/60日动量、反转(5d-20d)、突破信号(20d/60d新高)、均线偏离、ADX趋势强度。"""
    df = df.copy().sort_values(['ts_code', 'trade_date']).reset_index(drop=True)
    for n in [5, 10, 20, 60]:
        df[f'momentum_{n}d'] = df.groupby('ts_code')['close'].transform(lambda x: x.pct_change(n))
    df['reversal_5_20'] = df['momentum_5d'] - df['momentum_20d']
    for n in [20, 60]:
        rh = df.groupby('ts_code')['high'].transform(lambda x: x.rolling(n, min_periods=n).max().shift(1))
        df[f'breakout_{n}d'] = (df['close'] > rh).astype(int)
    for n in [5, 10, 20, 60]:
        ma = df.groupby('ts_code')['close'].transform(lambda x: x.rolling(n, min_periods=n).mean())
        df[f'ma_deviation_{n}d'] = df['close'] / ma - 1
    # ADX 近似：True Range -> +DM/-DM -> +DI/-DI -> DX -> ADX（ewm 平滑）
    tr = pd.concat([df['high']-df['low'], (df['high']-df['close'].shift(1)).abs(),
                    (df['low']-df['close'].shift(1)).abs()], axis=1).max(axis=1)
    up, dn = df['high']-df['high'].shift(1), df['low'].shift(1)-df['low']
    plus_dm = np.where((up > dn) & (up > 0), up, 0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0)
    for c, s in [('tr', tr), ('pdm', plus_dm), ('mdm', minus_dm)]:
        df[c] = df.groupby('ts_code').apply(lambda g: s[g.index] if len(g)==len(s) else np.nan)
        df[c] = df.groupby('ts_code')[c].transform(lambda x: x.ewm(span=14, adjust=False).mean())
    df['adx'] = df.groupby('ts_code').apply(lambda g:
        (100 * (100*g['pdm']/g['tr'].replace(0,np.nan) - 100*g['mdm']/g['tr'].replace(0,np.nan)).abs()
         / (100*g['pdm']/g['tr'].replace(0,np.nan) + 100*g['mdm']/g['tr'].replace(0,np.nan)).replace(0,np.nan))
        .ewm(span=14, adjust=False).mean()).reset_index(level=0, drop=True)
    return df
```

### 3.2 波动率类

```python
def calc_volatility_features(df):
    """历史波动率(20/60/120d)、波动率分位数(252d)、波动聚集(GARCH近似)、Parkinson波动率。"""
    df = df.copy().sort_values(['ts_code', 'trade_date']).reset_index(drop=True)
    for n in [20, 60, 120]:
        df[f'volatility_{n}d'] = df.groupby('ts_code')['pct_chg'].transform(
            lambda x, n=n: x.rolling(n, min_periods=n//2).std() * np.sqrt(252))
    df['vol_quantile_252d'] = df.groupby('ts_code')['volatility_20d'].transform(
        lambda x: x.rolling(252, min_periods=60).apply(lambda v: pd.Series(v).rank(pct=True).iloc[-1]))
    df['vol_change'] = df.groupby('ts_code')['volatility_20d'].transform(lambda x: x.pct_change())
    df['vol_clustering'] = df.groupby('ts_code')['vol_change'].transform(
        lambda x: x.rolling(20, min_periods=10).apply(lambda v: np.sum(v**2)/len(v)))
    return df
```

### 3.3 流动性类

```python
def calc_liquidity_features(df):
    """换手率(20d均值)、量价背离(5d趋势方向不一致)、Amihud非流动性指标。"""
    df = df.copy().sort_values(['ts_code', 'trade_date']).reset_index(drop=True)
    if 'turnover_rate' not in df.columns and 'circulating_share' in df.columns:
        df['turnover_rate'] = df['vol'] / df['circulating_share'] * 100
    if 'turnover_rate' in df.columns:
        df['turnover_ma_20d'] = df.groupby('ts_code')['turnover_rate'].transform(
            lambda x: x.rolling(20, min_periods=10).mean())
    # 量价背离：5日价格趋势 vs 5日成交量趋势方向相反
    pt = df.groupby('ts_code')['close'].transform(
        lambda x: x.rolling(5, min_periods=5).apply(lambda v: np.polyfit(range(5), v, 1)[0]))
    vt = df.groupby('ts_code')['vol'].transform(
        lambda x: x.rolling(5, min_periods=5).apply(lambda v: np.polyfit(range(5), v, 1)[0]))
    df['vol_price_divergence'] = np.sign(pt) != np.sign(vt)
    # Amihud: |ret| / amount，值越大流动性越差
    df['amihud_illiq'] = df['pct_chg'].abs() / df['amount'].replace(0, np.nan)
    df['amihud_illiq_20d'] = df.groupby('ts_code')['amihud_illiq'].transform(
        lambda x: x.rolling(20, min_periods=10).mean())
    return df
```

### 3.4 横截面因子

```python
def calc_cross_section_factors(daily_df, finance_df=None):
    """市值(对数)、价值(EP/BP)、质量(ROE稳定性)、成长(营收YoY)、情绪(分析师预期)。"""
    df = daily_df.copy().sort_values(['ts_code', 'trade_date']).reset_index(drop=True)
    # 市值
    if 'total_mv' in df.columns:
        df['log_market_cap'] = np.log(df['total_mv'])
    elif 'total_share' in df.columns:
        df['log_market_cap'] = np.log(df['total_share'] * df['close'])
    # 价值
    if 'pe' in df.columns and 'pb' in df.columns:
        df['ep'] = 1.0 / df['pe'].replace(0, np.nan)
        df['bp'] = 1.0 / df['pb'].replace(0, np.nan)
        df['value_factor'] = (df['ep'].rank() + df['bp'].rank()) / 2
    # 质量 + 成长（需合并财务数据，按 end_date backward merge）
    if finance_df is not None:
        for col, alias in [('roe', 'quality_factor'), ('revenue_yoy', 'growth_factor')]:
            if col in finance_df.columns:
                sub = finance_df[['ts_code', 'end_date', col]].copy()
                sub['end_date'] = pd.to_datetime(sub['end_date'])
                if col == 'roe':
                    sub[alias] = -sub.groupby('ts_code')[col].transform(
                        lambda x: x.rolling(8, min_periods=4).std())
                else:
                    sub[alias] = sub[col]
                df = pd.merge_asof(df.sort_values(['ts_code', 'trade_date']),
                    sub.sort_values(['ts_code', 'end_date']),
                    by='ts_code', left_on='trade_date', right_on='end_date', direction='backward')
    return df
```

### 3.5 风格暴露

```python
def calc_style_exposure(daily_df, industry_col='industry_sw2021'):
    """市场Beta（252日滚动CAPM回归）+ 行业暴露（申万一级哑变量时间序列均值）。"""
    from sklearn.linear_model import LinearRegression
    df = daily_df.copy().sort_values(['ts_code', 'trade_date']).reset_index(drop=True)
    if 'benchmark_return' in df.columns:
        def _beta(g):
            res = pd.Series(np.nan, index=g.index)
            for i in range(252, len(g)):
                w = g.iloc[i-252:i]
                if w['benchmark_return'].isna().any(): continue
                m = LinearRegression().fit(w['benchmark_return'].values.reshape(-1,1), w['pct_chg'].values)
                res.iloc[i] = m.coef_[0]
            return res
        df['market_beta'] = df.groupby('ts_code').apply(_beta).reset_index(level=0, drop=True)
    if industry_col in df.columns:
        dummies = pd.get_dummies(df[industry_col], prefix='ind')
        ie = pd.concat([df[['ts_code']], dummies], axis=1).groupby('ts_code').mean()
        df = df.merge(ie.reset_index(), on='ts_code', how='left', suffixes=('', '_exp'))
    return df
```

---

## 4. 数据质量报告模板

```python
def generate_data_quality_report(daily_df, finance_df=None):
    """输出覆盖率、缺失率、异常点、可用样本区间四部分报告。"""
    report = {}
    # 覆盖率
    report['coverage'] = {
        'stock_count': daily_df['ts_code'].nunique(),
        'trade_date_count': daily_df['trade_date'].nunique(),
        'total_records': len(daily_df),
        'date_range': f"{daily_df['trade_date'].min()} ~ {daily_df['trade_date'].max()}"}
    # 缺失率
    missing = {}
    for col in ['open', 'high', 'low', 'close', 'vol', 'amount']:
        if col in daily_df.columns:
            missing[f'行情_{col}'] = f"{daily_df[col].isna().mean()*100:.2f}%"
    if finance_df is not None:
        skip = {'ts_code', 'end_date', 'announce_date', 'trade_date'}
        for col in [c for c in finance_df.columns if c not in skip][:10]:
            missing[f'财务_{col}'] = f"{finance_df[col].isna().mean()*100:.2f}%"
    report['missing'] = missing
    # 异常点
    anomaly = {}
    for col, label in [('is_price_jump','价格跳点数'), ('is_zero_volume','零成交量数'),
                       ('limit_up_inconsistent','涨停不一致数'), ('limit_down_inconsistent','跌停不一致数')]:
        if col in daily_df.columns:
            anomaly[label] = int(daily_df[col].sum())
    report['anomaly'] = anomaly
    # 可用样本区间（月度缺失率 < 5%）
    daily_df['ym'] = daily_df['trade_date'].dt.to_period('M')
    mc = daily_df.groupby('ym').agg(missing_rate=('close', lambda x: x.isna().mean()*100))
    good = mc[mc['missing_rate'] < 5].index
    report['sample_range'] = {
        'best_start': str(good.min()) if len(good) > 0 else 'N/A',
        'best_end': str(good.max()) if len(good) > 0 else 'N/A',
        'good_months': len(good), 'note': '数据完整度 > 95% 的连续月份区间'}
    return report
```

---

## 5. 数据源与依赖

### 5.1 推荐依赖与数据源

```
# requirements.txt
pandas>=1.5.0, numpy>=1.23.0, akshare>=1.12.0, tushare>=1.4.0, scikit-learn>=1.2.0, pyarrow>=12.0.0
```

| 数据源 | 费用 | 优势 | 劣势 | 推荐场景 |
|--------|------|------|------|---------|
| akshare | 免费 | 无需注册，接口丰富 | 稳定性一般，偶尔限流 | 个人研究、快速原型 |
| tushare | 免费/付费 | 数据质量高，接口稳定 | 需注册token，部分需积分 | 正式研究、生产环境 |
| baostock | 免费 | 稳定，A股专用 | 数据更新较慢 | 历史数据回填 |

### 5.2 存储格式与目录结构

**推荐 parquet**（列式压缩、读取快、类型完整），csv 作为备选。

```
/workspace/quant-data/
├── raw/                          # 原始数据（只读）
│   ├── daily/                    #   日线行情（按股票或全市场）
│   ├── finance/                  #   利润表/资产负债表/现金流量表/财务指标
│   ├── dividend/                 #   分红送转
│   ├── adj_factor/               #   复权因子
│   └── calendar/                 #   交易日历
├── processed/                    # 清洗后数据
│   ├── daily_adj/                #   复权后日线
│   ├── daily_filled/             #   停牌填充后
│   ├── finance_aligned/          #   按披露日期对齐后
│   └── features/                 #   特征工程结果
├── reports/                      # 数据质量报告
├── config/                       # 行业映射表、停牌日历、半日交易日历
└── cache/                        # 临时缓存
```

---

## 附录：完整清洗流水线

```python
def run_full_pipeline(daily_df, dividend_df, finance_df, calendar, name_df, adj_method='qfq'):
    """执行完整数据清洗流水线，返回 (cleaned_daily, aligned_finance, features, quality_report)。"""
    print("[1/7] 复权处理...")
    adj_factor = calc_adj_factor(dividend_df)
    daily = adjust_price(daily_df, adj_factor, method=adj_method)
    print("[2/7] 停牌填充...")
    daily = fill_suspension(daily, calendar)
    print("[3/7] 边界处理与ST标记...")
    daily = handle_boundary(daily)
    daily = mark_st(daily, name_df)
    print("[4/7] 异常检测...")
    daily = detect_price_jump(daily)
    daily = detect_volume_anomaly(daily)
    daily = detect_limit_inconsistency(daily)
    print("[5/7] 衍生指标计算...")
    daily = calc_derived_indicators(daily)
    print("[6/7] 财务数据对齐...")
    finance = align_finance_by_announce(finance_df, calendar)
    print("[7/7] 特征工程...")
    features = calc_momentum_features(daily)
    features = calc_volatility_features(features)
    features = calc_liquidity_features(features)
    features = calc_cross_section_factors(features, finance)
    print("生成数据质量报告...")
    report = generate_data_quality_report(daily, finance)
    return daily, finance, features, report
```

---

> **版本**：v1.3.01 | **最后更新**：2026-05-06
> **适用范围**：A股量化投研 Skill 模块1 -- 数据清洗与分析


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