import sys;OUT=sys.argv[1]
import json,numpy as np,pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor as H
from sklearn.linear_model import Ridge
o=pd.DataFrame(json.load(open('obs.json')),columns=['t','y']); o.t=pd.to_datetime(o.t,utc=True).dt.floor('h')
o=o[(o.y>0)&(o.y<800)].groupby('t').y.mean()
def L(f):
    h=json.load(open(f))['hourly']; d=pd.DataFrame(h); d.index=pd.to_datetime(d.pop('time'),utc=True); return d
c=L('cams.json'); m=L('met.json').drop(columns='boundary_layer_height'); X=c.join(m)
r=np.deg2rad(X.pop('wind_direction_10m')); X['u']=X.wind_speed_10m*np.sin(r); X['v']=X.wind_speed_10m*np.cos(r)
for k in ['pm2_5','wind_speed_10m','precipitation','temperature_2m','aerosol_optical_depth']: X[k+'_24']=X[k].rolling(24,min_periods=12).mean()
loc=X.index+pd.Timedelta(hours=6); X['hs']=np.sin(2*np.pi*loc.hour/24);X['hc']=np.cos(2*np.pi*loc.hour/24)
X['ds']=np.sin(2*np.pi*loc.dayofyear/365.25);X['dc']=np.cos(2*np.pi*loc.dayofyear/365.25)
X=X.round(4)  # rolling sums differ in the last digits between pandas and JavaScript
D=X.join(o.rename('y'),how='inner').dropna(); print('overlap',len(D),D.index[0],D.index[-1]); print(D.y.resample('QS').agg(['count','mean']).round(0).T.to_string())
F=[k for k in D if k!='y']
def aqi(x):
    b=[0,9,35.4,55.4,125.4,225.4,325.4];a=[0,50,100,150,200,300,500]; return np.interp(x,b,a)
def cat(x): return np.digitize(x,[9.05,35.45,55.45,125.45,225.45])
def sc(n,y,p): 
    print(f'  {n:26s} MAE {np.abs(p-y).mean():5.1f}  bias {(p-y).mean():+6.1f}  RMSE {np.sqrt(((p-y)**2).mean()):5.1f}  r {np.corrcoef(p,y)[0,1]:.2f}  category right {np.mean(cat(p)==cat(y)):.0%}')
def run(tr,te,n):
    print(n,'train',len(tr),'test',len(te)); y=te.y.values
    old=o[o.index<tr.index[-1]]; old=old[(old.index<te.index[0])|(old.index>te.index[-1])]; ol=old.index+pd.Timedelta(hours=6)
    cl=old.groupby([ol.month,ol.hour]).mean(); tl=te.index+pd.Timedelta(hours=6)
    C=np.array([cl.get((a,b),np.nan) for a,b in zip(tl.month,tl.hour)])
    sc('raw CAMS',y,te.pm2_5.values); sc('usual for month and hour',y,C)
    k=tr.y.mean()/tr.pm2_5.mean(); sc('CAMS scaled',y,te.pm2_5.values*k)
    mu,sd=tr[F].mean(),tr[F].std(); g=Ridge(10).fit((tr[F]-mu)/sd,np.log(tr.y)); sc('linear',y,np.exp(g.predict((te[F]-mu)/sd)))
    ps=[H(loss='absolute_error',max_iter=300,learning_rate=.04,max_leaf_nodes=15,min_samples_leaf=80,l2_regularization=5,random_state=s,max_features=.5).fit(tr[F],np.log(tr.y)).predict(te[F]) for s in range(3)]
    G=np.exp(np.mean(ps,0)); sc('gradient boosting',y,G); sc('boosting + usual, averaged',y,(G+C)/2)
    print('   daily means:'); d=pd.DataFrame(dict(y=y,p=G,c=te.pm2_5.values,k=C),index=te.index).resample('D').mean().dropna(); sc('raw CAMS',d.y,d.c); sc('usual',d.y,d.k); sc('gradient boosting',d.y,d.p)

gap=pd.Timedelta(days=7); T=lambda s:pd.Timestamp(s,tz='UTC')
def fit(tr): return H(loss='absolute_error',max_iter=220,learning_rate=.06,max_leaf_nodes=10,min_samples_leaf=80,l2_regularization=5,random_state=0,max_features=.5).fit(tr[F],np.log(tr.y))
A=(D[D.index<T('2024-07-01')-gap],D[D.index>=T('2024-07-01')]); B=(D[D.index<T('2023-10-01')-gap],D[(D.index>=T('2023-10-01'))&(D.index<T('2024-06-01'))])
R=[]
for n,(tr,te) in dict(A=A,B=B).items():
    p=pd.Series(np.exp(fit(tr).predict(te[F])),te.index); d=pd.DataFrame(dict(y=te.y,p=p,c=te.pm2_5)); g=d.resample('D'); dd=g.mean()[g.size()>=18]
    print(n); sc('small model hourly',d.y,d.p); sc('raw hourly',d.y,d.c); sc('small model daily',dd.y,dd.p); sc('raw daily',dd.y,dd.c); R.append((d,dd))
q=lambda d:np.quantile(np.log(d.y/d.p),[.1,.5,.9])
for a,b in((0,1),(1,0)):
    for i,n in enumerate(('hourly','daily')):
        z=q(R[a][i]); t=R[b][i]; l=np.log(t.y/t.p); print('range from',a,'tested on',b,n,'covers',f'{np.mean((l>=z[0])&(l<=z[2])):.0%}','median shift',round(float(np.exp(z[1])),2))
zz=[q(pd.concat([R[0][i],R[1][i]])) for i in(0,1)]; print('pooled ratios',[np.exp(z).round(2).tolist() for z in zz])
M=fit(D); trees=[]
for it in M._predictors:
    n=it[0].nodes; trees.append([[int(x['feature_idx']),float(x['num_threshold']),int(x['left']),int(x['right'])] if not x['is_leaf'] else [round(float(x['value']),6)] for x in n])
dm=lambda i,c:[float(np.abs(R[i][1][c]-R[i][1].y).mean().round(1)),float(np.mean(cat(R[i][1][c])==cat(R[i][1].y)).round(2))]
model=dict(features=F,base=float(np.ravel(M._baseline_prediction)[0]),trees=trees,hourly=[float(np.exp(zz[0][0])),float(np.exp(zz[0][2]))],daily=[float(np.exp(zz[1][0])),float(np.exp(zz[1][2]))],trainedOn=[str(D.index[0].date()),str(D.index[-1].date()),len(D)],
 tests=[dict(period=n,days=len(R[i][1]),dailyErrorOurs=dm(i,'p')[0],dailyErrorUncorrected=dm(i,'c')[0],categoryRightOurs=dm(i,'p')[1],categoryRightUncorrected=dm(i,'c')[1]) for i,n in enumerate(['2024-07 to 2025-03','2023-10 to 2024-05'])])
open(OUT+'/src/model.json','w').write(json.dumps(model,separators=(',',':')))
ix=D.sample(300,random_state=1); json.dump(dict(rows=ix[F].values.tolist(),want=np.exp(M.predict(ix[F])).tolist()),open(OUT+'/test/parity.json','w'))
# a raw input window so the test also checks feature building
w=c.join(m).loc['2024-01-10':'2024-01-13'];json.dump(dict(time=[t.strftime('%Y-%m-%dT%H:%M') for t in w.index],**{k:w[k].tolist() for k in w}),open(OUT+'/test/window.json','w'))
wx=X.loc['2024-01-12':'2024-01-13'];json.dump([[t.strftime('%Y-%m-%dT%H:%M'),float(v)] for t,v in zip(wx.index,np.exp(M.predict(wx[F])))],open(OUT+'/test/window-want.json','w'))
