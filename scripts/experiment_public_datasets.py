# -*- coding: utf-8 -*-
"""
公开工业数据集离线实验（不联网推理，仅读取本地数据文件）
====================================================
用途：为「智能设备运维管理系统」补充可复现的公开数据集实验，回应“实验是否只用仿真数据”的质疑。

实验 1：UCI AI4I 2020 Predictive Maintenance（真实产线旋转设备表格数据）
  - 数据：ai-service/llm_finetune/data/external/ai4i2020/ai4i2020.csv
  - 任务：五类故障（TWF/HDF/PWF/OSF/RNF）汇总后的二分类故障预测
  - 划分：分层 80% 训练 / 20% 测试（seed=42）
  - 对比：逻辑回归（标准化 + 类别权重平衡） vs 随机森林（类别权重平衡） vs 规则阈值基线
  - 指标：Accuracy / Precision / Recall / F1 / ROC-AUC / PR-AUC / 混淆矩阵

实验 2：NASA C-MAPSS FD001 涡扇发动机退化仿真公开基准
  - 数据：ai-service/llm_finetune/data/external/cmapss/{train_FD001,test_FD001,RUL_FD001}.txt
  - 任务：基于 30 周期传感器滑动窗口预测剩余使用寿命 RUL（回归，训练标签截断 125 周期）
  - 划分：按发动机编号天然隔离（100 台训练 / 100 台测试，测试只取每台最后窗口）
  - 对比：岭回归基线 vs 随机森林回归（窗口统计特征：均值/标准差/末值/斜率）
  - 指标：MAE / RMSE / R² / ±10、±15、±20 周期命中率 / RUL<=30 风险识别 F1 与 ROC-AUC

用法（项目根目录）：
  .runtime\\venv\\Scripts\\python.exe -X utf8 scripts\\experiment_public_datasets.py
  .runtime\\venv\\Scripts\\python.exe -X utf8 scripts\\experiment_public_datasets.py --dataset ai4i
输出：
  docs/experiments/public_datasets_metrics.json
"""
import argparse
import csv
import json
import math
import time
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score, mean_absolute_error,
                             mean_squared_error, precision_score, r2_score, recall_score,
                             roc_auc_score, average_precision_score)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "ai-service" / "llm_finetune" / "data" / "external"
OUT_FILE = BASE_DIR / "docs" / "experiments" / "public_datasets_metrics.json"
SEED = 42


def _round(v, n=4):
    if v is None:
        return None
    if isinstance(v, (int, np.integer)):
        return int(v)
    if math.isnan(float(v)) or math.isinf(float(v)):
        return None
    return round(float(v), n)


# --------------------------------------------------------------------------- AI4I 2020
def _load_ai4i(path: Path):
    rows = []
    with path.open("r", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            rows.append(r)
    type_map = {"L": 0, "M": 1, "H": 2}
    X, y = [], []
    for r in rows:
        air = float(r["Air temperature [K]"])
        proc = float(r["Process temperature [K]"])
        rpm = float(r["Rotational speed [rpm]"])
        torque = float(r["Torque [Nm]"])
        wear = float(r["Tool wear [min]"])
        t = type_map.get(r["Type"].strip(), 0)
        power = torque * rpm * 2.0 * math.pi / 60.0  # 功率近似 W
        temp_diff = proc - air
        X.append([
            air, proc, rpm, torque, wear,
            1.0 if t == 0 else 0.0, 1.0 if t == 1 else 0.0, 1.0 if t == 2 else 0.0,
            power, temp_diff,
        ])
        y.append(int(r["Machine failure"]))
    return np.asarray(X, dtype=float), np.asarray(y, dtype=int)


def _stratified_split_idx(y, test_ratio=0.2, seed=SEED):
    rng = np.random.RandomState(seed)
    train_idx, test_idx = [], []
    for cls in (0, 1):
        idx = np.where(y == cls)[0]
        rng.shuffle(idx)
        n_test = int(round(len(idx) * test_ratio))
        test_idx.extend(idx[:n_test].tolist())
        train_idx.extend(idx[n_test:].tolist())
    rng.shuffle(train_idx)
    rng.shuffle(test_idx)
    return np.asarray(train_idx), np.asarray(test_idx)


def _binary_metrics(y_true, y_pred, y_prob):
    tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
    return {
        "accuracy": _round(accuracy_score(y_true, y_pred), 4),
        "precision": _round(precision_score(y_true, y_pred, zero_division=0), 4),
        "recall": _round(recall_score(y_true, y_pred, zero_division=0), 4),
        "f1": _round(f1_score(y_true, y_pred, zero_division=0), 4),
        "rocAuc": _round(roc_auc_score(y_true, y_prob), 4),
        "prAuc": _round(average_precision_score(y_true, y_prob), 4),
        "confusionMatrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
    }


def run_ai4i(csv_path: Path):
    X, y = _load_ai4i(csv_path)
    tr, te = _stratified_split_idx(y, 0.2, SEED)
    Xtr, Xte, ytr, yte = X[tr], X[te], y[tr], y[te]
    feature_names = [
        "air_temp_K", "process_temp_K", "rot_speed_rpm", "torque_Nm", "tool_wear_min",
        "type_L", "type_M", "type_H", "power_est_W", "temp_diff_K",
    ]

    models = {
        "logistic_regression": make_pipeline(
            StandardScaler(),
            LogisticRegression(max_iter=3000, class_weight="balanced", random_state=SEED),
        ),
        "random_forest": RandomForestClassifier(
            n_estimators=300, max_depth=16, min_samples_leaf=2,
            class_weight="balanced_subsample", random_state=SEED, n_jobs=-1,
        ),
    }
    results = {}
    for name, model in models.items():
        t0 = time.time()
        model.fit(Xtr, ytr)
        prob = model.predict_proba(Xte)[:, 1]
        pred = (prob >= 0.5).astype(int)
        m = _binary_metrics(yte, pred, prob)
        m["trainTimeMs"] = int((time.time() - t0) * 1000)
        results[name] = m

    # 规则阈值基线：按 UCI 官方失效机理文档给出的物理阈值近似
    # OSF: 刀具磨损 >= 200 min 且类型 L/M/H（L 阈值 200、M/H 240 的公开说明采用 200/240）
    # HDF: 温差 < 8.6 K 且转速 < 1380 rpm；PWF: 功率 < 3500W 或 > 9000W
    rule_pred, rule_prob = [], []
    for row in Xte:
        air, proc, rpm, torque, wear = row[0], row[1], row[2], row[3], row[4]
        t = "L" if row[5] == 1 else ("M" if row[6] == 1 else "H")
        power = row[8]
        osf = wear >= 200 if t == "L" else wear >= 240
        hdf = (proc - air) < 8.6 and rpm < 1380
        pwf = power < 3500 or power > 9000
        rule_pred.append(1 if (osf or hdf or pwf) else 0)
        rule_prob.append(min(1.0, max(0.0, (0.5 if osf else 0.0) + (0.3 if hdf else 0.0) + (0.2 if pwf else 0.0))))
    rule_m = _binary_metrics(yte, np.asarray(rule_pred), np.asarray(rule_prob))
    results["rule_threshold_baseline"] = rule_m

    return {
        "datasetId": "UCI AI4I 2020 Predictive Maintenance",
        "sourceUrl": "https://archive.ics.uci.edu/dataset/601/ai4i+2020+predictive+maintenance+dataset",
        "license": "CC BY 4.0",
        "dataFile": "ai-service/llm_finetune/data/external/ai4i2020/ai4i2020.csv",
        "task": "二分类故障预测（Machine failure = TWF|HDF|PWF|OSF|RNF）",
        "samples": int(len(y)),
        "positives": int(y.sum()),
        "positiveRate": _round(float(y.mean()), 4),
        "features": feature_names,
        "split": {
            "method": "按类别分层随机 80/20 划分（seed=42）",
            "trainSamples": int(len(ytr)),
            "testSamples": int(len(yte)),
            "trainPositives": int(ytr.sum()),
            "testPositives": int(yte.sum()),
        },
        "models": results,
        "bestModel": max(("logistic_regression", "random_forest"),
                         key=lambda k: results[k]["rocAuc"]),
        "runAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": "公开真实产线数据集；仅用于离线算法验证，不替换系统 12 维运行时模型（两者特征口径不同）。",
    }


# --------------------------------------------------------------------------- C-MAPSS FD001
def _load_cmapss_file(path: Path):
    arr = np.loadtxt(path, dtype=float)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    return arr  # 列：unit, cycle, 3 op settings, 21 sensors


def _window_features(seq: np.ndarray, window: int = 30):
    """seq: [T, F] 返回窗口统计特征：mean/std/last/slope。"""
    w = seq[-window:]
    t = np.arange(len(w), dtype=float)
    t = t - t.mean()
    slope = (t[:, None] * (w - w.mean(axis=0, keepdims=True))).sum(axis=0) / max(1e-9, (t * t).sum())
    return np.concatenate([w.mean(axis=0), w.std(axis=0), w[-1], slope])


def _cmapss_features_and_labels(arr, sensor_cols, window=30, max_rul=125, train=True):
    feats, labels, groups = [], [], []
    for unit in np.unique(arr[:, 0]):
        seq = arr[arr[:, 0] == unit]
        seq = seq[np.argsort(seq[:, 1])]
        sensors = seq[:, sensor_cols]
        if train:
            max_cycle = seq[:, 1].max()
            for end in range(window - 1, len(seq)):  # end 为窗口最后一行索引
                rul = min(max_rul, max_cycle - seq[end, 1])
                feats.append(_window_features(sensors[: end + 1], window))
                labels.append(float(rul))
                groups.append(int(unit))
        else:
            feats.append(_window_features(sensors, window))
            labels.append(0.0)  # 测试集标签外部给出
            groups.append(int(unit))
    return np.asarray(feats, dtype=float), np.asarray(labels, dtype=float), np.asarray(groups, dtype=int)


def _reg_metrics(y_true, y_pred):
    err = np.abs(y_true - y_pred)
    return {
        "mae": _round(mean_absolute_error(y_true, y_pred), 3),
        "rmse": _round(math.sqrt(mean_squared_error(y_true, y_pred)), 3),
        "r2": _round(r2_score(y_true, y_pred), 4),
        "within10": _round(float((err <= 10).mean()), 4),
        "within15": _round(float((err <= 15).mean()), 4),
        "within20": _round(float((err <= 20).mean()), 4),
        "meanBias": _round(float((y_pred - y_true).mean()), 3),
    }


def run_cmapss(dir_path: Path):
    train = _load_cmapss_file(dir_path / "train_FD001.txt")
    test = _load_cmapss_file(dir_path / "test_FD001.txt")
    rul_true = np.loadtxt(dir_path / "RUL_FD001.txt", dtype=float).reshape(-1)
    # 只用训练集选特征列：去掉常数列（标准差≈0），与文献常用的 14 个有效传感器一致
    all_sensor_cols = list(range(5, 26))
    stds = train[:, all_sensor_cols].std(axis=0)
    sensor_cols = [c for c, s in zip(all_sensor_cols, stds) if s > 1e-6]
    window = 30
    max_rul = 125
    Xtr, ytr, gtr = _cmapss_features_and_labels(train, sensor_cols, window, max_rul, train=True)
    Xte, _, _ = _cmapss_features_and_labels(test, sensor_cols, window, max_rul, train=False)

    # 训练集内部再按发动机 80/20 划分验证（不参与最终测试调参，仅报告稳定性）
    train_units = np.unique(train[:, 0]).astype(int)
    rng = np.random.RandomState(SEED)
    rng.shuffle(train_units)
    val_units = set(train_units[:20].tolist())
    val_mask = np.isin(gtr, list(val_units))
    tr_mask = ~val_mask

    models = {
        "ridge_baseline": make_pipeline(StandardScaler(), Ridge(alpha=10.0)),
        "random_forest": RandomForestRegressor(
            n_estimators=200, max_depth=18, min_samples_leaf=4, random_state=SEED, n_jobs=-1
        ),
    }
    results = {}
    for name, model in models.items():
        t0 = time.time()
        model.fit(Xtr[tr_mask], ytr[tr_mask])
        val_pred = np.clip(model.predict(Xtr[val_mask]), 0, None)
        test_pred = np.clip(model.predict(Xte), 0, None)
        m = _reg_metrics(rul_true, test_pred)
        m["valMae"] = _round(mean_absolute_error(ytr[val_mask], val_pred), 3)
        m["valRmse"] = _round(math.sqrt(mean_squared_error(ytr[val_mask], val_pred)), 3)
        m["trainTimeMs"] = int((time.time() - t0) * 1000)
        # 风险分类（RUL<=30）辅助指标
        y_bin = (rul_true <= 30).astype(int)
        p_bin = (test_pred <= 30).astype(int)
        if len(set(y_bin.tolist())) > 1:
            m["risk30Precision"] = _round(precision_score(y_bin, p_bin, zero_division=0), 4)
            m["risk30Recall"] = _round(recall_score(y_bin, p_bin, zero_division=0), 4)
            m["risk30F1"] = _round(f1_score(y_bin, p_bin, zero_division=0), 4)
            m["risk30Auc"] = _round(roc_auc_score(y_bin, 1.0 - np.clip(test_pred, 0, 130) / 130.0), 4)
        results[name] = m

    return {
        "datasetId": "NASA C-MAPSS Turbofan Engine Degradation Simulation (FD001)",
        "sourceUrl": "https://data.nasa.gov/dataset/C-MAPSS-Turbofan-Engine-Degradation-Simulation-Data-/",
        "mirrorUrl": "https://github.com/edwardzjl/CMAPSSData",
        "license": "NASA Open Data（公开基准数据；引用时注明 NASA PCoE）",
        "dataFiles": "ai-service/llm_finetune/data/external/cmapss/",
        "task": "剩余使用寿命 RUL 回归（训练标签截断 125 周期，测试集按官方 RUL_FD001 评估）",
        "trainTrajectories": int(len(np.unique(train[:, 0]))),
        "testTrajectories": int(len(np.unique(test[:, 0]))),
        "windowCycles": window,
        "maxRulCap": max_rul,
        "validSensors": [f"s{c - 4}" for c in sensor_cols],
        "featureCount": int(Xtr.shape[1]),
        "trainWindows": int(Xtr.shape[0]),
        "trainSplit": {"trainWindows": int(tr_mask.sum()), "valWindows": int(val_mask.sum()),
                       "note": "按发动机编号分组，验证集 20 台、训练集 80 台"},
        "testSamples": int(Xte.shape[0]),
        "testRulRange": {"min": float(rul_true.min()), "max": float(rul_true.max()),
                         "mean": _round(float(rul_true.mean()), 2)},
        "models": results,
        "bestModel": min(("ridge_baseline", "random_forest"), key=lambda k: results[k]["mae"]),
        "runAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": "公开退化仿真基准（非真实航发试车数据），用于 RUL 回归算法对比；与系统 Java 侧 12 维规则特征模型独立。",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", choices=["all", "ai4i", "cmapss"], default="all")
    ap.add_argument("--out", default=str(OUT_FILE))
    args = ap.parse_args()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    existing = {}
    if out_path.exists():
        try:
            existing = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    if args.dataset in ("all", "ai4i"):
        print("[AI4I] training ...")
        existing["ai4i2020"] = run_ai4i(DATA_DIR / "ai4i2020" / "ai4i2020.csv")
        print("[AI4I] done:", json.dumps(existing["ai4i2020"]["models"], ensure_ascii=False))
    if args.dataset in ("all", "cmapss"):
        print("[C-MAPSS] training ...")
        existing["cmapss_fd001"] = run_cmapss(DATA_DIR / "cmapss")
        print("[C-MAPSS] done:", json.dumps(existing["cmapss_fd001"]["models"], ensure_ascii=False))
    existing.setdefault("meta", {})
    existing["meta"]["script"] = "scripts/experiment_public_datasets.py"
    existing["meta"]["seed"] = SEED
    existing["meta"]["offline"] = True
    existing["meta"]["generatedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
    out_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    print("written:", out_path)


if __name__ == "__main__":
    main()
