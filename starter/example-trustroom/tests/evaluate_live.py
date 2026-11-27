import json,time,urllib.request
from pathlib import Path
root=Path(__file__).resolve().parents[1]
expected=json.loads((root/'tests/daniela_expected.json').read_text())
def request(url,payload=None,token=None):
 headers={}
 if token:headers['Authorization']='Bearer '+token
 if payload is not None:headers['Content-Type']='application/json'
 req=urllib.request.Request(url,data=None if payload is None else json.dumps(payload).encode(),headers=headers)
 with urllib.request.urlopen(req,timeout=240) as response:return json.load(response)
api='http://localhost:8000/api'
token=request(api+'/auth/login',{'username':'daniela','password':'daniela2026'})['token']
customer=request(api+'/customer',token=token)
context={'access_token':token,'customer':customer,'today':'2026-11-27','page':{'id':'dashboard'},'dashboard_id':'DASH-01'}
cases=[('A1','How much did I spend at online shops last month?'),
       ('A2','Did I pay my rent in each of the last 3 months?'),
       ('A3','Show me my monthly spending over the last 6 months as a chart.'),
       ('A4','Create a widget listing payments due from my private account in the next 30 days.')]
records=[]
for case,question in cases:
 start=time.perf_counter()
 try:
  data=request('http://localhost:3000/api/chat',{'messages':[{'role':'user','content':question}],'context':context})
  results=data.get('results',[])
  if case=='A1':passed=any(r.get('kind')=='transactions' and r.get('selection')=='subset' and r.get('debit_chf')=='0.00' and r.get('count')==0 for r in results)
  elif case=='A2':passed=any(r.get('debit_chf')==expected[case]['debit_chf'] and {i['booking_id'] for i in r.get('items',[])}==set(expected[case]['booking_ids']) for r in results if r.get('kind')=='transactions')
  elif case=='A3':passed=any(r.get('display')=='bar' and [m['debit_chf'] for m in r.get('months',[])]==expected[case]['monthly_gross_debit_chf'] for r in results if r.get('kind')=='transactions')
  else:
   bills=next((r for r in results if r.get('kind')=='upcoming'),None)
   saved=next((r for r in results if r.get('kind')=='widget_saved'),None)
   passed=bool(bills and saved and all(bills.get(k)==expected[case][k] for k in ['count','current_balance_chf','total_chf','remaining_chf']))
   if passed:
    dashboard=request(api+'/dashboards/'+saved['dashboard_id'],token=token)
    stored=next((w for w in dashboard['widgets'] if w['id']==saved['widget_id']),None)
    passed=bool(stored and len(stored['custom']['spec']['rows'])==8)
  record={'case':case,'passed':bool(passed),'model':data.get('model'),'elapsed_ms':data.get('elapsed_ms'),'tools':data.get('tools'),'reply':data.get('reply'),'reply_grounded':data.get('reply_grounded'), 'results':results}
 except Exception as error:
  record={'case':case,'passed':False,'error':type(error).__name__,'seconds':round(time.perf_counter()-start,2)}
 records.append(record)
 Path('/private/tmp/banking-chat-evaluation.json').write_text(json.dumps(records,ensure_ascii=False,indent=2))
 print(json.dumps({k:v for k,v in record.items() if k!='results'},ensure_ascii=False),flush=True)
