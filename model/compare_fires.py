"""Does satellite fire data improve the model? Same tests, with and without fire features.
Run `python model/pipeline.py --dump` first. Writes out/fire_comparison.json (RMSE, µg/m³)."""
import sys, numpy as np, pandas as pd
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent)); import pipeline as P
import json
df = pd.read_parquet(P.DATA / 'features.parquet'); y = df.pm25.to_numpy()
allf = [c for c in df.columns if c not in ("time","pm25","lat","lon","station","site","cell")]
fire = [c for c in allf if c.startswith('fire_')]; base = [c for c in allf if c not in fire]
small = ['fire_upwind_frp_24h', 'fire_n_50km_72h', 'fire_n_150km_72h', 'fire_frp_15km_24h']
block = (df.lat/.02).round().astype(int).astype(str)+'_'+(df.lon/.02).round().astype(int).astype(str)
ub = np.array(sorted(block.unique())); fold = block.map(dict(zip(ub, np.random.default_rng(7).permutation(len(ub)) % 5))).to_numpy()
cut = df.time.quantile(.8); tr, te = (df.time<=cut).to_numpy(), (df.time>cut).to_numpy()
spring = df.time.dt.month.isin([2,3,4]).to_numpy()
def rm(a,b): return round(float(np.sqrt(np.mean((a-b)**2))),2)
res = {}
for name, F in (('no fire', base), ('small fire set', base+small), ('all fire', base+fire)):
    pb = np.zeros(len(df))
    for k in range(5): pb[fold==k] = P.predict(P.fit(df[fold!=k], F), df[fold==k], F)
    pt = P.predict(P.fit(df[tr], F), df[te], F)
    res[name] = {"spatial": rm(y, pb), "spatial_feb_apr": rm(y[spring], pb[spring]), "time_split": rm(y[te], pt)}
    print(f"{name:15} spatial {rm(y,pb):6}  spatial Feb-Apr {rm(y[spring],pb[spring]):6}  time-split {rm(y[te],pt):6}", flush=True)
json.dump(res, open(P.OUT / 'fire_comparison.json', 'w'), indent=1)
