import asyncio
import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient

spec=importlib.util.spec_from_file_location('upload_app',Path(__file__).parents[1]/'app.py')
a=importlib.util.module_from_spec(spec);spec.loader.exec_module(a)


def document(status='matched'):
    return {'kind':'document','status':status,'payment_id':'PAY-0244' if status=='matched' else None,
            'candidates':[],'document_id':'DOC-1','filename':'bill.pdf','source':'/api/documents/DOC-1/content',
            'content_path':'/api/documents/'+'a'*32+'/content','fields':{'amount':440,'currency':'CHF',
            'due_date':'2026-11-30','creditor':'Dentist'},'validation_errors':[],
            'markdown':'PRIVATE OCR must not be returned','model':'apertus-v1-5-70b',
            'timings_ms':{'ocr':1,'extraction':2,'matching':3},'reason':'Verified comparison'}


@pytest.fixture
def configured(monkeypatch):
    async def bank(token,path,params=None):
        assert token=='owner'
        if path=='/system/info':return {'today':'2026-11-27'}
        assert path=='/customer';return {'first_name':'Owner'}
    async def analyse(token,data,name):
        assert token=='owner' and data==b'%PDF-example' and name=='bill.pdf'
        return document()
    monkeypatch.setattr(a,'bank_get',bank)
    monkeypatch.setattr(a.documents,'analyse_document',analyse)
    for k,v in {'LLM_BASE_URL':'http://model.test','LLM_API_KEY':'test','LLM_NAME':'apertus-v1-5-70b'}.items():
        monkeypatch.setattr(a,k,v)
    a.RESULTS.clear()
    return TestClient(a.app)


@pytest.mark.parametrize('stream',[False,True])
def test_upload_returns_owned_verified_context_without_raw_ocr(configured,stream):
    response=configured.post('/api/documents'+('/stream' if stream else ''),data={'token':'owner'},files={'file':('bill.pdf',b'%PDF-example','application/pdf')})
    assert response.status_code==200
    if stream:
        events=[json.loads(l) for l in response.text.splitlines()]
        assert events[0]['type']=='step' and events[-1]['type']=='final'
        data=events[-1]['data']
    else:data=response.json()
    d=data['document'];assert d['payment_id']=='PAY-0244' and d['status']=='matched'
    assert 'PRIVATE OCR' not in json.dumps(data) and 'owner' not in json.dumps(data)
    ref=data['document_analysis_id'];assert a.owned_document(ref,'owner') is d or a.owned_document(ref,'owner')['document_id']=='DOC-1'
    with pytest.raises(a.HTTPException):a.owned_document(ref,'another')
    a.RESULTS[ref]=(0,a.RESULTS[ref][1],a.RESULTS[ref][2])
    with pytest.raises(a.HTTPException):a.owned_document(ref,'owner')


@pytest.mark.parametrize('stream',[False,True])
def test_document_failure_never_exposes_credentials(configured,monkeypatch,stream):
    async def fail(*args):raise a.documents.DocumentAnalysisError('ocr') from RuntimeError('owner secret')
    monkeypatch.setattr(a.documents,'analyse_document',fail)
    response=configured.post('/api/documents'+('/stream' if stream else ''),data={'token':'owner'},files={'file':('bill.pdf',b'%PDF-example')})
    assert 'owner' not in response.text and 'secret' not in response.text
    assert 'ocr' in response.text and not a.RESULTS
    assert response.status_code==(200 if stream else 502)


def coverage():
    return {'kind':'upcoming','from_date':'2026-11-27','to_date':'2026-12-26','current_balance_chf':'3075.16',
            'total_chf':'2950.20','remaining_chf':'124.96','listed_bills_covered':True,'count':1,'note':'Listed bills.',
            'items':[{'date':'2026-11-30','source_id':'PAY-0244','amount_chf':'2950.20'}]}


def test_matched_bill_never_added_again():
    result=a.apply_document_to_coverage(coverage(),document())
    assert result['total_chf']=='2950.20' and result['remaining_chf']=='124.96'
    assert len(result['items'])==1 and 'PAY-0244' in result['note']


def test_new_bill_is_added_once_with_code_arithmetic_and_document_source():
    result=coverage();d=document('new')
    a.apply_document_to_coverage(result,d);a.apply_document_to_coverage(result,d)
    assert result['total_chf']=='3390.20' and result['remaining_chf']=='-315.04'
    assert len(result['items'])==2 and not result['listed_bills_covered']
    assert result['items'][1]['source_path']==d['content_path']


@pytest.mark.parametrize('status',['ambiguous','new'])
def test_unverified_bill_blocks_coverage(status):
    d=document(status);d['fields']['currency']='EUR'
    with pytest.raises(ValueError):a.apply_document_to_coverage(coverage(),d)


def test_non_bill_document_leaves_coverage_unchanged():
    # After uploading a payslip or contract, the bills question must still be answered.
    d=document('not_a_bill');d['fields']=dict.fromkeys(d['fields'])
    result=a.apply_document_to_coverage(coverage(),d)
    assert result['total_chf']=='2950.20' and result['remaining_chf']=='124.96' and len(result['items'])==1
    assert 'not a bill' in result['note'] and result['document_context']['status']=='not_a_bill'


def test_new_bill_outside_horizon_not_added():
    d=document('new');d['fields']['due_date']='2027-01-01'
    result=a.apply_document_to_coverage(coverage(),d)
    assert result['remaining_chf']=='124.96' and 'outside' in result['note']


@pytest.mark.parametrize('status',['matched','ambiguous'])
def test_chat_resolves_server_document_and_preserves_single_count(configured,monkeypatch,status):
    d=a.remember('owner',document(status))
    async def plan(*args):return a.TimeframePlan(kind='future_period',needs_date=False,from_date='2026-11-27',to_date='2026-12-26')
    calls=0
    async def complete(messages,tools):
        nonlocal calls
        calls+=1
        if calls==1:
            assert 'Verified uploaded document' in messages[0]['content'] and 'PRIVATE OCR' not in messages[0]['content']
            call={'id':'c','type':'function','function':{'name':'get_upcoming_payments','arguments':json.dumps({'from_date':'2026-11-27','to_date':'2026-12-26','account_id':'ACC-PRIV'})}}
            return SimpleNamespace(tool_calls=[SimpleNamespace(id='c',function=SimpleNamespace(**call['function']))],model_dump=lambda **kw:{'role':'assistant','tool_calls':[call]})
        summary=json.loads(messages[-1]['content']);assert summary['remaining_chf']=='124.96' and summary['document_context']['payment_id']=='PAY-0244'
        return SimpleNamespace(content='The listed bills are covered before living costs.',tool_calls=None)
    async def run(*args):return coverage()
    monkeypatch.setattr(a,'plan_timeframe',plan);monkeypatch.setattr(a,'complete',complete);monkeypatch.setattr(a,'run_tool',run)
    response=configured.post('/api/chat',json={'messages':[{'role':'user','content':'Can I cover my bills including this letter?'}],'context':{'access_token':'owner'},'document_analysis_id':d['analysis_id']})
    if status=='ambiguous':
        assert response.status_code==409 and 'review' in response.text.lower() and calls==1
        return
    data=response.json()
    assert data['results'][0]['remaining_chf']=='124.96' and data['reply_grounded']
    response=configured.post('/api/chat',json={'messages':[{'role':'user','content':'Cover my bills?'}],'context':{'access_token':'owner'},'document_analysis_id':'bad-reference'})
    assert response.status_code==403



def test_disappeared_or_other_account_match_requires_review():
    result=coverage();result['items'][0]['source_id']='OTHER'
    with pytest.raises(ValueError):a.apply_document_to_coverage(result,document())


def test_attachment_card_renders_status_sources_and_escapes_fields():
    import subprocess,shutil
    if not shutil.which('node'):pytest.skip('Node required')
    html=(Path(__file__).parents[1]/'index.html').read_text()
    helpers=html[html.index('function documentLink('):html.index('async function uploadPDF(')]
    script=r"""
const assert=require('node:assert/strict');
class Element{constructor(tag){this.tag=tag;this.children=[];this.textContent=''}append(n){this.children.push(n)}}
global.Node=Element;
const chat=new Element('chat'),$=()=>chat,context={access_token:'owner',today:'2026-11-27'};
function node(tag,text,parent){const n=new Element(tag);n.textContent=text??'';if(parent)parent.append(n);return n}
const chf=n=>Number(n).toFixed(2);
function table(p,headers,rows){for(const row of rows)for(const cell of row)node('td',String(cell),p)}
const paths=[];function source(p,path,label){paths.push(path);node('button',label,p)}
"""+helpers+r"""
const d={filename:'<img src=x>',status:'matched',payment_id:'PAY-0244',fields:{amount:440,currency:'CHF',due_date:'2026-11-30',creditor:'<script>'},candidates:[{payment_id:'PAY-0244',due_date:'2026-11-30',creditor:'Dentist',currency:'CHF',amount:440,evidence:['amount','iban','invoice_number']}],content_path:'/api/documents/'+'a'.repeat(32)+'/content',reason:'Verified'};
renderDocument(d);
function text(n){return n.textContent+' '+n.children.map(text).join(' ')}
assert(text(chat).includes('Already scheduled, no need to pay again'));
assert(text(chat).includes('matches your scheduled payment PAY-0244 on 30.11.2026'));
assert(text(chat).includes('CHF 440.00'));assert(text(chat).includes('in 3 days'));
assert(text(chat).includes('Matched by amount, IBAN, invoice number'));
assert(text(chat).includes('Download PDF'));assert(paths.includes('/payments?tab=pending'));
assert(text(chat).includes('View PAY-0244 in payments'));
assert(!JSON.stringify(chat).includes('"tag":"script"'));
const before=chat.children.length;documentLink(chat,'https://evil.test','bad');assert.equal(chat.children.length,before);
"""
    result=subprocess.run(['node'],input=script,text=True,capture_output=True)
    assert result.returncode==0,result.stderr
