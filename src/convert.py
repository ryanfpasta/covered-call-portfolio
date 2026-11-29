import json,re,sys
d=json.load(open(sys.argv[1] if len(sys.argv)>1 else 'catalog-raw.json'))
C=d['cols']
def rng(s):
    n=[float(x) for x in re.findall(r'\d+(?:\.\d+)?',s or '')]
    return round(sum(n)/len(n),1) if n else None
def money(s):
    if not s: return None
    if s=='At-The-Money': return 0.0
    if 'OTM' in s or 'ATM' in s: return rng(s)
    return None
def lev(on,s):
    if not on: return 0
    n=re.findall(r'\d+',s or ''); return float(n[0]) if n else None
out=[]
for r in d['funds']:
    f=dict(zip(C,r))
    cur='USD' if f['tradedIn']=='$USD' else 'CAD'
    out.append(dict(ticker=f['ticker'],name=f['name'],provider=f['provider'],exchange=f['exchange'],
      category=f['sectors'].split('|')[0] if f['sectors'] else '',sectors=[s for s in f['sectors'].split('|') if s],
      strategy=f['strategyType'],currency=cur,currencyHedging=f['currencyHedging'],
      price=f['price'],prevClose=f['prevClose'],wkHigh=f['wkHigh'],wkLow=f['wkLow'],
      distributionYield=f['yield'],mer=f['mer'],aum=round(f['aumM']*1e6) if f['aumM'] is not None else None,aumCurrency=f['aumCurrency'] or 'CAD',
      coverage=rng(f['callWritePct']) if f['callWritePct'] not in (None,'Flexible','Aggressive') else None,coverageText=f['callWritePct'] or '',
      moneyness=f['callStyle'] or '',moneynessOtmPct=money(f['callStyle']),
      leverage=lev(f['leverage'],f['leveragePct']),leverageText=(f['leveragePct'] if f['leverage'] else 'None'),
      frequency=f['distFreq'],latestDist=f['latestDist'],distStreak=f['distStreak'],inception=f['inception'],holdingsCount=f['holdings'],
      website=f['website'],shares=None,
      url='https://coveredcalldirectory.com/ca/etf/'+f['ticker'].lower().replace('.','-'),
      distributions=sorted([dict(exDate=a,payDate=b,amount=c,projected=bool(p)) for a,b,c,p in f['dist']],key=lambda x:x['exDate'],reverse=True)))
res=dict(asOf=d['updated'][:10],updated=d['updated'],fx=d['fx'],source='coveredcalldirectory.com',funds=out)
json.dump(res,open('catalog.json','w'),separators=(',',':'))
print(len(out), sum(1 for x in out if x['coverage'] is None), sum(1 for x in out if x['moneynessOtmPct'] is None), len(json.dumps(res,separators=(',',':'))))
for t in ['HMAX','ZWC','HDIF','TSLY','QMAX','ENCC']:
    x=next((x for x in out if x['ticker']==t),None); print(t, x and {k:x[k] for k in ['price','distributionYield','mer','aum','coverage','coverageText','moneyness','moneynessOtmPct','leverage']})
