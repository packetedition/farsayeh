import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.module import model_utils


MODEL_PATH = Path(__file__).resolve().parent.parent / "model_weights" / "model_bundle_with_wind.joblib"
bundle = model_utils.load_bundle(MODEL_PATH)

print("Model features:", bundle["features"])
print("Classes:", bundle["class_names"])

features = {
    "bdod": 100.0,
    "cec": 150.0,
    "cfvo": 100.0,
    "clay": 150.0,
    "ocs": 10.0,
    "sand": 700.0,
    "silt": 150.0,
    "soc": 80.0,
    "wind_mean": 8.0,
    "wind_p95": 18.0,
    "wind_frac_gt6": 0.85,
    "wind_frac_gt8": 0.65,
    "wind_jja": 10.0,
    "rh_mean": 15.0,
    "rh_jja": 8.0
}
result = model_utils.predict_one(bundle, features)
print("-------------------------- \n")
for key, value in result.items():
    print(f"{key}: {value}")

# --------------------------

# pred_class: 0
# pred_name: negligible
# p_negligible: 0.788080307749353
# p_low: 0.11604965837420492
# p_high: 0.05952334399635008
# p_very_high: 0.03634668988009203
# expected_class: 0.34413641600718115
# out_of_training_range: wind_p95
