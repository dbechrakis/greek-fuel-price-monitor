"""One time: copy the loaded files and the champion model out of Databricks, without the SQL warehouse."""
import json, os, sys, urllib.parse, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from fuelmon.databricks import normalise_host
host = normalise_host(os.environ["DATABRICKS_HOST"]); tok = os.environ["DATABRICKS_TOKEN"].strip()
def get(path):
    req = urllib.request.Request(host + path, headers={"Authorization": "Bearer " + tok})
    for i in range(4):
        try:
            with urllib.request.urlopen(req, timeout=120) as r: return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or i == 3:
                print("HTTP", e.code, path.split("?")[0], e.read()[:200]); raise SystemExit(1)
def ls(d):
    out, tokn = [], None
    while True:
        q = "?page_size=1000" + ("&page_token=" + urllib.parse.quote(tokn) if tokn else "")
        a = json.loads(get("/api/2.0/fs/directories" + urllib.parse.quote(d) + q) or b"{}")
        out += a.get("contents", []); tokn = a.get("next_page_token")
        if not tokn: return out
root = "/Volumes/workspace/fuel/landing"; files = []
for e in ls(root):
    if e.get("is_directory"):
        sub = [f for f in ls(e["path"].rstrip("/")) if not f.get("is_directory")]
        print(e["path"], len(sub), sum(f.get("file_size", 0) for f in sub)); files += sub
out = Path("export")
def one(f):
    p = out / f["path"][len(root) + 1:]; p.parent.mkdir(parents=True, exist_ok=True)
    b = get("/api/2.0/fs/files" + urllib.parse.quote(f["path"])); assert len(b) == f["file_size"], f["path"]; p.write_bytes(b)
with ThreadPoolExecutor(8) as ex: list(ex.map(one, files))
print("files", len(files))
if "--model" in sys.argv:
    os.environ["DATABRICKS_HOST"] = host
    import joblib, mlflow, sklearn
    from mlflow import MlflowClient
    from fuelmon.retrain import champion_info
    name = "workspace.fuel.price_forecast"; c = MlflowClient()
    v, kind, to = champion_info(c, name, "champion")
    m = mlflow.sklearn.load_model(f"models:/{name}@champion"); joblib.dump(m, out / "champion.joblib")
    print("model", v, kind, to, type(m).__name__, sklearn.__version__)
    (out / "champion.json").write_text(json.dumps({"version": str(v), "kind": kind, "trained_to": str(to), "sklearn": sklearn.__version__}))
