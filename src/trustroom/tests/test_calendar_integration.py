"""Chat-to-calendar wiring, request state, recovery and session isolation."""
import importlib.util
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('calendar_app', HERE / 'app.py')
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


def test_calendar_routes_mounted_and_keep_customer_period(monkeypatch):
    async def inputs(request):
        assert request.context == {'access_token': 'owner'}
        assert request.account_id == 'ACC-PRIV' and request.end_date == '2026-12-23'
        return {'account_id': request.account_id, 'account_name': 'Private account',
                'today': date(2026, 11, 27), 'end': date(2026, 12, 23),
                'opening_balance': '3075.16', 'bills': [],
                'allowance': {'estimate_chf_per_day': '64.60', 'basis': {}}}

    async def proposal(prompt, text):
        assert text == 'child support of CHF 1050 on 5 December'
        return {'action': 'add_flow', 'amount_chf': '1050', 'date': '2026-12-05',
                'direction': 'in', 'label': 'Child support'}

    monkeypatch.setattr(a.forecast, 'load_inputs', inputs)
    monkeypatch.setattr(a.forecast, 'propose_change_llm', proposal)
    client = TestClient(a.app)
    assert client.get('/forecast.js').status_code == 200
    payload = {'context': {'access_token': 'owner'}, 'account_id': 'ACC-PRIV',
               'end_date': '2026-12-23', 'allowance_enabled': False}
    response = client.post('/api/forecast', json=payload)
    assert response.status_code == 200
    assert response.json()['end'] == payload['end_date']
    state = {key: value for key, value in payload.items() if key != 'context'}
    response = client.post('/api/forecast/interpret', json={
        'context': payload['context'], 'forecast_request': state,
        'text': 'child support of CHF 1050 on 5 December'})
    assert response.status_code == 200
    body = response.json()
    assert body['change']['amount_chf'] == '1050.00'
    assert body['change']['date'] == '2026-12-05'
    assert body['forecast']['summary']['scenario_end_chf'] == '4125.16'


def test_calendar_routes_reject_unverified_session(monkeypatch):
    async def bank(token, path, params=None):
        raise a.HTTPException(401, 'Invalid session')
    monkeypatch.setattr(a.forecast, 'bank_get', bank)
    client = TestClient(a.app)
    for path, payload in [('/api/forecast', {}), ('/api/forecast/interpret', {
            'forecast_request': {}, 'text': 'child support of CHF 1050 on 5 December'})]:
        response = client.post(path, json={'context': {}, **payload})
        assert response.status_code == 401


def test_calendar_chat_controls_state_recovery_and_session_change():
    executable = shutil.which('node')
    if not executable:
        pytest.skip('Node required')
    html = (HERE / 'index.html').read_text()
    assert html.count('<script src="/forecast.js"></script>') == 1
    helpers = html[html.index('function offerCalendar('):html.index('function startReceipt(')]
    script = r"""
const assert=require('node:assert/strict');
class Element{
 constructor(tag){this.tag=tag;this.children=[];this.textContent=''}
 append(n){this.children.push(n)} replaceChildren(){this.children=[]} setAttribute(){}
}
global.Node=Element;
function node(tag,text,parent){const n=new Element(tag);n.textContent=text??'';if(parent)parent.append(n);return n}
const chat=new Element('chat'),$=()=>chat,chf=n=>Number(n).toFixed(2);
 function table(){} function source(){} function documentLink(){} function offerDraft(){}
let context={access_token:'owner'},calls=[],options,fail=false,deferred=null,draws=0;
const sent=[];function send(type,payload){sent.push({type,...payload})}
const forecast={bills:[{source_id:'bill',due_date:'2026-11-30'}],changes:[]};
function renderForecast(box,current,opts){options=opts;draws++}
global.fetch=async(path,request)=>{
 const body=JSON.parse(request.body);calls.push({path,body});
 if(deferred)await deferred;
 if(fail){fail=false;return {ok:false,json:async()=>({detail:'Please retry'})}}
 return {ok:true,json:async()=>path.endsWith('/interpret')?{
  change:{id:'parsed',kind:'add_flow',origin:'apertus',amount_chf:'1050.00',date:'2026-12-05',direction:'in'},forecast
 }:forecast};
};
const tick=()=>new Promise(resolve=>setImmediate(resolve));
""" + helpers + r"""
(async()=>{
 const result={kind:'upcoming',title:'Bills',account_id:'ACC-PRIV',to_date:'2026-12-23',items:[]};
 render(result);
 const card=chat.children[0],open=card.children.find(n=>n.textContent==='Open money calendar');
 assert(open);fail=true;open.onclick();await tick();
 const box=card.children.at(-1);assert(box.children.some(n=>n.textContent==='Please retry'));
 await box.children.find(n=>n.textContent==='Retry calendar').onclick();
 assert.equal(calls[0].body.account_id,'ACC-PRIV');assert.equal(calls[0].body.end_date,'2026-12-23');
 assert.equal(calls[0].body.context.access_token,'owner');
 const change=action=>options.onChange(action);
 await change({kind:'settings',allowance_enabled:false,allowance_chf_per_day:'64.60',threshold_chf:'0'});
 await options.onInterpret('child support of CHF 1050 on 5 December');
 assert.equal(calls.at(-1).body.forecast_request.allowance_enabled,false);
 assert.equal(calls.at(-1).body.forecast_request.end_date,'2026-12-23');
 await change({kind:'move_bill',source_id:'bill',new_date:'2026-12-01'});
 await change({kind:'move_bill',source_id:'bill',new_date:'2026-12-02'});
 assert.equal(calls.at(-1).body.changes.filter(c=>c.kind==='move_bill').length,1);
 await change({kind:'move_bill',source_id:'bill',new_date:'2026-11-30'});
 assert.deepEqual(calls.at(-1).body.changes.map(c=>c.id),['parsed']);
 fail=true;await change({kind:'reset'});assert.equal(options.message.tone,'error');
 await change({kind:'add_flow',amount_chf:'10',direction:'out',date:'2026-12-03',label:'Test'});
 assert.equal(calls.at(-1).body.changes.length,2); // failed reset kept the last valid state
 const flowId=calls.at(-1).body.changes[1].id;
 await change({kind:'remove_change',id:flowId});assert.equal(calls.at(-1).body.changes.length,1);
 options.onSource('/payments?tab=pending');options.onSource('https://evil.test');
 assert.deepEqual(sent,[{type:'navigate',path:'/payments?tab=pending'}]);
 let release;deferred=new Promise(resolve=>release=resolve);
 const pending=change({kind:'reset'}),before=draws;
 const count=calls.length;await change({kind:'reset'});assert.equal(calls.length,count); // busy guard
 context={access_token:'someone-else'};release();await pending;assert.equal(draws,before);
 await options.onInterpret('any text');assert.equal(calls.length,count);
 const missing=new Element('section');offerCalendar(missing,{account_id:'ACC-PRIV'});
 assert.equal(missing.children[0].disabled,true); // no fallback payday
 render({kind:'accounts',title:'Accounts',items:[]});
 assert(!chat.children.at(-1).children.some(n=>n.textContent==='Open money calendar'));
})().catch(error=>{console.error(error);process.exitCode=1});
"""
    result = subprocess.run([executable], input=script, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


def test_ui_page_and_calendar_script_are_revalidated_after_a_rebuild():
    client = TestClient(a.app)
    for path in ('/', '/forecast.js'):
        response = client.get(path)
        assert response.status_code == 200 and response.headers['cache-control'] == 'no-cache'
