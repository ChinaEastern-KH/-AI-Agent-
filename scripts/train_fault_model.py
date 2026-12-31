# -*- coding: utf-8 -*-
"""
P1 设备故障预测与 RUL 模型训练/实验脚本（本地离线，不依赖外部服务）。

背景与诚实边界：
- 当前种子库只有单次快照 device_metric 与工单记录，缺少连续遥测历史与逐时刻故障标签；
  因此本脚本基于遥测模拟器的正常/劣化/突变规律，构建可复现的“半合成物理仿真”带标签样本
  （1200 台次设备 × 最近 12 小时 1~12 个遥测点），用于跑通特征工程、训练、评价与模型导出全流程。
- 后续接入真实遥测并积累故障工单标签后，只需替换 `build_dataset()` 的数据来源，特征与训练代码不变。

输出：
  backend/src/main/resources/models/fault_model.json   后端推理使用的模型系数/标准化参数/指标
  docs/experiments/fault_model_metrics.json            实验报告数据（同模型卡）

用法（项目根目录，Windows PowerShell）：
  .\\.runtime\\venv\\Scripts\\python.exe scripts\\train_fault_model.py
  .\\.runtime\\venv\\Scripts\\python.exe scripts\\train_fault_model.py --samples 2000 --seed 2026
"""
import argparse
import json
import math
import os
from datetime import datetime

import numpy as np
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import accuracy_score, f1_score, mean_absolute_error, mean_squared_error, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

FEATURES = [
    ("metricMaxRatio", "指标最大逼近度", "所有匹配阈值指标中，最新读数相对警告阈值的风险比最大值（>=1 表示已达阈值）"),
    ("metricAvgRatio", "指标平均逼近度", "所有匹配阈值指标最新风险比的平均值"),
    ("metricExceedRatio", "超阈值指标占比", "最新读数已达/超过警告阈值的指标占比"),
    ("trendSlopeDaily", "劣化趋势斜率", "近 72h 遥测风险比最小二乘斜率折算到 24h，取各指标最大劣化值，截断 [-1,1]"),
    ("volatility", "指标波动率", "近 72h 各指标风险比的标准差/均值，取平均，截断 [0,1]"),
    ("thresholdMargin", "阈值安全余量", "1 - 最大风险比，越接近 0 越靠近阈值，负值表示已超阈值，截断 [-1,1]"),
    ("maintenanceRemainingDays", "维保剩余天数", "距下次维保剩余天数，截断 [0,180]"),
    ("maintenanceOverdueDays", "维保逾期天数", "维保已逾期天数，截断 [0,180]"),
    ("faultFreq30dNorm", "近30天故障频次", "近 30 天非预防性工单数 / 12，截断 [0,1]"),
    ("runHoursRatio", "运行时长占比", "累计运行小时 / 20000，截断 [0,1.5]"),
    ("abnormalScore", "当前异常状态", "维修中 0.6 + 未处理严重预警数 × 0.4，截断 [0,1]"),
    ("sampleCoverage", "遥测样本覆盖度", "每个指标最近 72h 平均遥测点数 / 12，截断 [0,1]"),
]


def _clip(x, lo, hi):
    return max(lo, min(hi, x))


def compute_features(ratios, maintenance_remaining_days, maintenance_overdue_days, fault_freq_30d,
                     run_hours, abnormal_score, sample_coverage, trend_slope_daily=None, volatility=None):
    """与后端 RiskFeatureService 保持同一套特征定义。ratios: list of per-metric risk ratio series (list[float])"""
    if not ratios:
        return None
    latest = [s[-1] for s in ratios if s]
    if not latest:
        return None
    max_ratio = max(latest)
    avg_ratio = sum(latest) / len(latest)
    exceed = sum(1 for r in latest if r >= 1.0) / len(latest)
    if trend_slope_daily is None:
        slopes = []
        for s in ratios:
            if len(s) >= 2:
                x = np.arange(len(s), dtype=float)
                # 每个点相隔 1h，最近点在最后；斜率（风险比/天）= 每步斜率 * 24
                slope = float(np.polyfit(x, np.asarray(s, dtype=float), 1)[0]) * 24.0
                slopes.append(slope)
        trend_slope_daily = max(slopes) if slopes else 0.0
    if volatility is None:
        cvs = []
        for s in ratios:
            if len(s) >= 2:
                arr = np.asarray(s, dtype=float)
                mean = float(arr.mean())
                if mean > 0:
                    cvs.append(float(arr.std()) / mean)
        volatility = sum(cvs) / len(cvs) if cvs else 0.0
    margin = 1.0 - max_ratio
    return [
        round(_clip(max_ratio, 0.0, 3.0), 4),
        round(_clip(avg_ratio, 0.0, 3.0), 4),
        round(_clip(exceed, 0.0, 1.0), 4),
        round(_clip(trend_slope_daily, -1.0, 1.0), 4),
        round(_clip(volatility, 0.0, 1.0), 4),
        round(_clip(margin, -1.0, 1.0), 4),
        round(_clip(maintenance_remaining_days, 0.0, 180.0), 4),
        round(_clip(maintenance_overdue_days, 0.0, 180.0), 4),
        round(_clip(fault_freq_30d, 0.0, 1.0), 4),
        round(_clip(run_hours / 20000.0, 0.0, 1.5), 4),
        round(_clip(abnormal_score, 0.0, 1.0), 4),
        round(_clip(sample_coverage, 0.0, 1.0), 4),
    ]


def rule_risk_score(features):
    """与后端默认六因子评分（权重 35/10/15/20/10/10）对齐，用于规则基线对比。"""
    max_ratio, _, _, slope_daily, _, _, maint_remain, maint_overdue, fault_norm, run_ratio, abnormal, _ = features
    metric_score = _clip((max_ratio - 0.65) / 0.35, 0.0, 1.0) * 35.0
    # 后端趋势因子使用相邻两点单步恶化幅度 / 警告阈值 * 100 * 2；这里把日斜率折算为每小时单步
    step_worsen = max(0.0, slope_daily / 24.0)
    trend_score = min(10.0, step_worsen * 100.0 * 2.0)
    if maint_overdue > 0:
        maint_score = 15.0
    elif maint_remain <= 7:
        maint_score = 12.0
    elif maint_remain <= 30:
        maint_score = 8.0
    elif maint_remain <= 60:
        maint_score = 4.0
    else:
        maint_score = 0.0
    fault_score = min(20.0, fault_norm * 20.0)
    run_score = min(10.0, run_ratio * 10.0)
    abnormal_score = min(10.0, abnormal * 10.0)
    return metric_score + trend_score + maint_score + fault_score + run_score + abnormal_score


def build_episode(rng):
    """生成一个设备近 12h 的遥测片段与标签。
    场景：0=未来 72h 内不故障(右删失 RUL=720h)，1=24h 内故障，2=24~72h 故障。
    """
    scenario = int(rng.choice([0, 1, 2], p=[0.38, 0.32, 0.30]))
    if scenario == 0:
        fault_hours = 720.0
    elif scenario == 1:
        fault_hours = float(rng.uniform(1.0, 24.0))
    else:
        fault_hours = float(rng.uniform(24.5, 72.0))

    n_metrics = int(rng.integers(1, 4))
    n_points = int(rng.integers(2, 13))
    if scenario == 0 and rng.random() < 0.15:
        n_points = 1  # 模拟极少样本/快照回退
    # 维修/异常状态与故障场景有一定相关性，并保留噪声
    if scenario == 1:
        repairing = 1 if rng.random() < 0.55 else 0
        severe = int(rng.choice([0, 1, 2], p=[0.35, 0.4, 0.25]))
    elif scenario == 2:
        repairing = 1 if rng.random() < 0.2 else 0
        severe = int(rng.choice([0, 1], p=[0.7, 0.3]))
    else:
        repairing = 1 if rng.random() < 0.03 else 0
        severe = 0
    abnormal = _clip((0.6 if repairing else 0.0) + severe * 0.4, 0.0, 1.0)

    if scenario == 1:
        remaining = int(rng.integers(0, 60)) if rng.random() < 0.35 else int(rng.integers(5, 150))
        overdue = int(rng.integers(0, 45)) if rng.random() < 0.55 else 0
        if overdue > 0:
            remaining = 0
        fault_freq = float(rng.uniform(1.0, 9.0))
        run_hours = float(rng.uniform(6000.0, 19500.0))
    elif scenario == 2:
        remaining = int(rng.integers(0, 35)) if rng.random() < 0.45 else int(rng.integers(10, 120))
        overdue = int(rng.integers(0, 20)) if rng.random() < 0.25 else 0
        if overdue > 0:
            remaining = 0
        fault_freq = float(rng.uniform(0.0, 6.0))
        run_hours = float(rng.uniform(3000.0, 17000.0))
    else:
        remaining = int(rng.integers(20, 170))
        overdue = 0
        fault_freq = float(rng.uniform(0.0, 2.5))
        run_hours = float(rng.uniform(500.0, 15000.0))
    fault_freq_norm = _clip(fault_freq / 12.0, 0.0, 1.0)

    ratios = []
    for j in range(n_metrics):
        # 每个指标独立生成风险比轨迹；第 0 个指标是主劣化指标（概率衰减）
        is_primary = (j == 0)
        if scenario == 0:
            base_ratio = float(rng.uniform(0.35, 0.88))
            drift = float(rng.normal(0.0, 0.004))
            if rng.random() < 0.12:
                base_ratio = float(rng.uniform(0.55, 0.95))
                drift = float(rng.uniform(0.01, 0.04)) / 24.0
        elif scenario == 1:
            if is_primary:
                # 当前已接近阈值，故障将在 fault_hours 后达到约 1.05 风险比
                current_ratio = float(rng.uniform(0.78, 1.12))
                target = max(1.05, current_ratio + rng.uniform(0.02, 0.15))
                drift = (target - current_ratio) / max(0.5, fault_hours) / 24.0
                base_ratio = current_ratio
            else:
                base_ratio = float(rng.uniform(0.35, 0.85))
                drift = float(rng.normal(0.0, 0.003))
        else:
            if is_primary:
                current_ratio = float(rng.uniform(0.72, 1.0))
                target = 1.05
                drift = max(0.0002, (target - current_ratio) / fault_hours / 24.0)
                base_ratio = current_ratio
            else:
                base_ratio = float(rng.uniform(0.35, 0.8))
                drift = float(rng.normal(0.0, 0.003))
        series = []
        noise_scale = float(rng.uniform(0.008, 0.03))
        for t in range(n_points):
            # x 为负的过去小时；最近点 t=n_points-1 对应 x=0（当前）
            x = t - (n_points - 1)
            val = base_ratio + drift * x * 24.0 + float(rng.normal(0.0, noise_scale))
            # 少量突变/传感毛刺
            if rng.random() < 0.03:
                val += float(rng.uniform(0.25, 0.55))
            series.append(round(max(0.05, val), 4))
        ratios.append(series)

    coverage = _clip(np.mean([len(s) for s in ratios]) / 12.0, 0.0, 1.0)
    feats = compute_features(ratios, remaining, overdue, fault_freq_norm, run_hours, abnormal, coverage)
    label24 = 1 if fault_hours <= 24.0 else 0
    label72 = 1 if fault_hours <= 72.0 else 0
    return feats, label24, label72, fault_hours, scenario


def metrics_cls(y, proba, threshold=0.5):
    pred = (np.asarray(proba) >= threshold).astype(int)
    out = {
        "accuracy": round(float(accuracy_score(y, pred)), 4),
        "precision": round(float(precision_score(y, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y, pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y, pred, zero_division=0)), 4),
        "rocAuc": round(float(roc_auc_score(y, proba)), 4),
        "positiveRate": round(float(np.mean(y)), 4),
    }
    return out


def metrics_reg(y_true, y_pred):
    return {
        "mae": round(float(mean_absolute_error(y_true, y_pred)), 2),
        "rmse": round(float(math.sqrt(mean_squared_error(y_true, y_pred))), 2),
    }


def main():
    ap = argparse.ArgumentParser(description="训练设备故障预测与 RUL 模型并导出 JSON")
    ap.add_argument("--samples", type=int, default=1200)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="backend/src/main/resources/models/fault_model.json")
    ap.add_argument("--report", default="docs/experiments/fault_model_metrics.json")
    args = ap.parse_args()

    rng = np.random.default_rng(args.seed)
    X, y24, y72, rul, scen = [], [], [], [], []
    for _ in range(args.samples):
        f, l24, l72, h, sc = build_episode(rng)
        X.append(f)
        y24.append(l24)
        y72.append(l72)
        rul.append(h)
        scen.append(sc)
    X = np.asarray(X, dtype=float)
    y24 = np.asarray(y24, dtype=int)
    y72 = np.asarray(y72, dtype=int)
    rul = np.asarray(rul, dtype=float)
    scen = np.asarray(scen, dtype=int)

    idx = np.arange(args.samples)
    idx_train, idx_test = train_test_split(idx, test_size=0.2, random_state=args.seed, stratify=scen)
    scaler = StandardScaler().fit(X[idx_train])
    X_train = scaler.transform(X[idx_train])
    X_test = scaler.transform(X[idx_test])

    models = {}
    for key, y in (("fault24h", y24), ("fault72h", y72)):
        clf = LogisticRegression(max_iter=2000, C=1.0, random_state=args.seed)
        clf.fit(X_train, y[idx_train])
        proba = clf.predict_proba(X_test)[:, 1]
        m = metrics_cls(y[idx_test], proba)
        if key == "fault24h":
            # 平均预测提前量：真阳性样本距离故障的真实剩余小时均值（<=24h）
            tp = (y[idx_test] == 1) & (proba >= 0.5)
            m["meanLeadHours"] = round(float(np.mean(rul[idx_test][tp])), 2) if int(tp.sum()) > 0 else 0.0
        else:
            tp = (y[idx_test] == 1) & (proba >= 0.5)
            m["meanLeadHours"] = round(float(np.mean(rul[idx_test][tp])), 2) if int(tp.sum()) > 0 else 0.0
        models[key] = {
            "coefficients": [round(float(c), 6) for c in clf.coef_[0]],
            "intercept": round(float(clf.intercept_[0]), 6),
            "metrics": m,
        }

    ridge = Ridge(alpha=1.0, random_state=args.seed)
    ridge.fit(X_train, rul[idx_train])
    rul_pred = np.clip(ridge.predict(X_test), 0.0, 8760.0)
    models["rul"] = {
        "coefficients": [round(float(c), 6) for c in ridge.coef_],
        "intercept": round(float(ridge.intercept_), 6),
        "metrics": metrics_reg(rul[idx_test], rul_pred),
    }

    # 规则加权基线（同一测试集，默认权重 35/10/15/20/10/10）
    rule_scores = np.asarray([rule_risk_score(f) for f in X[idx_test]])
    baseline24 = metrics_cls(y24[idx_test], (rule_scores >= 55.0).astype(int))
    baseline72 = metrics_cls(y72[idx_test], (rule_scores >= 35.0).astype(int))
    # 规则 RUL 基线：仅用维保剩余天数 * 24 小时（截断 720h），作为工程经验基线
    baseline_rul = np.clip(X[idx_test, 6] * 24.0, 0.0, 720.0)
    baseline = {
        "fault24h": baseline24,
        "fault72h": baseline72,
        "rul": metrics_reg(rul[idx_test], baseline_rul),
        "rule": "指标逼近>=? 六因子权重 35/10/15/20/10/10；24h 阈值 55 分，72h 阈值 35 分；RUL 基线=min(维保剩余天数×24,720)",
    }

    comparison = {
        "rocAucGain24h": round(models["fault24h"]["metrics"]["rocAuc"] - baseline24["rocAuc"], 4),
        "f1Gain24h": round(models["fault24h"]["metrics"]["f1"] - baseline24["f1"], 4),
        "rocAucGain72h": round(models["fault72h"]["metrics"]["rocAuc"] - baseline72["rocAuc"], 4),
        "f1Gain72h": round(models["fault72h"]["metrics"]["f1"] - baseline72["f1"], 4),
        "maeImproveRul": round(baseline["rul"]["mae"] - models["rul"]["metrics"]["mae"], 2),
        "rmseImproveRul": round(baseline["rul"]["rmse"] - models["rul"]["metrics"]["rmse"], 2),
    }

    feature_mat = []
    for i, (key, label, desc) in enumerate(FEATURES):
        feature_mat.append({
            "key": key, "label": label, "description": desc,
            "mean": round(float(scaler.mean_[i]), 6), "scale": round(float(scaler.scale_[i]), 6),
        })

    artifact = {
        "modelVersion": "fault-risk-logreg-v1",
        "trainedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "algorithm": "LogisticRegression(fault24h/fault72h) + Ridge(rul)",
        "framework": f"scikit-learn {__import__('sklearn').__version__}",
        "dataset": {
            "name": "physics-simulated telemetry episodes (半合成物理仿真样本)",
            "description": "按遥测模拟器 normal/degrade/spike 规律生成本地可复现样本；当前种子库缺少连续遥测历史，标签为仿真故障时域，待真实遥测积累后可替换数据源重新训练。",
            "samples": int(args.samples),
            "trainSamples": int(len(idx_train)),
            "testSamples": int(len(idx_test)),
            "seed": args.seed,
            "featureCount": len(FEATURES),
            "positive24h": int(y24.sum()),
            "positive72h": int(y72.sum()),
            "label": "未来24h/72h内是否故障（二分类）；RUL=距离故障剩余小时（>72h 不故障样本右删失为720h）",
            "split": "80/20 分层随机划分（按故障场景分层）",
        },
        "features": feature_mat,
        "models": models,
        "ruleBaseline": baseline,
        "comparison": comparison,
    }

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    os.makedirs(os.path.dirname(args.report), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(artifact, f, ensure_ascii=False, indent=2)
    with open(args.report, "w", encoding="utf-8") as f:
        json.dump(artifact, f, ensure_ascii=False, indent=2)

    print(f"训练完成：样本 {args.samples}（训练 {len(idx_train)} / 测试 {len(idx_test)}），特征 {len(FEATURES)} 维")
    print("fault24h model :", models["fault24h"]["metrics"])
    print("fault72h model :", models["fault72h"]["metrics"])
    print("rul model      :", models["rul"]["metrics"])
    print("rule baseline  :", baseline["fault24h"], baseline["fault72h"], baseline["rul"])
    print("comparison     :", comparison)
    print("已写入:", args.out, "|", args.report)


if __name__ == "__main__":
    main()
