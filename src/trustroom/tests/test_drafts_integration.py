"""Draft facts, authentication, user-selected disclosure, and browser recovery."""
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('draft_app', HERE / 'app.py')
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


@pytest.fixture
def configured(monkeypatch):
    a.RESULTS.clear()
    calls = []
    async def bank(token, path, params=None):
        calls.append((path, params))
        if token not in ('owner', 'other'):
            raise a.HTTPException(401, 'Invalid session')
        if path == '/customer': return {'first_name': 'Daniela', 'last_name': 'Rüegg'}
        if path == '/system/info': return {'today': '2026-11-27'}
        if path == '/accounts': return {'items': [
            {'account_id': 'ACC-PRIV', 'name': 'Privatkonto', 'type': 'current', 'currency': 'CHF', 'current_balance_chf': '3075.16'},
            {'account_id': 'ACC-SAV', 'name': 'Sparkonto Notgroschen', 'type': 'savings', 'currency': 'CHF', 'current_balance_chf': '284.25'},
            {'account_id': 'ACC-KID', 'name': 'Lina', 'purpose': 'Notgroschen Kind', 'type': 'savings', 'currency': 'CHF', 'current_balance_chf': '3470.50'}]}
        if path == '/upcoming-payments':
            assert params == {'from': '2026-11-27', 'to': '2026-12-23', 'account': 'ACC-PRIV'}
            return {'items': [{'due_date': '2026-11-30', 'source_id': 'PAY-0244', 'type': 'qr_bill',
                              'amount_chf': '440.00', 'payee_name': 'Dentist'}]}
        raise AssertionError(path)
    monkeypatch.setattr(a, 'bank_get', bank)
    for key, value in {'LLM_BASE_URL': 'http://model.test', 'LLM_API_KEY': 'test', 'LLM_NAME': 'apertus-v1-5-70b'}.items():
        monkeypatch.setenv(key, value)
    async def failed(*args): raise a.drafts.OpenAIError('offline')
    monkeypatch.setattr(a.drafts, '_call_apertus', failed)
    return TestClient(a.app), calls


def document(status='matched'):
    return a.remember('owner', {'kind': 'document', 'status': status, 'validation_errors': [],
        'payment_id': 'PAY-0244', 'fields': {'creditor': 'Dentist', 'amount': '440.00',
        'currency': 'CHF', 'due_date': '2026-11-30', 'invoice_number': '2026-0817'}})


def bills():
    # Intentionally false cached figures must never become draft facts.
    return a.remember('owner', {'kind': 'upcoming', 'account_id': 'ACC-PRIV',
        'to_date': '2026-12-23', 'current_balance_chf': '9999.00', 'total_chf': '1.00'})


def payload(source, kind='instalment_request', **kwargs):
    return {'context': {'access_token': 'owner', 'today': '2099-01-01', 'customer': {'first_name': 'Fake'}},
            'kind': kind, 'analysis_id': source['analysis_id'], 'first_date': '2026-12-23', **kwargs}


@pytest.mark.parametrize('status', ['matched', 'new'])
def test_instalments_use_verified_upload_and_authenticated_sender(configured, status):
    client, calls = configured
    r = client.post('/api/drafts', json=payload(document(status)))
    assert r.status_code == 200
    d = r.json()
    assert d['validated'] and d['used_fallback']
    assert [p['amount_chf'] for p in d['plan']] == ['146.65', '146.65', '146.70']
    assert d['plan'][0]['date'] == '2026-12-23'
    assert 'Daniela Rüegg' in d['body'] and 'Fake' not in d['body']
    assert 'vorgeschlagen' in d['body'] and 'vereinbart' not in d['body'] and 'ß' not in d['body']
    assert calls == [('/customer', None), ('/system/info', None)]


@pytest.mark.parametrize('change', ['other_owner', 'expired', 'wrong_kind', 'ambiguous', 'invalid_fields'])
def test_unverified_document_references_never_generate(configured, change):
    client, _ = configured
    source = document()
    p = payload(source)
    if change == 'other_owner': p['context']['access_token'] = 'other'
    if change == 'expired':
        saved = a.RESULTS[source['analysis_id']]
        a.RESULTS[source['analysis_id']] = (0, saved[1], saved[2])
    if change == 'wrong_kind': source['kind'] = 'upcoming'
    if change == 'ambiguous': source['status'] = 'ambiguous'
    if change == 'invalid_fields': source['validation_errors'] = ['Check amount']
    assert client.post('/api/drafts', json=p).status_code in (403, 422)


def test_drafts_reject_invalid_sessions_dates_and_browser_facts(configured):
    client, _ = configured
    p = payload(document())
    assert client.post('/api/drafts', json={**p, 'amount_chf': '1.00'}).status_code == 422
    assert client.post('/api/drafts', json={**p, 'context': {}}).status_code == 401
    assert client.post('/api/drafts', json={**p, 'first_date': '2026-11-01'}).status_code == 422
    assert client.post('/api/drafts', json={**p, 'instalments': True}).status_code == 422


@pytest.mark.parametrize('include', [['balance'], ['remaining'], ['upcoming_bills'], ['emergency_fund'], ['child_support'], ['balance', 'remaining']])
def test_summary_refreshes_facts_and_excludes_unticked_sections(configured, monkeypatch, include):
    client, calls = configured
    async def transactions(token, start, end, account, **kwargs):
        assert token == 'owner' and start == '2026-08-01' and end == '2026-11-27' and account == 'ACC-PRIV'
        assert kwargs == {'direction': 'credit'}
        return {'items': [{'date': '2026-10-22', 'amount_chf': '1050.00', 'description': 'Unterhalt Lina'},
                          {'date': '2026-11-25', 'amount_chf': '3002.12', 'description': 'Lohn'}]}
    monkeypatch.setattr(a, 'get_transactions', transactions)
    r = client.post('/api/drafts', json=payload(bills(), 'counselling_summary', include=include))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d['validated'] and '9999' not in d['body'] and '3470.50' not in json.dumps(d)
    keys = {'balance': ['balance_date', 'current_balance_chf'], 'remaining': ['remaining_chf'],
        'upcoming_bills': ['upcoming_bills', 'upcoming_total_chf'], 'emergency_fund': ['emergency_fund_chf'],
        'child_support': ['child_support_history']}
    assert set(d['facts_used']) == {'period_end', 'contacts'} | {k for s in include for k in keys[s]}
    if 'balance' in include:
        assert d['facts_used']['balance_date'] == '2026-11-27'
        assert '27.11.2026' in d['body'] and 'Kontoabschluss' not in d['body']
    if 'remaining' in include: assert d['facts_used']['remaining_chf'] == '2635.16'
    if 'child_support' in include:
        assert d['facts_used']['child_support_history'] == [{'date': '2026-10-22', 'amount_chf': '1050.00'}]
    assert any(path == '/upcoming-payments' for path, _ in calls)
    assert 'kostenlose Hotline 0800 708 708' in d['body']
    assert 'Kostenlose und' not in d['body']


def test_summary_includes_new_upload_once_and_refuses_empty_selection(configured):
    client, _ = configured
    source = bills()
    doc = document('new')
    doc.update(document_id='DOC-NEW', content_path='/api/documents/' + doc['analysis_id'] + '/content')
    source['document_context'] = {'content_path': doc['content_path']}
    p = payload(source, 'counselling_summary', include=['remaining'])
    r = client.post('/api/drafts', json=p)
    assert r.status_code == 200 and r.json()['facts_used']['remaining_chf'] == '2195.16'
    assert client.post('/api/drafts', json={**p, 'include': []}).status_code == 422


def test_model_agreed_plan_and_wrong_balance_date_fall_back(configured, monkeypatch):
    client, _ = configured
    async def wrong_plan(*args): return 'Ratenzahlung', 'Der Plan ist vereinbart. Mit freundlichen Grüßen.'
    monkeypatch.setattr(a.drafts, '_call_apertus', wrong_plan)
    d = client.post('/api/drafts', json=payload(document())).json()
    assert d['validated'] and d['used_fallback'] and 'vereinbart' not in d['body'] and 'ß' not in d['body']
    async def wrong_balance(*args): return 'Budget', "Kontoabschluss: 23.12.2026, CHF 3'075.16."
    monkeypatch.setattr(a.drafts, '_call_apertus', wrong_balance)
    d = client.post('/api/drafts', json=payload(bills(), 'counselling_summary', include=['balance'])).json()
    assert d['validated'] and d['used_fallback'] and '27.11.2026' in d['body']


def test_model_cannot_add_an_unticked_section_without_figures(configured, monkeypatch):
    client, _ = configured
    async def unwanted(*args):
        return 'Budget', "Aktueller Kontostand am 27.11.2026: CHF 3'075.16. Notgroschen: keine Angaben."
    monkeypatch.setattr(a.drafts, '_call_apertus', unwanted)
    d = client.post('/api/drafts', json=payload(bills(), 'counselling_summary', include=['balance'])).json()
    assert d['validated'] and d['used_fallback'] and 'Notgroschen' not in d['body']


def test_correct_amount_with_wrong_label_is_rejected(configured, monkeypatch):
    client, _ = configured
    async def mislabel(*args):
        return 'Budget per 27.11.2026', "Verfügbares Guthaben: CHF 3'075.16\nAusstehende Beträge: CHF 2'635.16\nLetzte Abrechnungsperiode endet am 23.12.2026"
    monkeypatch.setattr(a.drafts, '_call_apertus', mislabel)
    d = client.post('/api/drafts', json=payload(bills(), 'counselling_summary', include=['balance', 'remaining'])).json()
    assert d['validated'] and d['used_fallback']
    assert 'Verbleibender Betrag' in d['body'] and 'Ausstehende Beträge' not in d['body']
    assert '27.11.2026' in d['body'] and 'ohne Alltagsausgaben' in d['body']


def test_draft_controls_selected_sections_retry_copy_and_session_isolation():
    if not shutil.which('node'): pytest.skip('Node required')
    html = (HERE / 'index.html').read_text()
    helpers = html[html.index('function offerDraft('):html.index('function renderDocument(')]
    script = r'''
const assert=require('node:assert/strict');
class Element{constructor(tag){this.tag=tag;this.children=[];this.textContent=''}append(n){this.children.push(n)}replaceChildren(){this.children=[]}}
function node(tag,text,parent){const e=new Element(tag);e.textContent=text??'';if(parent)parent.append(e);return e}
function all(e){return [e,...e.children.flatMap(all)]}function table(){}function chf(x){return x}
let context={access_token:'owner',today:'2026-11-27'},calls=[],failure=true,release,copyText;
const navigator={clipboard:{writeText:async text=>copyText=text}};
const draft={validated:true,subject:'Subject',body:'<script>literal</script>',notice:'Draft only. Nothing has been sent.',model:'apertus-v1-5-70b'};
global.fetch=async(path,request)=>{calls.push(JSON.parse(request.body));if(release)await release;if(failure){failure=false;return {ok:false,json:async()=>({detail:'Please retry'})}}return {ok:true,json:async()=>draft}};
''' + helpers + r'''
(async()=>{
const card=new Element('section');offerDraft(card,{analysis_id:'ref'},'counselling_summary');
const form=card.children[0],checkboxes=all(form).filter(n=>n.type==='checkbox');
checkboxes.forEach(n=>n.checked=false);checkboxes[2].checked=true;
const submit=()=>form.onsubmit({preventDefault(){}});
await submit();assert(all(form).some(n=>n.textContent==='Please retry'));
await submit();assert.deepEqual(calls.at(-1).include,['remaining']);assert.equal(calls.at(-1).analysis_id,'ref');
assert(!('facts' in calls.at(-1)));assert(all(form).some(n=>n.textContent==='<script>literal</script>'));
await all(form).find(n=>n.textContent==='Copy draft').onclick();assert.equal(copyText,'Subject\n\n<script>literal</script>');
checkboxes[2].checked=false;const before=calls.length;await submit();assert.equal(calls.length,before);
checkboxes[0].checked=true;let resolve;release=new Promise(r=>resolve=r);const pending=submit();
await submit();assert.equal(calls.length,before+1);context={access_token:'other'};resolve();await pending;
assert(!all(form).some(n=>n.textContent==='Copy draft'));await submit();assert.equal(calls.length,before+1);
})().catch(e=>{console.error(e);process.exitCode=1});
'''
    result = subprocess.run(['node'], input=script, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
