import asyncio
import csv
import importlib.util
import json
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('money_flow_app', ROOT / 'app.py')
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


def row(ident, amount, kind='debit_card', **extra):
    return dict(booking_id=ident, amount=str(amount), currency='CHF', account_id='PRIVATE',
                booking_date='2026-10-12', transaction_type=kind, **extra)


def api_fixture(monkeypatch, rows, accounts=None):
    accounts = accounts or [dict(account_id='PRIVATE', name='Private account', type='current', iban='CH 01'),
                            dict(account_id='SAV', name='Emergency savings', type='savings', iban='CH 02')]
    calls = []
    async def api(token, path, params=None):
        assert token == 'owner'
        calls.append((path, params))
        if path == '/accounts':
            return {'items': accounts}
        if path == '/customer':
            return {'first_name': 'Verified', 'last_name': 'Customer'}
        if path == '/system/info':
            return {'today': '2026-11-27'}
        assert path == '/bookings'
        assert params['account'] == accounts[0]['account_id']
        assert params['from'] == '2026-10-01' and params['to'] == '2026-10-31'
        assert 'direction' not in params and 'q' not in params
        start = params['offset']
        return {'items': rows[start:start+params['limit']], 'total': len(rows)}
    monkeypatch.setattr(a, 'bank_get', api)
    return calls


def flow():
    return asyncio.run(a.get_money_flow('owner', '2026-10-01', '2026-10-31'))


def assert_balanced(result):
    for column in (0, 2):
        assert sum((Decimal(n['amount_chf']) for n in result['nodes'] if n['column'] == column), Decimal(0)) == Decimal(result['total_flow_chf'])
    for n in result['nodes']:
        incoming = sum((Decimal(l['amount_chf']) for l in result['links'] if l['to'] == n['id']), Decimal(0))
        outgoing = sum((Decimal(l['amount_chf']) for l in result['links'] if l['from'] == n['id']), Decimal(0))
        assert (outgoing if n['column'] == 0 else incoming) == Decimal(n['amount_chf'])
        if n['column'] == 1:
            assert incoming == outgoing


def test_grouping_paging_own_transfers_and_exact_decimal(monkeypatch):
    rows = [row('S', '100', 'salary'), row('I', '20', 'incoming_transfer'),
            row('T', '10', 'account_transfer', counterparty_iban='ch02'), row('O', '0.30', 'interest'),
            row('R', '-20', 'standing_order'), row('C', '-0.10'), row('C2', '-0.20'),
            row('E', '-10', 'ebill'), row('Q', '-8', 'qr_bill'), row('D', '-2', 'direct_debit'),
            row('A', '-5', 'atm'), row('W', '-1', 'twint_p2p'), row('W2', '-2', 'twint_merchant'),
            row('X', '-7', 'account_transfer'), row('F', '-0.25', 'fee'), row('Z', '0')]
    monkeypatch.setattr(a, 'PAGE_SIZE', 2)
    calls = api_fixture(monkeypatch, rows)
    result = flow()
    amounts = {n['id']: n['amount_chf'] for n in result['nodes']}
    assert amounts == {'source_salary': '100.00', 'source_incoming': '20.00', 'source_savings': '10.00',
        'source_smaller': '0.30', 'use_standing_orders': '20.00', 'use_bills': '20.00',
        'use_cash': '5.00', 'use_twint': '3.00', 'use_transfers': '7.00', 'use_smaller': '0.55',
        'balance': '74.75', 'account': '130.30'}
    savings = next(n for n in result['nodes'] if n['id'] == 'source_savings')
    assert savings['own_account_transfer'] and savings['source_accounts'][0]['name'] == 'Emergency savings'
    assert savings['booking_ids'] == ['T'] and savings['source_path'] == '/movements?ids=T'
    assert result['savings_used_chf'] == '10.00'
    prose_context = a.money_flow_reply_request('Where did my money go?', result)
    prose_facts = json.loads(prose_context[1]['content'])['verified_facts']
    assert prose_facts['used_savings'] and prose_facts['savings_used_chf'] == '10.00'
    assert 'booking_ids' not in json.dumps(prose_facts)
    assert result['total_out_chf'] == '55.55' and result['difference_chf'] == '74.75'
    assert len([c for c in calls if c[0] == '/bookings']) == 8
    assert_balanced(result)


@pytest.mark.parametrize('amounts,balance,column,flow_total', [
    (['10', '-15'], '5.00', 0, '15.00'), (['10', '-8'], '2.00', 2, '10.00'),
    (['10', '-10'], None, None, '10.00'), ([], None, None, '0.00'),
    (['-0.10', '-0.20'], '0.30', 0, '0.30'), (['5'], '5.00', 2, '5.00')])
def test_balance_band_both_directions_equal_empty_and_single_side(monkeypatch, amounts, balance, column, flow_total):
    api_fixture(monkeypatch, [row(str(i), v) for i, v in enumerate(amounts)])
    result = flow()
    band = next((n for n in result['nodes'] if n['id'] == 'balance'), None)
    assert result['total_flow_chf'] == flow_total
    if balance:
        assert band['amount_chf'] == balance and band['column'] == column
        assert band['balance_adjustment'] and 'not the closing' in band['note']
    else:
        assert band is None
    assert_balanced(result)


def test_unknown_transfer_source_does_not_invent_savings(monkeypatch):
    api_fixture(monkeypatch, [row('X', '10', 'account_transfer', counterparty_iban='CH999')])
    result = flow()
    assert result['savings_used_chf'] == '0.00'
    assert result['nodes'][0]['label'] == 'From your other accounts'
    assert result['nodes'][0]['own_account_transfer']


@pytest.mark.parametrize('problem,match', [('currency', 'CHF'), ('account_id', 'selected account'),
    ('booking_date', 'selected account'), ('duplicate', 'Repeated'), ('amount', 'Invalid')])
def test_invalid_records_never_produce_a_chart(monkeypatch, problem, match):
    entry = row('B', '1')
    if problem == 'duplicate':
        rows = [entry, entry]
    else:
        entry[problem] = {'currency': 'EUR', 'account_id': 'CHILD', 'booking_date': '2026-11-01', 'amount': 'NaN'}[problem]
        rows = [entry]
    api_fixture(monkeypatch, rows)
    with pytest.raises(ValueError, match=match):
        flow()


def test_incomplete_paging_and_unknown_account_fail(monkeypatch):
    async def api(token, path, params=None):
        if path == '/accounts':
            return {'items': [{'account_id': 'PRIVATE', 'type': 'current'}]}
        return {'items': [], 'total': 1}
    monkeypatch.setattr(a, 'bank_get', api)
    with pytest.raises(ValueError, match='incomplete'):
        flow()
    with pytest.raises(ValueError, match='unknown or ambiguous'):
        asyncio.run(a.get_money_flow('owner', '2026-10-01', '2026-10-31', 'NOT-OWNED'))


def test_daniela_october_from_supplied_csv(monkeypatch):
    data = ROOT.parents[1] / 'starter/resources/Demodaten/Daten_CSV/P3_Daniela_Ruegg'
    with (data / 'bookings.csv').open() as f:
        rows = [r for r in csv.DictReader(f) if r['account_id'] == 'ACC-PRIV' and '2026-10-01' <= r['booking_date'] <= '2026-10-31']
    with (data / 'accounts.csv').open() as f:
        accounts = list(csv.DictReader(f))
    monkeypatch.setattr(a, 'PAGE_SIZE', 7)
    api_fixture(monkeypatch, rows, accounts)
    result = flow()
    assert result['total_in_chf'] == '5252.12' and result['total_out_chf'] == '4636.02'
    assert result['difference_chf'] == '616.10'
    expected = {'Salary': '3002.12', 'Incoming transfers': '1050.00', 'From your savings': '1200.00',
        'Rent and standing orders': '1735.00', 'Card payments': '1754.48', 'Bills': '861.54',
        'Cash': '260.00', 'Smaller items': '25.00', 'Kept in the account': '616.10', 'Privatkonto': '5252.12'}
    assert {n['label']: n['amount_chf'] for n in result['nodes']} == expected
    for label, count in [('Card payments', 49), ('From your savings', 5)]:
        assert len(next(n for n in result['nodes'] if n['label'] == label)['booking_ids']) == count
    assert set(next(n for n in result['nodes'] if n['column'] == 1)['booking_ids']) == {r['booking_id'] for r in rows}
    assert result['largest_use'] == 'Card payments' and result['largest_source'] == 'Salary'
    assert_balanced(result)


def test_money_flow_amounts_are_grounded_and_traceable(monkeypatch):
    api_fixture(monkeypatch, [row('S', '100', 'salary'), row('C', '-12.34')])
    result = flow()
    assert a.grounded_reply('Card payments were CHF 12.34, leaving CHF 87.66 from the period.', [result])[1]
    assert not a.grounded_reply('Spending was CHF 999.99.', [result])[1]
    assert a.receipt_sources(result)[0]['path'].startswith('/movements?ids=')
    assert a.TOOL_STEPS['get_money_flow'] == 'Tracing money in and out'
    model = a.model_view(result)
    assert 'source_path' not in model and all('booking_ids' not in n and 'source_path' not in n for n in model['nodes'])
    assert model['nodes'][0]['amount_chf'] == '100.00'


def tool(name, args):
    call = {'id': name, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}
    return SimpleNamespace(content=None, tool_calls=[SimpleNamespace(id=name, function=SimpleNamespace(**call['function']))],
        model_dump=lambda **kwargs: {'role': 'assistant', 'tool_calls': [call]})


@pytest.mark.parametrize('question', ['Where did my money go in October?', 'Wohin ist mein Geld im Oktober geflossen?'])
@pytest.mark.parametrize('skips_tool', [False, True])
def test_historical_tool_policy_enforces_period_and_returns_chart(monkeypatch, question, skips_tool):
    for key, value in {'LLM_NAME': 'apertus-v1-5-70b', 'LLM_BASE_URL': 'https://example.invalid', 'LLM_API_KEY': 'test'}.items():
        monkeypatch.setattr(a, key, value)
    calls = api_fixture(monkeypatch, [row('S', '100', 'salary'), row('C', '-12.34')])
    async def plan(history, context):
        return a.TimeframePlan(kind='historical_period', needs_date=False, from_date='2026-10-01', to_date='2026-10-31', requires_subset=False)
    replies = iter(([SimpleNamespace(content='Unsupported prose without a chart.', tool_calls=None)] if skips_tool else []) +
                  [tool('get_money_flow', {'from_date': '2026-09-01', 'to_date': '2026-09-30'}),
                    tool('get_money_flow', {'from_date': '2026-10-01', 'to_date': '2026-10-31'}),
                    SimpleNamespace(content='The chart shows the booked money flows for October.', tool_calls=None)])
    async def complete(messages, tools):
        assert all(m['role'] != 'system' for m in messages[1:])
        if 'verified_facts' in messages[-1]['content']:
            assert tools == []
            assert json.loads(messages[-1]['content'])['verified_facts']['largest_use'] == 'Card payments'
        else:
            assert {t['function']['name'] for t in tools} in ({'get_accounts', 'get_transactions', 'get_money_flow', 'present_result'}, {'get_money_flow'})
        return next(replies)
    monkeypatch.setattr(a, 'plan_timeframe', plan)
    monkeypatch.setattr(a, 'complete', complete)
    response = TestClient(a.app).post('/api/chat', json={'messages': [{'role': 'user', 'content': question}], 'context': {'access_token': 'owner'}})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [r['kind'] for r in body['results']] == ['money_flow']
    assert len([c for c in calls if c[0] == '/bookings']) == 1
    assert any('Tracing money in and out' in s['label'] for s in body['receipt']['steps'])


@pytest.mark.parametrize('kind', ['future_period', 'recent_records'])
def test_money_flow_is_not_allowed_by_unrelated_time_policies(monkeypatch, kind):
    for key, value in {'LLM_NAME': 'apertus-v1-5-70b', 'LLM_BASE_URL': 'https://example.invalid', 'LLM_API_KEY': 'test'}.items():
        monkeypatch.setattr(a, key, value)
    calls = api_fixture(monkeypatch, [])
    async def plan(history, context):
        return a.TimeframePlan(kind=kind, needs_date=False, from_date='2026-11-27' if kind == 'future_period' else '',
                               to_date='2026-12-23' if kind == 'future_period' else '')
    replies = iter([tool('get_money_flow', {'from_date': '2026-10-01', 'to_date': '2026-10-31'}),
                    SimpleNamespace(content='No chart was retrieved.', tool_calls=None)])
    async def complete(messages, tools):
        assert 'get_money_flow' not in {t['function']['name'] for t in tools}
        return next(replies)
    monkeypatch.setattr(a, 'plan_timeframe', plan)
    monkeypatch.setattr(a, 'complete', complete)
    response = TestClient(a.app).post('/api/chat', json={'messages': [{'role': 'user', 'content': 'Show the requested overview.'}],
                                                       'context': {'access_token': 'owner'}})
    assert response.status_code == 200, response.text
    assert response.json()['results'] == []
    assert all(path not in ('/bookings', '/accounts') for path, params in calls)


def test_money_flow_retry_requests_a_native_tool_call(monkeypatch):
    captured = {}
    async def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message='native reply')])
    monkeypatch.setattr(a, 'llm', SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    offered = [{'type': 'function', 'function': {'name': 'get_money_flow', 'parameters': a.LOCAL_TOOLS['get_money_flow'][1]}}]
    assert asyncio.run(a.complete([{'role': 'user', 'content': 'Show my money flow.'}], offered)) == 'native reply'
    assert captured['tool_choice'] == {'type': 'function', 'function': {'name': 'get_money_flow'}}


def test_money_flow_renderer_is_safe_responsive_and_navigable(monkeypatch):
    if not shutil.which('node'):
        pytest.skip('Node required')
    api_fixture(monkeypatch, [row('S', '100', 'salary'), row('C', '-12.34')])
    result = flow()
    result['nodes'][-1]['label'] = '<script>alert(1)</script>'
    html = (ROOT / 'index.html').read_text()
    renderer = html[html.index('function renderMoneyFlow('):html.index('function render(result)')]
    assert 'innerHTML' not in renderer and 'createElementNS' in renderer
    script = r"""
const assert=require('node:assert/strict');let panelWidth=340,opened=[];
class Element{
 constructor(tag){this.tag=tag;this.children=[];this.textContent='';this.attrs={};this.classList={add(){}}}
 append(n){this.children.push(n)}setAttribute(k,v){this.attrs[k]=v}
 replaceChildren(){this.children=[]}querySelector(){return null}
 getBoundingClientRect(){return {width:panelWidth}}get firstElementChild(){return this.children[0]}
 click(){this.onclick?.()}
}
const document={createElementNS:(ns,tag)=>new Element(tag)};
function node(tag,text,parent){const n=new Element(tag);n.textContent=text??'';parent?.append(n);return n}
const chf=n=>Number(n).toFixed(2);function table(){}
function source(parent,path,label){if(path){const b=node('button',label,parent);b.onclick=()=>opened.push(path)}}
function flat(e){return [e,...e.children.flatMap(flat)]}
""" + renderer + '\nconst result=' + json.dumps(result) + r""";
for(const width of [340,900]){
 panelWidth=width;const card=new Element('section');renderMoneyFlow(card,result);
 const all=flat(card),svg=all.find(e=>e.tag==='svg');assert(svg);
 assert(svg.attrs.viewBox.startsWith('0 0 '+Math.min(698,width)+' '));
 assert(all.some(e=>e.tag==='text'&&e.textContent==='<script>alert(1)</script>'));
 assert(!all.some(e=>e.tag==='script'));
 assert(all.some(e=>e.tag==='path'&&!e.attrs.d.includes('NaN')));
 assert(all.some(e=>e.tag==='text'&&e.textContent.startsWith('CHF 12.34')));
 const link=all.find(e=>e.attrs.role==='link');link.click();
 let prevented=false;link.onkeydown({key:'Enter',preventDefault(){prevented=true}});assert(prevented);
 assert(opened.at(-1).startsWith('/movements?ids='));
 assert(all.some(e=>e.tag==='title'&&e.textContent.includes('not the closing')));
}
"""
    completed = subprocess.run(['node'], input=script, text=True, capture_output=True)
    assert completed.returncode == 0, completed.stderr

@pytest.mark.parametrize('question', ['Where does my money go?', 'Show my money flow', 'Wohin ist mein Geld geflossen?'])
def test_unspecified_money_flow_asks_without_model_or_tools(monkeypatch, question):
    for key, value in {'LLM_NAME': 'apertus-v1-5-70b', 'LLM_BASE_URL': 'https://example.invalid', 'LLM_API_KEY': 'test'}.items():
        monkeypatch.setattr(a, key, value)
    calls = api_fixture(monkeypatch, [])
    async def forbidden(*args, **kwargs):
        raise AssertionError('No model call permitted before period selection')
    monkeypatch.setattr(a, 'plan_timeframe', forbidden)
    monkeypatch.setattr(a, 'complete', forbidden)
    body = TestClient(a.app).post('/api/chat', json={'messages': [{'role': 'user', 'content': question}], 'context': {'access_token': 'owner'}}).json()
    assert body['results'][0]['kind'] == 'period_choice'
    assert body['tools'] == []
    assert [path for path, _ in calls] == ['/customer', '/system/info']

@pytest.mark.parametrize('period', ['in October', 'last month', 'last 3 months', 'from 01.08.2026 to 31.10.2026', 'this year so far'])
def test_customer_period_is_recognised(period):
    assert a.money_flow_has_period('Where did my money go ' + period + '?', a.date(2026, 11, 27))


def test_picker_dates_follow_bank_clock():
    html = (ROOT / 'index.html').read_text()
    assert 'id="money-flow-entry"' in html
    code = html[html.index('function moneyFlowPeriods('):html.index('function renderPeriodChoice(')]
    script = "const assert=require('node:assert/strict');\n" + code + r'''
assert.deepEqual(moneyFlowPeriods('2026-11-27'),[
 ['Last month','2026-10-01','2026-10-31'],['Last 3 months','2026-08-01','2026-10-31'],
 ['Last 6 months','2026-05-01','2026-10-31'],['This year so far','2026-01-01','2026-11-27']]);
assert.deepEqual(moneyFlowPeriods('2024-03-10')[0],['Last month','2024-02-01','2024-02-29']);
assert.deepEqual(moneyFlowPeriods('2026-01-01')[1],['Last 3 months','2025-10-01','2025-12-31']);
'''
    result = subprocess.run(['node'], input=script, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


def test_smaller_items_preserve_exact_totals_sources_and_rounded_shares(monkeypatch):
    api_fixture(monkeypatch, [row('S', '100', 'salary'), row('A', '-0.10', 'atm'),
        row('W', '-0.20', 'twint_p2p'), row('C', '-33.33'), row('B', '-33.33', 'ebill'), row('R', '-33.04', 'standing_order')])
    result = flow()
    small = next(n for n in result['nodes'] if n['id'] == 'use_smaller')
    assert small['amount_chf'] == '0.30' and set(small['booking_ids']) == {'A', 'W'}
    assert {g['label'] for g in small['merged_groups']} == {'Cash', 'TWINT'}
    assert_balanced(result)
    for side in (0, 2):
        assert sum(n['share_pct'] for n in result['nodes'] if n['column'] == side) == 100

def test_period_range_comes_from_bank_not_browser(monkeypatch):
    async def api(token, path, params=None):
        assert token == 'owner' and path == '/system/info'
        return {'today': '2026-11-27', 'data_from': '2023-12-01', 'data_to': '2026-12-01'}
    monkeypatch.setattr(a, 'bank_get', api)
    response = TestClient(a.app).get('/api/money-flow/period-range', headers={'Authorization': 'Bearer owner'})
    assert response.status_code == 200
    assert response.json() == {'today': '2026-11-27', 'data_from': '2023-12-01', 'data_to': '2026-11-27'}
