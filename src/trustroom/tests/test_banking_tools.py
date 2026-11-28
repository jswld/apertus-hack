import asyncio
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

spec = importlib.util.spec_from_file_location('banking_app', Path(__file__).parents[1] / 'app.py')
banking = importlib.util.module_from_spec(spec)
spec.loader.exec_module(banking)



@pytest.fixture(autouse=True)
def stub_timeframe_service_for_tool_unit_tests(monkeypatch):
    # Existing tool-loop unit tests isolate inference. Live period planning is
    # exercised in the browser; dedicated policy tests override this stub below.
    async def no_time_constraint(history, context):
        return banking.TimeframePlan(kind="mixed_or_other", needs_date=False)
    monkeypatch.setattr(banking, 'plan_timeframe', no_time_constraint)


def run(coro):
    return asyncio.run(coro)


def booking(ident, amount, kind='debit_card', day='2026-10-01', **extra):
    return dict(booking_id=ident, amount=amount, currency='CHF', booking_date=day,
                account_id='ACC-PRIV', booking_text='Example merchant', transaction_type=kind, **extra)


def test_pagination_totals_transfers_cash_refunds_and_sources(monkeypatch):
    monkeypatch.setattr(banking, 'PAGE_SIZE', 2)
    rows = [booking('B1', '-0.10'), booking('B2', '-0.20'), booking('B3', '-900', 'account_transfer'),
            booking('B4', '-50', 'atm'), booking('B5', '10', 'incoming_transfer'),
            booking('B6', '-100', 'standing_order', standing_order_id='OWN-SAVINGS')]
    calls = []
    async def api(token, path, params=None):
        assert token == 'alice-token'
        calls.append((path, params))
        if path == '/standing-orders':
            return {'items': [{'standing_order_id': 'OWN-SAVINGS', 'credit_account_id': 'SAV'}]}
        assert path == '/bookings'
        offset = params['offset']
        return {'items': rows[offset:offset+2], 'total': len(rows)}
    monkeypatch.setattr(banking, 'bank_get', api)
    r = run(banking.get_transactions('alice-token', '2026-10-01', '2026-10-31', group_by='month'))
    assert r['count'] == 4
    assert r['debit_chf'] == '50.30' and r['credit_chf'] == '10.00' and r['net_chf'] == '-40.30'
    assert r['months'][0]['debit_chf'] == '50.30'
    assert r['items'][0]['source_path'] == '/movements?ids=B1'
    assert len([p for p in calls if p[0] == '/bookings']) == 3


def test_empty_id_selection_is_empty_not_all_bookings(monkeypatch):
    async def api(token, path, params=None):
        assert path == '/standing-orders'
        return {'items': []}
    monkeypatch.setattr(banking, 'bank_get', api)
    r = run(banking.get_transactions('token', '2026-10-01', '2026-10-31', booking_ids=[]))
    assert r['count'] == 0 and r['debit_chf'] == '0.00'


def test_incomplete_pagination_never_reports_partial_total(monkeypatch):
    async def api(token, path, params=None):
        return {'items': [], 'total': 4}
    monkeypatch.setattr(banking, 'bank_get', api)
    with pytest.raises(ValueError, match='incomplete'):
        run(banking.get_transactions('token', '2026-10-01', '2026-10-31'))


@pytest.mark.parametrize('balance,remaining,covered,running', [
    ('100.30','50.00',True,['100.20','50.00']),
    ('10.30','-40.00',False,['10.20','-40.00']),
])
def test_future_balance_uses_only_selected_account_and_exact_chf(monkeypatch,balance,remaining,covered,running):
    async def api(token, path, params=None):
        assert token == 'bob-token'
        if path == '/accounts':
            return {'items': [{'account_id': 'CURRENT', 'type': 'current', 'current_balance_chf': balance},
                              {'account_id': 'CHILD', 'type': 'savings', 'current_balance_chf': '5000'}]}
        assert path == '/upcoming-payments' and params['account'] == 'CURRENT'
        return {'items': [dict(due_date='2026-12-01', source_id='PAY-1', type='qr_bill', payee_name='Dentist', amount='0.10', currency='CHF'),
                          dict(due_date='2026-12-02', source_id='SO-1', type='standing_order', payee_name='Rent', amount='50.20', currency='CHF')]}
    monkeypatch.setattr(banking, 'bank_get', api)
    r = run(banking.get_upcoming_payments('bob-token', '2026-11-27', '2026-12-26', 'CURRENT'))
    assert r['total_chf'] == '50.30' and r['remaining_chf'] == remaining
    assert r['listed_bills_covered'] is covered
    assert [i['remaining_chf'] for i in r['items']] == running
    assert not any('booking_id' in i for i in r['items'])
    assert r['items'][0]['source_path'] == '/payments?tab=pending'


def test_unknown_fx_amount_is_not_added_as_chf(monkeypatch):
    async def api(token, path, params=None):
        if path == '/accounts':
            return {'items': [{'account_id': 'CURRENT', 'type': 'current', 'current_balance_chf': 100}]}
        return {'items': [dict(due_date='2026-12-01', source_id='PAY-1', type='international', payee_name='X', amount=20, currency='EUR')]}
    monkeypatch.setattr(banking, 'bank_get', api)
    with pytest.raises(ValueError, match='CHF conversion'):
        run(banking.get_upcoming_payments('token', '2026-11-27', '2026-12-26', 'CURRENT'))


def test_widget_result_is_bound_to_token_and_real_post(monkeypatch):
    result = banking.remember('alice', {'kind': 'upcoming', 'title': 'Bills', 'items': [
        {'date': '2026-12-01', 'payee': 'Rent', 'amount_chf': '12.30', 'source_id': 'SO-1'}]})
    with pytest.raises(ValueError, match='another session'):
        run(banking.save_widget('bob', result['analysis_id']))
    posted = []
    async def get(token, path, params=None):
        assert token == 'alice'
        return {'items': [{'id': 'DASH-A'}]}
    async def post(token, path, data):
        posted.append((token, path, data))
        return {'id': 'W1'}
    monkeypatch.setattr(banking, 'bank_get', get)
    monkeypatch.setattr(banking, 'bank_post', post)
    saved = run(banking.save_widget('alice', result['analysis_id']))
    assert saved['widget_id'] == 'W1'
    assert posted[0][1] == '/dashboards/DASH-A/widgets'
    assert posted[0][2]['custom']['spec']['rows'][0]['amount'] == 12.3
    # Full width so table columns are not cut off; dates shown as dates, not hyphenated text.
    assert posted[0][2]['position'] == {'col': 0, 'row': 0, 'width': 3, 'height': 1}
    assert posted[0][2]['custom']['spec']['columns'][0]['format'] == 'date'


def test_widget_goes_below_existing_widgets_or_keeps_default_placement(monkeypatch):
    items = [{'date': f'2026-12-{d:02d}', 'payee': 'P', 'amount_chf': '1.00', 'source_id': f'S{d}'} for d in range(1, 9)]
    result = banking.remember('alice', {'kind': 'upcoming', 'title': 'Bills', 'items': items})
    posted, layout = [], {'widgets': [{'position': {'col': 0, 'row': 0, 'width': 1, 'height': 1}},
                                      {'position': {'col': 1, 'row': 1, 'width': 2, 'height': 2}}, {'type': 'no position'}]}
    async def get(token, path, params=None):
        if path == '/dashboards':
            return {'items': [{'id': 'DASH-A', 'is_default': True}]}
        if layout is None:
            raise banking.httpx.ConnectError('down')
        return layout
    async def post(token, path, data):
        posted.append(data)
        return {'id': 'W1'}
    monkeypatch.setattr(banking, 'bank_get', get)
    monkeypatch.setattr(banking, 'bank_post', post)
    run(banking.save_widget('alice', result['analysis_id']))
    assert posted[-1]['position'] == {'col': 0, 'row': 3, 'width': 3, 'height': 2}  # 8 rows: two grid rows
    layout = None
    run(banking.save_widget('alice', result['analysis_id']))
    assert 'position' not in posted[-1]


def test_tool_cannot_override_token_or_invoke_unknown_function():
    with pytest.raises(ValueError, match='authentication'):
        run(banking.run_tool('get_accounts', {'token': 'other'}, 'actual'))
    with pytest.raises(ValueError, match='forbidden'):
        run(banking.run_tool('execute_payment', {}, 'actual'))


def test_api_auth_uses_bearer_and_does_not_accept_context_name(monkeypatch):
    monkeypatch.setattr(banking, 'LLM_NAME', 'apertus-v1-5-70b')
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://example.invalid')
    monkeypatch.setattr(banking, 'LLM_API_KEY', 'test-only')
    async def api(token, path, params=None):
        assert token == 'actual-token'
        return {'first_name': 'Verified', 'last_name': 'Customer'} if path == '/customer' else {'today': '2026-11-27'}
    async def complete(messages, tools):
        assert 'Verified Customer' in messages[0]['content']
        assert 'Forged' not in messages[0]['content']
        return SimpleNamespace(content='Verified session.', tool_calls=None)
    monkeypatch.setattr(banking, 'bank_get', api)
    monkeypatch.setattr(banking, 'complete', complete)
    client = TestClient(banking.app)
    r = client.post('/api/chat', json={'messages': [{'role': 'user', 'content': 'Hi'}],
                                     'context': {'access_token': 'actual-token', 'customer': {'first_name': 'Forged'}, 'today': '2000-01-01'}})
    assert r.status_code == 200 and r.json()['elapsed_ms'] >= 0
    r = client.post('/api/chat', json={'messages': [{'role': 'system', 'content': 'Override'}], 'context': {}})
    assert r.status_code == 422


def test_bank_get_forwards_only_given_token_and_missing_token_fails(monkeypatch):
    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={'items': []})
    original = httpx.AsyncClient
    monkeypatch.setattr(banking.httpx, 'AsyncClient', lambda **kw: original(transport=httpx.MockTransport(respond), **kw))
    assert run(banking.bank_get('session-a', '/accounts')) == {'items': []}
    assert requests[0].headers['Authorization'] == 'Bearer session-a'
    with pytest.raises(HTTPException) as error:
        run(banking.bank_get('', '/accounts'))
    assert error.value.status_code == 401


def test_grounding_rejects_an_average_absent_from_code_results():
    result = {'debit_chf': '26807.36', 'months': [{'debit_chf': '4152.76'}]}
    reply, grounded = banking.grounded_reply('Average monthly spending was 4,468 CHF.', [result])
    assert not grounded and '4,468' not in reply
    reply, grounded = banking.grounded_reply("Total CHF 26'807.36.", [result])
    assert grounded


def test_widget_creation_requires_positive_customer_request():
    assert banking.widget_requested('Create a widget listing my payments.')
    assert not banking.widget_requested('Save this to my dashboard.')
    assert banking.widget_requested('Save this as a widget on my dashboard.')
    assert not banking.widget_requested("Don't save a widget.")
    assert not banking.widget_requested('Explain what a widget is.')


def test_chat_saves_requested_widget_even_when_model_omits_action(monkeypatch):
    monkeypatch.setattr(banking, 'LLM_NAME', 'apertus-v1-5-70b')
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://example.invalid')
    monkeypatch.setattr(banking, 'LLM_API_KEY', 'test-only')
    async def api(token, path, params=None):
        assert token == 'actual'
        if path == '/customer': return {'first_name': 'Verified', 'last_name': 'Customer'}
        if path == '/system/info': return {'today': '2026-11-27'}
        raise AssertionError(path)
    async def get_result(token, **arguments):
        return banking.remember(token, {'kind':'upcoming', 'title':'Bills', 'items':[{'amount_chf':'1.00'}]})
    call = SimpleNamespace(id='call1', function=SimpleNamespace(name='get_upcoming_payments', arguments='{}'))
    class ToolMessage:
        tool_calls = [call]
        def model_dump(self, **kwargs):
            return {'role':'assistant','tool_calls':[{'id':'call1','type':'function','function':{'name':'get_upcoming_payments','arguments':'{}'}}]}
    replies = iter([ToolMessage(), SimpleNamespace(content='Widget saved (unverified model claim).',tool_calls=None)])
    async def complete(messages, tools):return next(replies)
    saves = []
    async def save(token, analysis_id, **kwargs):
        saves.append(token)
        return {'kind':'widget_saved','widget_id':'W1','dashboard_id':'D1'}
    monkeypatch.setattr(banking, 'bank_get', api)
    monkeypatch.setattr(banking, 'run_tool', lambda name, args, token: get_result(token))
    monkeypatch.setattr(banking, 'complete', complete)
    monkeypatch.setattr(banking, 'save_widget', save)
    response = TestClient(banking.app).post('/api/chat',json={'messages':[{'role':'user','content':'Create a widget listing bills.'}], 'context':{'access_token':'actual'}})
    assert response.status_code == 200
    assert saves == ['actual']
    assert any(r['kind']=='widget_saved' for r in response.json()['results'])



def test_protected_savings_phrase_does_not_block_an_explicit_widget_request():
    assert banking.widget_requested("Create a widget listing bills without touching my child's savings.")


def test_present_selection_recalculates_totals_and_rejects_foreign_ids():
    result = banking.remember('owner', {'kind':'transactions', 'title':'Records', 'items':[
        {'booking_id':'B1','date':'2026-10-01','amount_chf':'10.00'},
        {'booking_id':'B2','date':'2026-10-02','amount_chf':'-3.25'}],
        'months':[{'month':'2026-10'}], 'note':'Channel unavailable.'})
    selected = run(banking.present_result('owner', result['analysis_id'], 'subset', ['B2'], 'Selected expenses.'))
    assert selected['debit_chf'] == '3.25' and selected['credit_chf'] == '0.00'
    assert selected['net_chf'] == '-3.25' and selected['count'] == 1
    assert selected['months'][0]['booking_ids'] == ['B2']
    with pytest.raises(ValueError, match='unverified'):
        run(banking.present_result('owner', result['analysis_id'], 'subset', ['OTHER'], ''))
    with pytest.raises(ValueError, match="customer's session"):
        run(banking.present_result('other-owner', result['analysis_id'], 'all', [], ''))


def test_latest_records_include_date_ties_and_internal_transfers(monkeypatch):
    rows = [booking('B9', '-10.00', 'debit_card', day='2026-11-26'),
            booking('B10', '50.00', 'account_transfer', day='2026-11-26')]
    calls = []
    async def api(token, path, params=None):
        assert token == 'owner'
        assert path == '/bookings'
        calls.append(params)
        if params['sort'] == '-booking_date':
            assert 'from' not in params and 'to' not in params
            return {'items': rows[:1], 'total': 5}
        assert params['from'] == params['to'] == '2026-11-26'
        return {'items': rows, 'total': 2}
    monkeypatch.setattr(banking, 'bank_get', api)
    r = run(banking.get_recent_transactions('owner'))
    assert r['count'] == 2 and r['same_day_ties_included']
    assert {i['booking_id'] for i in r['items']} == {'B9','B10'}
    assert r['selection'] == 'all' and not r['excluded_internal_transfers']
    assert 'cannot tell which happened last' in r['explanation']
    assert '2026-11-26' in r['explanation'] and 'today' not in r['explanation']
    assert r['debit_chf'] == '10.00' and r['credit_chf'] == '50.00'
    assert 'purchase-channel filter' in r['note']
    assert len(calls) == 2


def test_recent_query_preserves_account_and_direction(monkeypatch):
    async def api(token, path, params=None):
        if path == '/accounts':
            return {'items':[{'account_id':'ANY-ACCOUNT','type':'current'}]}
        assert path == '/bookings'
        assert params['account'] == 'ANY-ACCOUNT' and params['direction'] == 'credit'
        return {'items':[booking('B1','12.00','salary',day='2026-11-25')], 'total':1}
    monkeypatch.setattr(banking,'bank_get',api)
    r=run(banking.get_recent_transactions('any-token',count=5,account_id='ANY-ACCOUNT',direction='credit'))
    assert r['count']==1 and r['items'][0]['amount_chf']=='12.00'


def test_recent_request_validates_count():
    for count in [0,101,True,'1']:
        with pytest.raises(ValueError):
            run(banking.get_recent_transactions('token',count=count))



def test_account_type_resolution_is_token_scoped_and_ambiguous_savings_refused(monkeypatch):
    async def api(token, path, params=None):
        assert token=='owner' and path=='/accounts'
        return {'items':[{'account_id':'ACTUAL-CURRENT','type':'current'},
                         {'account_id':'S1','type':'savings'}, {'account_id':'S2','type':'savings'}]}
    monkeypatch.setattr(banking,'bank_get',api)
    assert run(banking.resolve_account_id('owner','current'))=='ACTUAL-CURRENT'
    with pytest.raises(ValueError, match='ambiguous'):
        run(banking.resolve_account_id('owner','savings'))


def test_grounding_accepts_a_debits_charge_magnitude():
    reply, grounded=banking.grounded_reply('Your Lidl debit was CHF 48.51.', [{'items':[{'amount_chf':'-48.51'}]}])
    assert grounded and '48.51' in reply


@pytest.mark.parametrize('reply', [
    'Due 30.11 (dentist)',
    'Fällig am 30.11.2026 (Zahnarzt).',
    'Zahlbar bis 01.12, dann am 15.12.',
    'Vom 27.11.2026 bis 26.12.2026.',
    'Die Rechnung ist am 30.11. fällig: CHF 440.00.',
    'Due 29.02.2028.',
])
def test_swiss_dates_are_not_financial_amounts(reply):
    actual, grounded = banking.grounded_reply(reply, [{'total_chf':'440.00'}])
    assert grounded and actual == reply


@pytest.mark.parametrize('reply', [
    'The dentist costs CHF 30.11.',
    'The dentist costs 30.11 CHF.',
    'Due 30.11, amount CHF 999.99.',
    'Fällig am 30.11.2026; Betrag 999.99.',
])
def test_date_exclusion_does_not_hide_unsupported_money(reply):
    actual, grounded = banking.grounded_reply(reply, [{'total_chf':'440.00'}])
    assert not grounded and actual != reply


@pytest.mark.parametrize('question', [
    'Add the dentist bill to my list and show the dashboard',
    'Add the dentist bill to my list and show the widget on my dashboard.',
    'Save this to my dashboard.',
    'Show my dashboard widgets.',
    'How do I create a widget?',
    'Could you explain how to create a widget?',
    "Don't create a widget.",
    "Don't make a widget.",
    "Never build a widget.",
])
def test_widget_mentions_and_navigation_do_not_authorize_saves(question):
    assert not banking.widget_requested(question)


@pytest.mark.parametrize('question', [
    'Create a widget listing upcoming payments.',
    'Add an upcoming payments widget to my dashboard.',
    'Save this as a widget.',
    'Save this chart as a widget on my dashboard.',
    'Pin this widget to my dashboard.',
    'Erstelle ein Widget mit meinen Zahlungen.',
    'Speichere das als Widget.',
])
def test_explicit_widget_requests_are_still_supported(question):
    assert banking.widget_requested(question)


def test_non_widget_request_cannot_trigger_save_even_if_model_calls_tool(monkeypatch):
    monkeypatch.setattr(banking, 'LLM_NAME', 'apertus-v1-5-70b')
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://example.invalid')
    monkeypatch.setattr(banking, 'LLM_API_KEY', 'test-only')
    async def api(token, path, params=None):
        return {'first_name':'Verified','last_name':'Customer'} if path=='/customer' else {'today':'2026-11-27'}
    analysis=banking.remember('actual',{'kind':'upcoming','title':'Bills','items':[{'amount_chf':'440.00'}]})
    class ToolMessage:
        def __init__(self,name,args):
            self.name,self.args=name,args
            self.tool_calls=[SimpleNamespace(id='call1',function=SimpleNamespace(name=name,arguments=args))]
        def model_dump(self,**kwargs):
            return {'role':'assistant','tool_calls':[{'id':'call1','type':'function','function':{'name':self.name,'arguments':self.args}}]}
    replies=iter([ToolMessage('get_upcoming_payments','{}'),
                  ToolMessage('save_widget','{"analysis_id":"'+analysis['analysis_id']+'"}'),
                  SimpleNamespace(content='See the bill list.',tool_calls=None)])
    async def complete(messages,tools):return next(replies)
    async def run_tool(name,args,token):
        if name=='get_upcoming_payments':return analysis
        pytest.fail('A navigation/list request must never reach the save tool')
    async def unexpected_save(*args,**kwargs):
        pytest.fail('A navigation/list request must never auto-save a widget')
    monkeypatch.setattr(banking,'bank_get',api)
    monkeypatch.setattr(banking,'complete',complete)
    monkeypatch.setattr(banking,'run_tool',run_tool)
    monkeypatch.setattr(banking,'save_widget',unexpected_save)
    response=TestClient(banking.app).post('/api/chat',json={
        'messages':[{'role':'user','content':'Add the dentist bill to my list and show the dashboard'}],
        'context':{'access_token':'actual'}})
    assert response.status_code==200
    assert not any(r.get('kind')=='widget_saved' for r in response.json()['results'])


@pytest.mark.parametrize('reference_state', ['valid', 'foreign', 'expired'])
def test_followup_save_uses_only_owned_live_previous_snapshot(monkeypatch, reference_state):
    monkeypatch.setattr(banking, 'LLM_NAME', 'apertus-v1-5-70b')
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://example.invalid')
    monkeypatch.setattr(banking, 'LLM_API_KEY', 'test-only')
    owner = 'another-customer' if reference_state == 'foreign' else 'actual'
    analysis = banking.remember(owner, {'kind':'upcoming','title':'Specific period',
        'from_date':'2026-11-27','to_date':'2026-12-23','account_id':'PRIVATE',
        'items':[{'amount_chf':'440.00'}]})
    reference = analysis['analysis_id']
    if reference_state == 'expired':
        created, digest, result = banking.RESULTS[reference]
        banking.RESULTS[reference] = (created - 1801, digest, result)
    async def api(token, path, params=None):
        assert token == 'actual'
        return {'first_name':'Verified','last_name':'Customer'} if path == '/customer' else {'today':'2026-11-27'}
    async def complete(messages, tools):
        assert (reference in messages[0]['content']) == (reference_state == 'valid')
        if reference_state == 'valid' and not saves:
            args = '{"analysis_id":"' + reference + '"}'
            data = {'role':'assistant','tool_calls':[{'id':'save1','type':'function',
                    'function':{'name':'save_widget','arguments':args}}]}
            return SimpleNamespace(tool_calls=[SimpleNamespace(id='save1',function=SimpleNamespace(
                name='save_widget',arguments=args))], model_dump=lambda **kw: data)
        return SimpleNamespace(content='Ready.', tool_calls=None)
    saves = []
    async def save(token, analysis_id, **kwargs):
        saves.append((token, analysis_id))
        return {'kind':'widget_saved','widget_id':'W1','dashboard_id':'D1'}
    monkeypatch.setattr(banking, 'bank_get', api)
    monkeypatch.setattr(banking, 'complete', complete)
    monkeypatch.setattr(banking, 'save_widget', save)
    monkeypatch.setitem(banking.LOCAL_TOOLS, 'save_widget', (save, banking.LOCAL_TOOLS['save_widget'][1]))
    response = TestClient(banking.app).post('/api/chat', json={
        'messages':[{'role':'user','content':'Save this as a widget'}],
        'last_analysis_id':reference, 'context':{'access_token':'actual'}})
    assert response.status_code == 200
    if reference_state == 'valid':
        assert saves == [('actual', reference)]
        assert response.json()['last_analysis_id'] == reference
    else:
        assert saves == []
        assert response.json()['last_analysis_id'] is None
        assert 'No widget was saved' in response.json()['reply']


def test_new_question_does_not_receive_previous_selection_reference(monkeypatch):
    monkeypatch.setattr(banking, 'LLM_NAME', 'apertus-v1-5-70b')
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://example.invalid')
    monkeypatch.setattr(banking, 'LLM_API_KEY', 'test-only')
    previous = banking.remember('actual', {'kind':'transactions','title':'Empty category', 'items':[]})
    async def api(token, path, params=None):
        return {'first_name':'Verified','last_name':'Customer'} if path == '/customer' else {'today':'2026-11-27'}
    async def complete(messages, tools):
        assert previous['analysis_id'] not in messages[0]['content']
        return SimpleNamespace(content='A fresh analysis.', tool_calls=None)
    monkeypatch.setattr(banking, 'bank_get', api)
    monkeypatch.setattr(banking, 'complete', complete)
    response = TestClient(banking.app).post('/api/chat', json={
        'messages':[{'role':'user','content':'Did I pay rent in each of the last three months?'}],
        'last_analysis_id':previous['analysis_id'],'context':{'access_token':'actual'}})
    assert response.status_code == 200


def test_generic_historical_query_resolves_account_type_before_api(monkeypatch):
    async def api(token, path, params=None):
        assert token == 'actual'
        if path == '/accounts':
            return {'items':[{'account_id':'TOKEN-OWNED-ID','type':'current'}]}
        if path == '/standing-orders':
            return {'items':[]}
        assert path == '/bookings' and params['account'] == 'TOKEN-OWNED-ID'
        return {'items':[], 'total':0}
    monkeypatch.setattr(banking, 'bank_get', api)
    result=run(banking.get_transactions('actual', '2026-10-01','2026-10-31', account_id='current'))
    assert result['account_id'] == 'TOKEN-OWNED-ID'


def test_account_balance_lookup_accepts_unique_type_without_including_savings(monkeypatch):
    async def api(token, path, params=None):
        assert token == 'actual' and path == '/accounts'
        return {'items':[{'account_id':'PRIVATE','type':'current','current_balance_chf':'10.00'},
                         {'account_id':'SAVINGS','type':'savings','current_balance_chf':'99.00'}]}
    monkeypatch.setattr(banking, 'bank_get', api)
    result=run(banking.get_accounts('actual','current'))
    assert [r['account_id'] for r in result['items']] == ['PRIVATE']
    assert result['total_current_accounts_chf'] == '10.00'


def test_new_widget_request_cannot_silently_save_unrelated_previous_analysis(monkeypatch):
    monkeypatch.setattr(banking, 'LLM_NAME', 'apertus-v1-5-70b')
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://example.invalid')
    monkeypatch.setattr(banking, 'LLM_API_KEY', 'test-only')
    previous = banking.remember('actual', {'kind':'transactions','title':'Old spending',
                                          'items':[{'amount_chf':'-12.00'}]})
    async def api(token, path, params=None):
        return {'first_name':'Verified','last_name':'Customer'} if path == '/customer' else {'today':'2026-11-27'}
    async def complete(messages, tools):
        return SimpleNamespace(content='Could not retrieve the new data.', tool_calls=None)
    async def unexpected_save(*args, **kw):
        pytest.fail('A new widget request must not auto-save an unrelated old result')
    monkeypatch.setattr(banking, 'bank_get', api)
    monkeypatch.setattr(banking, 'complete', complete)
    monkeypatch.setattr(banking, 'save_widget', unexpected_save)
    response=TestClient(banking.app).post('/api/chat',json={
        'messages':[{'role':'user','content':'Create a widget listing payments due in the next 30 days.'}],
        'last_analysis_id':previous['analysis_id'],'context':{'access_token':'actual'}})
    assert response.status_code == 200
    assert 'No widget was saved' in response.json()['reply']


@pytest.mark.parametrize('repair_state', ['valid', 'unsupported', 'unavailable'])
def test_grounding_repair_preserves_clarification_and_verified_cards(monkeypatch, repair_state):
    monkeypatch.setattr(banking, 'LLM_NAME', 'apertus-v1-5-70b')
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://example.invalid')
    monkeypatch.setattr(banking, 'LLM_API_KEY', 'test-only')
    async def api(token, path, params=None):
        assert token == 'actual'
        if path == '/customer': return {'first_name':'Verified','last_name':'Customer'}
        if path == '/system/info': return {'today':'2026-11-27'}
        assert path == '/accounts'
        return {'items':[{'account_id':'PRIVATE','type':'current','current_balance_chf':'10.00'}]}
    args='{}'
    dumped={'role':'assistant','tool_calls':[{'id':'c1','type':'function',
             'function':{'name':'get_accounts','arguments':args}}]}
    tool_message=SimpleNamespace(tool_calls=[SimpleNamespace(id='c1',function=SimpleNamespace(
        name='get_accounts',arguments=args))],model_dump=lambda **kw: dumped)
    calls=[]
    async def complete(messages, tools):
        calls.append((messages,tools))
        if len(calls)==1: return tool_message
        if len(calls)==2:
            return SimpleNamespace(content='When is the event? Your balance is CHF 999.99.',tool_calls=None)
        assert len(calls)==3 and tools == []
        assert [m['role'] for m in messages] == ['system','user']
        assert 'Preserve any question' in messages[0]['content']
        body=json.loads(messages[1]['content'])
        assert body['customer_question']=='Can my account cover costs until the next event?'
        assert body['verified_results'][0]['kind']=='accounts'
        assert '999.99' in body['rejected_draft']
        assert all('tool_calls' not in m and 'tool_call_id' not in m for m in messages)
        if repair_state=='unavailable': raise HTTPException(502,'Inference unavailable')
        return SimpleNamespace(content=('When is the event expected?' if repair_state=='valid'
                                        else 'Your balance is CHF 999.99.'),tool_calls=None)
    monkeypatch.setattr(banking, 'bank_get', api)
    monkeypatch.setattr(banking, 'complete', complete)
    response=TestClient(banking.app).post('/api/chat',json={
        'messages':[{'role':'user','content':'Can my account cover costs until the next event?'}],
        'context':{'access_token':'actual'}})
    assert response.status_code == 200
    body=response.json()
    assert body['results'][0]['items'][0]['current_balance_chf'] == '10.00'
    assert '999.99' not in body['reply']
    assert body['reply_rewritten'] == (repair_state=='valid')
    assert body['reply_grounded'] == (repair_state=='valid')
    if repair_state=='valid': assert body['reply'] == 'When is the event expected?'


def fake_tool_message(name, arguments='{}'):
    dumped={'role':'assistant','tool_calls':[{'id':'c1','type':'function',
             'function':{'name':name,'arguments':arguments}}]}
    return SimpleNamespace(tool_calls=[SimpleNamespace(id='c1',function=SimpleNamespace(
        name=name,arguments=arguments))],model_dump=lambda **kw: dumped)


def test_intermediate_historical_selection_does_not_end_requested_analysis(monkeypatch):
    monkeypatch.setattr(banking, 'LLM_NAME', 'apertus-v1-5-70b')
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://example.invalid')
    monkeypatch.setattr(banking, 'LLM_API_KEY', 'test-only')
    async def api(token, path, params=None):
        return {'first_name':'Verified','last_name':'Customer'} if path == '/customer' else {'today':'2026-11-27'}
    candidate=banking.remember('actual', {'kind':'transactions','items':[], 'count':0})
    selected=banking.remember('actual', {'kind':'transactions','items':[], 'selection':'subset',
        'explanation':'This is only an intermediate lookup.', 'replaces_analysis_id':candidate['analysis_id']})
    requested=banking.remember('actual', {'kind':'upcoming','items':[{'amount_chf':'12.00'}], 'total_chf':'12.00'})
    replies=iter([fake_tool_message('get_transactions'),fake_tool_message('present_result'),
                  fake_tool_message('get_upcoming_payments'),
                  SimpleNamespace(content='The listed bills are covered; everyday spending is excluded.',tool_calls=None)])
    async def complete(messages, tools): return next(replies)
    async def run_tool(name, args, token):
        assert token=='actual'
        return {'get_transactions':candidate,'present_result':selected,'get_upcoming_payments':requested}[name]
    monkeypatch.setattr(banking,'bank_get',api)
    monkeypatch.setattr(banking,'complete',complete)
    monkeypatch.setattr(banking,'run_tool',run_tool)
    response=TestClient(banking.app).post('/api/chat',json={
        'messages':[{'role':'user','content':'Check the bills until my confirmed date.'}],
        'context':{'access_token':'actual'}})
    body=response.json()
    assert response.status_code==200
    assert body['reply']=='The listed bills are covered; everyday spending is excluded.'
    assert any(r.get('total_chf')=='12.00' for r in body['results'])
    assert body['tools']==['get_transactions','present_result','get_upcoming_payments']


def test_unpresented_historical_candidates_are_not_displayed_or_saved(monkeypatch):
    monkeypatch.setattr(banking, 'LLM_NAME', 'apertus-v1-5-70b')
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://example.invalid')
    monkeypatch.setattr(banking, 'LLM_API_KEY', 'test-only')
    async def api(token, path, params=None):
        return {'first_name':'Verified','last_name':'Customer'} if path == '/customer' else {'today':'2026-11-27'}
    candidate=banking.remember('actual', {'kind':'transactions','items':[{'amount_chf':'-50.00'}]})
    replies=iter([fake_tool_message('get_transactions'),
                  SimpleNamespace(content='Please clarify the requested category.',tool_calls=None)])
    async def complete(messages, tools): return next(replies)
    async def run_tool(name, args, token): return candidate
    async def unexpected_save(*args,**kwargs): pytest.fail('Unselected candidates cannot be saved')
    monkeypatch.setattr(banking,'bank_get',api)
    monkeypatch.setattr(banking,'complete',complete)
    monkeypatch.setattr(banking,'run_tool',run_tool)
    monkeypatch.setattr(banking,'save_widget',unexpected_save)
    response=TestClient(banking.app).post('/api/chat',json={
        'messages':[{'role':'user','content':'Create a widget for this category.'}],
        'context':{'access_token':'actual'}})
    assert response.status_code==200
    assert response.json()['results']==[]
    assert 'No widget was saved' in response.json()['reply']


def test_unknown_event_date_returns_apertus_clarification_before_any_data_query(monkeypatch):
    monkeypatch.setattr(banking, 'LLM_NAME', 'apertus-v1-5-70b')
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://example.invalid')
    monkeypatch.setattr(banking, 'LLM_API_KEY', 'test-only')
    async def api(token, path, params=None):
        assert path in ('/customer','/system/info')
        return {'first_name':'Verified','last_name':'Customer'} if path == '/customer' else {'today':'2026-11-27'}
    async def plan(history, context):
        return banking.TimeframePlan(kind='future_period', needs_date=True, question='When do you expect the next event?')
    async def no_query(*args, **kwargs): pytest.fail('No banking analysis before the missing date is supplied')
    monkeypatch.setattr(banking,'bank_get',api)
    monkeypatch.setattr(banking,'plan_timeframe',plan)
    monkeypatch.setattr(banking,'complete',no_query)
    response=TestClient(banking.app).post('/api/chat',json={
        'messages':[{'role':'user','content':'Will my funds last until the next event?'}],
        'context':{'access_token':'actual'}})
    body=response.json()
    assert response.status_code==200 and body['results']==[] and body['tools']==[]
    assert body['reply']=='When do you expect the next event?'


def test_resolved_period_rejects_wrong_tool_and_silent_default_range(monkeypatch):
    monkeypatch.setattr(banking, 'LLM_NAME', 'apertus-v1-5-70b')
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://example.invalid')
    monkeypatch.setattr(banking, 'LLM_API_KEY', 'test-only')
    async def api(token, path, params=None):
        return {'first_name':'Verified','last_name':'Customer'} if path == '/customer' else {'today':'2026-11-27'}
    async def plan(history, context):
        return banking.TimeframePlan(kind='future_period',needs_date=False,from_date='2026-11-27',to_date='2026-12-23')
    replies=iter([fake_tool_message('get_transactions'),
        fake_tool_message('get_upcoming_payments','{"from_date":"2026-11-27","to_date":"2026-12-26","account_id":"PRIVATE"}'),
        fake_tool_message('get_upcoming_payments','{"from_date":"2026-11-27","to_date":"2026-12-23","account_id":"PRIVATE"}'),
        SimpleNamespace(content='The listed bills have been checked.',tool_calls=None)])
    async def complete(messages, tools):
        assert {t['function']['name'] for t in tools} == {'get_accounts','get_upcoming_payments'}
        return next(replies)
    calls=[]
    async def run_tool(name,args,token):
        calls.append((name,args,token))
        return banking.remember(token,{'kind':'upcoming','items':[{'amount_chf':'10.00'}]})
    monkeypatch.setattr(banking,'bank_get',api)
    monkeypatch.setattr(banking,'plan_timeframe',plan)
    monkeypatch.setattr(banking,'complete',complete)
    monkeypatch.setattr(banking,'run_tool',run_tool)
    response=TestClient(banking.app).post('/api/chat',json={
        'messages':[{'role':'user','content':'Use the date I confirmed for the bill check.'}],
        'context':{'access_token':'actual'}})
    assert response.status_code==200
    assert len(calls)==1 and calls[0][0]=='get_upcoming_payments'
    assert calls[0][1]['to_date']=='2026-12-23' and calls[0][2]=='actual'


def test_rejected_amount_log_does_not_include_draft_or_token(caplog):
    draft='Private bearer secret-token. The amount is CHF 999.99.'
    reply,valid=banking.grounded_reply(draft,[])
    assert not valid and 'below' not in reply.lower()
    assert [r.getMessage() for r in caplog.records] == ['rejected_amount=999.99']
    assert 'secret-token' not in caplog.text and 'Private bearer' not in caplog.text


def test_repair_summary_is_compact_and_excludes_authentication_and_tool_history():
    result={'kind':'upcoming','current_balance_chf':'100.00','total_chf':'90.00','remaining_chf':'10.00',
            'listed_bills_covered':True,'items':[{'private_description':'do not copy'}]*1000,
            'access_token':'secret-token','analysis_id':'opaque-reference'}
    messages=banking.repair_request('Can the bills be covered?',[result],'Unsupported CHF 999.99.')
    assert [m['role'] for m in messages]==['system','user']
    assert len(json.dumps(messages))<2000
    assert 'secret-token' not in json.dumps(messages) and 'opaque-reference' not in json.dumps(messages)
    assert 'private_description' not in json.dumps(messages)
    summary=json.loads(messages[1]['content'])['verified_results'][0]
    assert summary['listed_bills_covered'] is True and summary['remaining_chf']=='10.00'


def test_empty_model_reply_without_cards_has_truthful_fallback(monkeypatch):
    monkeypatch.setattr(banking,'LLM_NAME','apertus-v1-5-70b')
    monkeypatch.setattr(banking,'LLM_BASE_URL','https://example.invalid')
    monkeypatch.setattr(banking,'LLM_API_KEY','test-only')
    async def api(token,path,params=None):
        return {'first_name':'Verified','last_name':'Customer'} if path=='/customer' else {'today':'2026-11-27'}
    async def complete(messages,tools): return SimpleNamespace(content=None,tool_calls=None)
    monkeypatch.setattr(banking,'bank_get',api)
    monkeypatch.setattr(banking,'complete',complete)
    body=TestClient(banking.app).post('/api/chat',json={
        'messages':[{'role':'user','content':'Can you explain this?'}],
        'context':{'access_token':'actual'}}).json()
    assert body['results']==[]
    assert 'below' not in body['reply'].lower() and 'could not verify' in body['reply']


@pytest.mark.parametrize('requires_subset',[False,True])
@pytest.mark.parametrize('save_as_widget',[False,True])
def test_skipped_selection_defaults_to_all_only_for_broad_historical_queries(monkeypatch,requires_subset,save_as_widget):
    monkeypatch.setattr(banking,'LLM_NAME','apertus-v1-5-70b')
    monkeypatch.setattr(banking,'LLM_BASE_URL','https://example.invalid')
    monkeypatch.setattr(banking,'LLM_API_KEY','test-only')
    rows=[booking('B1','-12.00',day='2026-05-02'),booking('B2','-24.00',day='2026-06-03')]
    async def api(token,path,params=None):
        assert token=='actual'
        if path=='/customer': return {'first_name':'Verified','last_name':'Customer'}
        if path=='/system/info': return {'today':'2026-11-27'}
        if path=='/standing-orders': return {'items':[]}
        if path=='/dashboards': return {'items':[{'id':'D1','is_default':True}]}
        if path=='/dashboards/D1': return {'widgets':[]}  # layout read to place the widget
        assert path=='/bookings'
        return {'items':rows,'total':2}
    async def plan(history,context):
        return banking.TimeframePlan(kind='historical_period',needs_date=False,
            from_date='2026-05-01',to_date='2026-10-31',requires_subset=requires_subset)
    replies=iter([fake_tool_message('get_transactions',json.dumps({'from_date':'2026-05-01',
        'to_date':'2026-10-31','direction':'debit','group_by':'month','display':'bar'})),
        SimpleNamespace(content='The requested analysis is ready.',tool_calls=None)])
    async def complete(messages,tools): return next(replies)
    async def post(token,path,payload):
        assert token=='actual' and path=='/dashboards/D1/widgets'
        assert payload['custom']['spec']['data'][0]['value']==12.0
        return {'id':'W1'}
    monkeypatch.setattr(banking,'bank_post',post)
    monkeypatch.setattr(banking,'bank_get',api)
    monkeypatch.setattr(banking,'plan_timeframe',plan)
    monkeypatch.setattr(banking,'complete',complete)
    body=TestClient(banking.app).post('/api/chat',json={
        'messages':[{'role':'user','content':('Create a widget of the requested historical chart.' if save_as_widget else 'Show the requested historical chart.')}],
        'context':{'access_token':'actual'}}).json()
    if requires_subset:
        assert body['results']==[]
    else:
        result=body['results'][0]
        assert result['selection']=='all' and result['selection_defaulted'] is True
        assert result['debit_chf']=='36.00' and result['count']==2 and result['display']=='bar'
        assert [m['debit_chf'] for m in result['months']]==['12.00','24.00','0.00','0.00','0.00','0.00']
        assert {i['booking_id'] for i in result['items']}=={'B1','B2'}
        assert body['last_analysis_id']==result['analysis_id']
        assert any(r['kind']=='widget_saved' for r in body['results']) is save_as_widget
