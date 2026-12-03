---
topic_id: 17364
title: "prediction-model.md（配套3）"
url: https://forum.trae.cn/t/topic/17364
created: 2026-05-13T06:31:03.470Z
---

# 预测建模与选股择时 -- 详细技术规范

> **所属模块**：模块3 | **版本**：v2.0.0 | **最后更新**：2026-05-13
> **前置依赖**：`data-pipeline.md`（数据清洗规范）、`a-share-constraints.md`（A股交易规则）

---

## 1. 预测目标定义

所有预测任务必须明确预测窗口 N（1/5/20个交易日），不同窗口对应不同交易频率和成本约束。

### 1.1 方向预测（二分类）

**目标**：预测标的在未来 N 日是否上涨（`return_{t+N} > 0`）。

```python
import numpy as np
import pandas as pd
from sklearn.metrics import (accuracy_score, precision_score,
                             recall_score, f1_score, roc_auc_score)

def build_direction_target(close: pd.Series, n: int = 5) -> pd.Series:
    """构建方向预测目标：未来N日涨跌标签。末尾n个为NaN。"""
    future_return = close.shift(-n) / close - 1
    return (future_return > 0).astype(int)

def evaluate_direction(y_true: np.ndarray, y_prob: np.ndarray,
                       threshold: float = 0.5) -> dict:
    """评估方向预测模型，返回 accuracy/precision/recall/F1/AUC。"""
    y_pred = (y_prob >= threshold).astype(int)
    return {
        "accuracy":  accuracy_score(y_true, y_pred),
        "precision": precision_score(y_true, y_pred, zero_division=0),
        "recall":    recall_score(y_true, y_pred, zero_division=0),
        "f1":        f1_score(y_true, y_pred, zero_division=0),
        "auc":       roc_auc_score(y_true, y_prob) if len(np.unique(y_true)) > 1 else np.nan,
    }
```

| 指标 | 含义 | 合格阈值 |
|------|------|----------|
| Accuracy | 整体正确率 | > 0.53（需显著高于随机） |
| Precision | 预测为涨且实际涨的比例 | > 0.55 |
| F1 | Precision与Recall的调和均值 | > 0.52 |
| AUC | 概率排序能力 | > 0.55 |

### 1.2 幅度预测（分位数回归）

**目标**：预测未来 N 日收益率的条件分布分位数（10%/25%/50%/75%/90%）。

```python
from sklearn.metrics import mean_pinball_loss

def build_return_target(close: pd.Series, n: int = 5) -> pd.Series:
    """构建收益率目标：未来N日对数收益率。"""
    return np.log(close.shift(-n) / close)

def evaluate_quantile(y_true: np.ndarray, y_quantile: np.ndarray,
                      quantile: float) -> dict:
    """评估分位数预测，返回 pinball_loss 和 coverage。"""
    pb_loss = mean_pinball_loss(y_true, y_quantile, alpha=quantile)
    coverage = np.mean(y_true <= y_quantile)
    return {"quantile": quantile, "pinball_loss": pb_loss,
            "coverage": coverage, "coverage_deviation": abs(coverage - quantile)}
```

| 指标 | 含义 | 合格标准 |
|------|------|----------|
| Pinball Loss | 分位数回归损失，越小越好 | 低于中位数基准 |
| Coverage | 实际值低于预测分位数的比例 | 偏离目标分位数 < 5% |

### 1.3 风险预测（回归）

**目标**：预测未来 N 日的波动率、最大回撤概率、VaR。

```python
def build_volatility_target(close: pd.Series, n: int = 20) -> pd.Series:
    """构建波动率目标：未来N日已实现波动率（年化）。"""
    future_ret = np.log(close.shift(-1) / close)
    future_vol = future_ret.rolling(window=n).std().shift(-n)
    return future_vol * np.sqrt(252)

def evaluate_risk(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    """评估风险预测（回归任务），返回 RMSE/MAE/MAPE/R2。"""
    residuals = y_true - y_pred
    return {
        "rmse": np.sqrt(np.mean(residuals ** 2)),
        "mae":  np.mean(np.abs(residuals)),
        "r2":   1 - np.sum(residuals**2) / np.sum((y_true - y_true.mean())**2),
    }
```

### 1.4 排名预测（横截面排序）

**目标**：预测横截面上所有标的的收益排名，用于选股排序。

```python
from scipy.stats import spearmanr

def evaluate_rank_by_date(y_true: pd.DataFrame, y_pred: pd.DataFrame) -> dict:
    """按日期分组计算IC序列及ICIR。y_true/y_pred 索引为(日期, 股票)。"""
    ic_series = y_true.groupby(level=0).apply(
        lambda g: spearmanr(g, y_pred.loc[g.index])[0])
    return {
        "ic_mean": ic_series.mean(),
        "ic_std":  ic_series.std(),
        "icir":    ic_series.mean() / (ic_series.std() + 1e-8),
        "ic_positive_ratio": (ic_series > 0).mean(),
    }
```

| 指标 | 含义 | 合格阈值 |
|------|------|----------|
| IC (Spearman) | 预测值与真实值的相关系数 | 均值 > 0.03 |
| Rank IC | 排序后相关系数 | 均值 > 0.03 |
| ICIR | IC均值/IC标准差 | > 0.5 |

---

## 2. 防未来函数与泄露硬规则

> **这是本模块最重要的章节。任何违反以下规则的模型输出均视为无效。**

### 2.1 核心原则

**所有特征在 t 时刻的值，必须仅使用 t 时刻及之前可获得的公开数据计算。** "可获得"指数据已经官方发布或市场可观测，而非数据所属的报告期。

### 2.2 特征构造规则

```python
# ✅ 正确：只使用当前及历史数据
df["ma20"] = df["close"].rolling(20).mean()
df["momentum_20d"] = df["close"] / df["close"].shift(20) - 1
df["volume_ratio"] = df["volume"] / df["volume"].rolling(20).mean()

# ❌ 错误：shift(-n) 使用了未来数据
# df["leaked"] = df["close"].shift(-5) / df["close"] - 1
```

### 2.3 财务数据对齐规则

**必须按披露日期（announcement_date）对齐，严禁按报告期（report_period）对齐。**

```python
def align_financial_by_announcement(financial_df: pd.DataFrame,
                                    trade_calendar: pd.Series) -> pd.DataFrame:
    """按披露日期对齐财务数据。financial_df 须含 stock_code/report_period/announcement_date。"""
    required = {"stock_code", "report_period", "announcement_date"}
    missing = required - set(financial_df.columns)
    if missing:
        raise ValueError(f"财务数据缺少必要列: {missing}")

    financial_df = financial_df.copy()
    financial_df["eff_date"] = financial_df["announcement_date"].apply(
        lambda d: trade_calendar[trade_calendar <= d].index.max()
        if d <= trade_calendar.index.max() else pd.NaT)

    return financial_df.set_index(["stock_code", "eff_date"]).groupby(level=0).ffill()

# ❌ 错误：按报告期直接合并（一季报在1月1日就"可用"，但实际4月底才披露）
# merged = price_df.merge(financial_df, left_on="date", right_on="report_period")
```

### 2.4 技术指标规则

所有技术指标必须只使用当前及历史K线数据。若在开盘前生成信号，当日 open/close 均不可用，应使用前一日的完整数据。

### 2.5 时间切分与交叉验证

**必须按时间顺序切分，严禁随机打乱。必须用 TimeSeriesSplit，严禁 KFold。**

```python
from sklearn.model_selection import TimeSeriesSplit

def get_time_split(df: pd.DataFrame, date_col: str = "date",
                   n_splits: int = 5, test_ratio: float = 0.2):
    """时间序列划分：返回 (cv_splits, (final_train, final_test))。"""
    df = df.sort_values(date_col).reset_index(drop=True)
    tscv = TimeSeriesSplit(n_splits=n_splits)
    cv_splits = [(df.iloc[tr], df.iloc[va]) for tr, va in tscv.split(df)]
    split_pt = int(len(df) * (1 - test_ratio))
    return cv_splits, (df.iloc[:split_pt], df.iloc[split_pt:])

# ❌ 严禁使用
# from sklearn.model_selection import KFold, train_test_split
# train_test_split(df, test_size=0.2, shuffle=True)   # 随机打乱！
# KFold(n_splits=5, shuffle=True)                       # 随机打乱！
```

### 2.6 目标定义规则

预测目标必须是未来值，且在特征构造时不可见。最后 N 行因无未来目标而丢弃。

### 2.7 特征验证清单

每个特征上线前必须通过以下检查：

```python
def validate_feature_no_leakage(df: pd.DataFrame, feature_col: str) -> dict:
    """验证单个特征是否存在未来函数泄露。"""
    result = {"feature": feature_col, "passed": True, "issues": []}
    # 检查：特征与未来收益异常高相关 → 可能泄露
    if "future_return_5d" in df.columns:
        corr = df[feature_col].corr(df["future_return_5d"])
        if abs(corr) > 0.3:
            result["passed"] = False
            result["issues"].append(f"与未来5日收益相关系数={corr:.4f}，可能存在泄露")
    # 检查：有效区间内NaN比例
    series = df[feature_col]
    first_valid, last_valid = series.first_valid_index(), series.last_valid_index()
    if first_valid is not None and last_valid is not None:
        valid_seg = series.loc[first_valid:last_valid]
        nan_ratio = valid_seg.isna().mean()
        if nan_ratio > 0.05:
            result["issues"].append(f"有效区间内NaN比例={nan_ratio:.2%}，需检查")
    # 人工填写项
    result["data_source"] = "需人工填写"
    result["calc_timestamp"] = "需人工填写"
    return result
```

---

## 3. 模型层配置

### 3.1 LightGBM 基准模型（首选）

```python
import lightgbm as lgb

def get_lgbm_default_params(task: str = "classification") -> dict:
    """LightGBM 默认参数。task: 'classification' 或 'regression'。"""
    return {
        "objective": "binary" if task == "classification" else "regression",
        "metric": "auc" if task == "classification" else "rmse",
        "boosting_type": "gbdt", "num_leaves": 31, "learning_rate": 0.05,
        "feature_fraction": 0.8, "bagging_fraction": 0.8, "bagging_freq": 5,
        "min_child_samples": 50, "reg_alpha": 0.1, "reg_lambda": 1.0,
        "verbose": -1, "n_jobs": -1, "seed": 42,
    }

def train_lgbm(X_train, y_train, X_val, y_val, task="classification", params=None):
    """训练 LightGBM，含早停。"""
    if params is None:
        params = get_lgbm_default_params(task)
    train_data = lgb.Dataset(X_train, label=y_train)
    val_data = lgb.Dataset(X_val, label=y_val, reference=train_data)
    return lgb.train(params, train_data, num_boost_round=1000, valid_sets=[val_data],
                     callbacks=[lgb.early_stopping(50), lgb.log_evaluation(100)])
```

**调参建议**：
- 样本量 < 5000：减小 `num_leaves`（15~31），增大 `min_child_samples`（100~300）
- 样本量 > 50000：可增大 `num_leaves`（31~127）
- 特征数 > 100：增大 `reg_alpha`（0.1~1.0）
- 类别不平衡：设置 `scale_pos_weight = 负样本数 / 正样本数`

### 3.2 逻辑回归（L2正则化）

适用于特征数较少、需要强可解释性的场景。

```python
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline

def build_logistic_regression(C: float = 1.0) -> Pipeline:
    """逻辑回归管道（含标准化）。C越小正则化越强，搜索范围 [0.01, 0.1, 1.0, 10.0]。"""
    return Pipeline([
        ("scaler", StandardScaler()),
        ("model", LogisticRegression(C=C, penalty="l2", solver="lbfgs",
                                     max_iter=1000, class_weight="balanced", random_state=42)),
    ])
```

### 3.3 岭回归

适用于回归任务（收益预测、波动率预测）。

```python
from sklearn.linear_model import Ridge, RidgeCV

def build_ridge_regression(alpha: float = 1.0) -> Pipeline:
    """岭回归管道。alpha 越大正则化越强。"""
    return Pipeline([("scaler", StandardScaler()), ("model", Ridge(alpha=alpha))])

def build_ridge_cv() -> Pipeline:
    """带LOO交叉验证的岭回归。"""
    return Pipeline([("scaler", StandardScaler()),
                     ("model", RidgeCV(alphas=[0.01, 0.1, 1.0, 10.0, 100.0]))])
```

### 3.4 ARIMA / Prophet（时间序列基线）

适用于宏观指标、市场整体趋势等单变量时间序列预测。

```python
from statsmodels.tsa.arima.model import ARIMA

def fit_arima(series: pd.Series, order: tuple = (5, 1, 0),
              forecast_steps: int = 5) -> dict:
    """拟合ARIMA并预测，返回 forecast / conf_int / model。"""
    fitted = ARIMA(series, order=order).fit()
    forecast = fitted.forecast(steps=forecast_steps)
    conf_int = fitted.get_forecast(steps=forecast_steps).conf_int()
    return {"forecast": forecast.values,
            "conf_int": (conf_int.iloc[:, 0].values, conf_int.iloc[:, 1].values),
            "model": fitted}
```

### 3.5 LSTM / Transformer（谨慎使用）

> **警告**：深度学习模型在A股短周期预测中极易过拟合。仅在以下条件**同时满足**时考虑：
> 1. 样本量 > 100,000  2. 特征维度 > 50  3. 已充分验证LightGBM基线  4. 有严格正则化方案

```python
import torch.nn as nn

class LSTMModel(nn.Module):
    """LSTM预测模型（谨慎使用）。正则化：Dropout 0.3~0.5、梯度裁剪 max_norm=1.0、早停 patience=10。"""
    def __init__(self, input_dim: int, hidden_dim: int = 64,
                 num_layers: int = 2, dropout: float = 0.3):
        super().__init__()
        self.lstm = nn.LSTM(input_dim, hidden_dim, num_layers,
                            dropout=dropout if num_layers > 1 else 0, batch_first=True)
        self.fc = nn.Sequential(nn.Dropout(dropout), nn.Linear(hidden_dim, 1))

    def forward(self, x):
        lstm_out, _ = self.lstm(x)
        return self.fc(lstm_out[:, -1, :]).squeeze(-1)
```

### 3.6 模型选择决策树

```
数据量判断
├── < 1,000 样本       → 逻辑回归 / 岭回归（简单模型，强正则化）
├── 1,000 ~ 50,000     → LightGBM（默认）/ 逻辑回归（需可解释性）
├── 50,000 ~ 500,000   → LightGBM（首选）/ LSTM（需满足4个前提条件）
└── > 500,000          → LightGBM（首选）/ Transformer（需满足4个前提条件）

任务类型判断
├── 方向预测（分类）    → LightGBM > 逻辑回归
├── 幅度预测（回归）    → LightGBM > 岭回归
├── 排名预测（排序）    → LightGBM (lambdarank) > 岭回归
├── 波动率预测          → GARCH > 岭回归 > LightGBM
└── 宏观趋势           → ARIMA/Prophet > LightGBM
```

---

## 4. 模型组合策略

### 4.1 因子打分 + 模型校准

先用传统因子得分排序，再用机器学习模型校准因子权重。

```python
def factor_scoring_with_ml_calibration(df: pd.DataFrame, factor_cols: list,
                                        model, top_n: int = 50) -> pd.DataFrame:
    """因子打分 + ML校准：横截面Z-score标准化 → ML预测 → 综合得分 → Top N。"""
    for col in factor_cols:
        df[f"{col}_zscore"] = df.groupby("date")[col].transform(
            lambda x: (x - x.mean()) / (x.std() + 1e-8))

    feature_cols = [f"{c}_zscore" for c in factor_cols]
    df["ml_score"] = model.predict(df[feature_cols])
    df["factor_score"] = df[feature_cols].mean(axis=1)
    df["final_score"] = 0.4 * df["factor_score"] + 0.6 * df["ml_score"]
    df["rank"] = df.groupby("date")["final_score"].rank(ascending=False)
    return df[df["rank"] <= top_n]
```

### 4.2 模型信号 + 风控过滤 + 组合优化

```python
def signal_to_portfolio(signals: pd.DataFrame, risk_constraints: dict) -> pd.DataFrame:
    """信号 → 风控过滤 → 权重优化。"""
    filtered = signals.copy()
    # 过滤：信号强度门槛
    filtered = filtered[filtered["signal_score"] >= risk_constraints.get("min_signal_score", 0.6)]
    # 过滤：预期收益覆盖交易成本
    filtered = filtered[filtered["pred_return"] >= risk_constraints.get("min_expected_return", 0.02)]
    # 过滤：最大持仓数
    filtered = filtered.groupby("date").head(risk_constraints.get("max_holdings", 30))
    # 权重：信号强度加权，单票上限10%
    def calc_weights(g):
        raw = g["signal_score"].values / g["signal_score"].sum()
        w = np.minimum(raw, risk_constraints.get("max_single_weight", 0.10))
        g["weight"] = w / w.sum()
        return g
    return filtered.groupby("date", group_keys=False).apply(calc_weights)
```

### 4.3 集成方法

```python
def ensemble_predictions(predictions: dict, method: str = "simple_avg",
                         weights: dict = None) -> np.ndarray:
    """集成多模型预测。method: simple_avg / weighted_avg / stacking。"""
    stacked = np.column_stack(list(predictions.values()))
    if method == "simple_avg":
        return stacked.mean(axis=1)
    elif method == "weighted_avg":
        w = np.array([weights[n] for n in predictions]); w /= w.sum()
        return (stacked * w).sum(axis=1)
    elif method == "stacking":
        raise NotImplementedError("Stacking需在训练阶段通过OOF方式完成，严禁推理时直接调用。")

def build_stacking_oof(model_fns: dict, X, y, meta_model, n_splits: int = 5):
    """OOF方式构建Stacking（防过拟合）。model_fns: {名称: 模型工厂函数}。"""
    tscv = TimeSeriesSplit(n_splits=n_splits)
    oof_meta = np.zeros((len(X), len(model_fns)))
    for train_idx, val_idx in tscv.split(X):
        for col_idx, (name, fn) in enumerate(model_fns.items()):
            m = fn().fit(X.iloc[train_idx], y.iloc[train_idx])
            oof_meta[val_idx, col_idx] = m.predict_proba(X.iloc[val_idx])[:, 1] \
                if hasattr(m, "predict_proba") else m.predict(X.iloc[val_idx])
    meta_model.fit(oof_meta, y)
    return meta_model, oof_meta
```

---

## 5. 可解释性输出

### 5.1 全局特征重要性

```python
def get_feature_importance_gbm(model: lgb.Booster, feature_names: list) -> pd.DataFrame:
    """LightGBM gain-based 特征重要性，按降序排列含累计占比。"""
    imp = model.feature_importance(importance_type="gain")
    df = pd.DataFrame({"feature": feature_names, "importance_gain": imp})
    df = df.sort_values("importance_gain", ascending=False).reset_index(drop=True)
    df["importance_pct"] = df["importance_gain"] / df["importance_gain"].sum() * 100
    df["importance_cum_pct"] = df["importance_pct"].cumsum()
    return df

def get_permutation_importance(model, X_val, y_val, n_repeats: int = 5) -> pd.DataFrame:
    """排列重要性（模型无关），通过打乱单特征观察性能下降。"""
    from sklearn.inspection import permutation_importance
    result = permutation_importance(model, X_val, y_val, n_repeats=n_repeats,
                                    random_state=42, scoring="roc_auc")
    return pd.DataFrame({"feature": X_val.columns,
                         "importance_mean": result.importances_mean,
                         "importance_std": result.importances_std}
                        ).sort_values("importance_mean", ascending=False).reset_index(drop=True)
```

### 5.2 局部解释（SHAP值）

```python
import shap

def get_shap_explanation(model, X_explain: pd.DataFrame) -> pd.DataFrame:
    """计算SHAP值，返回按影响排序的解释表（含特征值、SHAP贡献）。"""
    explainer = shap.TreeExplainer(model)
    sv = explainer.shap_values(X_explain)
    if isinstance(sv, list): sv = sv[1]  # 二分类取正类
    return pd.DataFrame({"feature": X_explain.columns,
                         "feature_value": X_explain.iloc[0].values,
                         "shap_value": sv[0],
                         "impact": np.abs(sv[0])}).sort_values("impact", ascending=False)

def format_prediction_explanation(code: str, name: str, pred_prob: float,
                                   expl_df: pd.DataFrame, top_k: int = 5) -> str:
    """格式化单股预测解释，必须附带 top 正/负贡献因子。"""
    pos = expl_df.nlargest(top_k, "shap_value")
    neg = expl_df.nsmallest(top_k, "shap_value")
    lines = [f"## {code} {name} 预测解释", f"**预测上涨概率**: {pred_prob:.1%}", "",
             f"### Top {top_k} 正贡献因子", "| 因子 | 当前值 | SHAP贡献 |",
             "|------|--------|----------|"]
    for _, r in pos.iterrows():
        lines.append(f"| {r['feature']} | {r['feature_value']:.4f} | +{r['shap_value']:.4f} |")
    lines += ["", f"### Top {top_k} 负贡献因子", "| 因子 | 当前值 | SHAP贡献 |",
              "|------|--------|----------|"]
    for _, r in neg.iterrows():
        lines.append(f"| {r['feature']} | {r['feature_value']:.4f} | {r['shap_value']:.4f} |")
    return "\n".join(lines)
```

---

## 6. 信号到交易落地

### 6.1 信号阈值设定

```python
class SignalThresholds:
    """信号触发阈值配置。"""
    min_confidence: float = 0.6          # 预测上涨概率门槛
    min_expected_return: float = 0.015   # 期望收益门槛（覆盖交易成本）
    max_predicted_volatility: float = 0.40  # 预测波动率上限（年化）
    signal_expiry_days: int = 3          # 信号有效期
    min_signals_per_rebalance: int = 5   # 每日最少信号数

def check_signal_thresholds(pred_prob, expected_return, predicted_vol, t: SignalThresholds):
    """检查信号是否满足所有阈值，返回各项检查结果和综合判定。"""
    checks = {"confidence_ok": pred_prob >= t.min_confidence,
              "return_ok": expected_return >= t.min_expected_return,
              "volatility_ok": predicted_vol <= t.max_predicted_volatility}
    checks["all_pass"] = all(checks.values())
    return checks
```

### 6.2 仓位函数

```python
def calc_position_size(confidence: float, risk_budget: float,
                       max_dd_limit: float, current_dd: float,
                       max_single_pos: float = 0.10,
                       base_position: float = 0.05) -> float:
    """基于 置信度 x 风险 x 回撤约束 的仓位计算。

    confidence_factor: (confidence-0.5)*2 映射到 [0,1]
    dd_factor: 回撤越接近极限仓位越小，接近极限时→0
    risk_factor: 风险预算约束
    """
    conf_f = max(0, min(1, (confidence - 0.5) * 2))
    dd_f = max(0, 1 - current_dd / max_dd_limit) if max_dd_limit > 0 else 1
    risk_f = min(1.0, risk_budget / base_position) if base_position > 0 else 1
    pos = base_position * conf_f * dd_f * risk_f
    return round(max(0, min(pos, max_single_pos)), 4)
```

### 6.3 冲突处理规则

优先级（从高到低）：风控硬约束 > 新闻/事件冲突 > 集中度约束 > 模型信号。

```python
def resolve_conflicts(signal: dict, news_sentiment: float,
                      risk_check: dict, concentration: float,
                      max_concentration: float = 0.25) -> dict:
    """处理信号与外部信息的冲突。"""
    action, reasons = "execute", []
    # 风控硬约束（不可违反）
    if not risk_check.get("all_pass", True):
        action, reasons = "block", [f"风控未通过: {risk_check}"]
    # 模型 vs 新闻矛盾
    sig_dir = 1 if signal["pred_prob"] > 0.5 else -1
    news_dir = 1 if news_sentiment > 0.3 else (-1 if news_sentiment < -0.3 else 0)
    if sig_dir and news_dir and sig_dir != news_dir:
        if action == "execute": action = "reduce"
        reasons.append(f"模型方向={sig_dir}, 新闻={news_sentiment:.2f}, 降权50%")
        signal["adjusted_weight"] = signal.get("weight", 1.0) * 0.5
    # 集中度超限
    if concentration > max_concentration:
        if action == "execute": action = "reduce"
        reasons.append(f"行业集中度={concentration:.1%}超限, 减仓")
        signal["adjusted_weight"] = signal.get("weight", 1.0) * 0.5
    return {"action": action, "reasons": reasons, "signal": signal}
```

### 6.4 止损止盈规则

```python
class StopRules:
    """止损止盈配置。"""
    fixed_stop_loss: float = -0.08       # 固定止损 -8%
    fixed_take_profit: float = 0.20      # 固定止盈 +20%
    atr_stop_multiplier: float = 2.0     # ATR止损倍数
    atr_period: int = 14                 # ATR周期
    trailing_stop_pct: float = 0.06      # 跟踪止损（从高点回撤6%）
    max_holding_days: int = 60           # 最大持仓天数

def check_stop_conditions(entry_price, current_price, highest_price,
                           atr, holding_days, rules: StopRules) -> dict:
    """检查止损止盈，返回 {triggered, type, reason}。"""
    pnl = (current_price - entry_price) / entry_price
    if pnl <= rules.fixed_stop_loss:
        return {"triggered": True, "type": "stop_loss", "reason": f"固定止损, 亏损{pnl:.1%}"}
    if pnl >= rules.fixed_take_profit:
        return {"triggered": True, "type": "take_profit", "reason": f"固定止盈, 盈利{pnl:.1%}"}
    if current_price <= entry_price - rules.atr_stop_multiplier * atr:
        return {"triggered": True, "type": "atr_stop", "reason": "ATR止损触发"}
    trailing = highest_price * (1 - rules.trailing_stop_pct)
    if current_price <= trailing and highest_price > entry_price:
        return {"triggered": True, "type": "trailing_stop", "reason": "跟踪止损触发"}
    if holding_days >= rules.max_holding_days:
        return {"triggered": True, "type": "time_stop", "reason": f"持仓{holding_days}天达上限"}
    return {"triggered": False, "type": "none", "reason": "未触发"}
```

---

## 7. 模型监控与迭代

### 7.1 漂移检测

```python
def detect_model_drift(ic_series: pd.Series, sharpe_series: pd.Series,
                       lookback: int = 3, decay_threshold: float = 0.30) -> dict:
    """IC/夏普连续3期下降>30%触发WARNING。"""
    alerts = []
    for name, series in [("IC", ic_series), ("SHARPE", sharpe_series)]:
        if len(series) >= lookback:
            recent = series.iloc[-lookback:]
            decline = (recent.iloc[0] - recent.iloc[-1]) / (abs(recent.iloc[0]) + 1e-8)
            if decline > decay_threshold:
                alerts.append({"type": f"{name}_DRIFT", "severity": "WARNING",
                               "detail": f"{name}连续{lookback}期下降{decline:.1%}"})
    return {"is_drifting": len(alerts) > 0, "alerts": alerts,
            "current_ic": ic_series.iloc[-1] if len(ic_series) else np.nan,
            "current_sharpe": sharpe_series.iloc[-1] if len(sharpe_series) else np.nan}
```

### 7.2 定期重训练（走动训练）

```python
def walk_forward_retrain(df, feature_cols, target_col, model_fn,
                          retrain_freq: str = "M", min_train: int = 1000):
    """按月度滚动重训练。返回每次重训练的预测和性能。"""
    results, dates = [], pd.date_range(df.index.min(), df.index.max(), freq=retrain_freq)
    for i in range(len(dates) - 1):
        tr = df[df.index < dates[i]]
        te = df[(df.index >= dates[i]) & (df.index < dates[i + 1])]
        if len(tr) < min_train or len(te) == 0: continue
        m = model_fn().fit(tr[feature_cols], tr[target_col])
        pred = m.predict_proba(te[feature_cols])[:, 1] if hasattr(m, "predict_proba") \
               else m.predict(te[feature_cols])
        results.append({"retrain_date": dates[i], "n_train": len(tr),
                        "n_test": len(te), "predictions": pred, "y_true": te[target_col].values})
    return pd.DataFrame(results)
```

### 7.3 A/B测试

```python
def ab_test_models(model_a, model_b, X_test, y_test, metric_fn) -> dict:
    """新旧模型并行对比。返回分数、提升比例和建议。"""
    pred_a = model_a.predict_proba(X_test)[:, 1] if hasattr(model_a, "predict_proba") \
             else model_a.predict(X_test)
    pred_b = model_b.predict_proba(X_test)[:, 1] if hasattr(model_b, "predict_proba") \
             else model_b.predict(X_test)
    sa, sb = metric_fn(y_test, pred_a), metric_fn(y_test, pred_b)
    imp = (sb - sa) / (abs(sa) + 1e-8)
    return {"model_a_score": sa, "model_b_score": sb, "improvement_pct": imp * 100,
            "recommendation": "adopt_b" if imp > 0.05 else ("keep_a" if imp < -0.02 else "continue_test")}
```

### 7.4 退役标准

```python
def check_model_retirement(perf_df: pd.DataFrame,
                           consecutive_loss_months: int = 2) -> dict:
    """退役条件（满足任一即退役）：连续2个月样本外亏损 / IC均值<0.01 / 连续3月跑输基准。"""
    alerts = []
    # 连续亏损检查
    monthly_ret = perf_df.groupby(perf_df["date"].dt.to_period("M"))["return"].sum()
    losses = 0
    for r in monthly_ret.iloc[::-1]:
        if r < 0: losses += 1
        else: break
    if losses >= consecutive_loss_months:
        alerts.append({"type": "CONSECUTIVE_LOSS", "severity": "CRITICAL",
                       "detail": f"连续{losses}个月亏损，建议退役"})
    # IC检查
    if "ic" in perf_df.columns:
        recent_ic = perf_df["ic"].tail(60)
        if recent_ic.mean() < 0.01:
            alerts.append({"type": "LOW_IC", "severity": "WARNING",
                           "detail": f"近60日IC均值={recent_ic.mean():.4f}"})
    # 跑输基准检查
    if "benchmark_return" in perf_df.columns:
        excess = perf_df["return"] - perf_df["benchmark_return"]
        monthly_exc = excess.groupby(perf_df["date"].dt.to_period("M")).sum()
        under = sum(1 for e in monthly_exc.iloc[::-1] if e < 0)
        # 计算连续跑输月数
        consecutive_under = 0
        for e in monthly_exc.iloc[::-1]:
            if e < 0: consecutive_under += 1
            else: break
        if consecutive_under >= 3:
            alerts.append({"type": "UNDERPERFORM", "severity": "WARNING",
                           "detail": f"连续{consecutive_under}个月跑输基准"})
    should_retire = any(a["severity"] == "CRITICAL" for a in alerts)
    return {"should_retire": should_retire, "alerts": alerts,
            "recommendation": "立即退役，切换备用模型" if should_retire
                              else "继续观察" if alerts else "模型运行正常"}
```

---

## 附录：完整预测流水线

```python
def full_prediction_pipeline(df, feature_cols, target_col, task="classification"):
    """完整流水线：特征验证 → 时间划分 → 训练 → 评估 → 可解释性。"""
    # Step 1: 特征验证
    report = pd.DataFrame([validate_feature_no_leakage(df, c) for c in feature_cols])
    failed = report[~report["passed"]]["feature"].tolist()
    if failed: raise ValueError(f"特征验证失败: {failed}")

    # Step 2: 时间划分
    _, (train, test) = get_time_split(df)

    # Step 3: 训练
    model = train_lgbm(train[feature_cols], train[target_col],
                       test[feature_cols], test[target_col], task)

    # Step 4: 评估
    if task == "classification":
        pred = model.predict(test[feature_cols])
        metrics = evaluate_direction(test[target_col].values, pred)
    else:
        pred = model.predict(test[feature_cols])
        metrics = evaluate_risk(test[target_col].values, pred)

    # Step 5: 可解释性
    importance = get_feature_importance_gbm(model, feature_cols)
    print("Top 10 特征重要性:\n", importance.head(10).to_string())

    return {"model": model, "metrics": metrics, "feature_importance": importance}
```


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