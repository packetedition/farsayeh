import numpy as np, pandas as pd, joblib

def load_bundle(path):
    return joblib.load(path)

def predict_table(bundle, df, model="model_calibrated"):
    cols = bundle["features"]
    miss = [c for c in cols if c not in df.columns]
    if miss:
        raise ValueError(f"missing input features: {miss}")
    X = df[cols].astype("float64")
    if not np.isfinite(X.to_numpy()).all():
        raise ValueError("NaN/inf in input features")
    proba = bundle[model].predict_proba(X)
    names = bundle["class_names"]
    out = pd.DataFrame({"pred_class": proba.argmax(1)}, index=df.index)
    out["pred_name"] = out["pred_class"].map(lambda k: names[int(k)])
    for k in range(proba.shape[1]):
        out[f"p_{names[k]}"] = proba[:, k]
    out["expected_class"] = proba @ np.arange(proba.shape[1])
    lo = np.array([bundle["train_ranges"][c][0] for c in cols]); hi = np.array([bundle["train_ranges"][c][1] for c in cols])
    bad = (X.to_numpy() < lo) | (X.to_numpy() > hi)
    out["out_of_training_range"] = [",".join(np.array(cols)[b]) for b in bad]
    return out

def predict_one(bundle, feats, model="model_calibrated"):
    return predict_table(bundle, pd.DataFrame([feats]), model).iloc[0].to_dict()
