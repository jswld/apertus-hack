import asyncio
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

spec = importlib.util.spec_from_file_location('stream_app', Path(__file__).parents[1] / 'app.py')
banking = importlib.util.module_from_spec(spec)
spec.loader.exec_module(banking)


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(banking, 'LLM_NAME', 'apertus-v1-5-70b')
    monkeypatch.setattr(banking, 'LLM_PLANNER_NAME', 'apertus-v1-5-8b')
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://gateway.keera.ch/api/v1')
    monkeypatch.setattr(banking, 'BANKING_API_URL', 'http://localhost:8000/api')
    monkeypatch.setattr(banking, 'LLM_API_KEY', 'test-only')
    monkeypatch.setattr(banking, 'LLM_TOOL_CALLS', True)
    return {'messages': [{'role': 'user', 'content': 'Check my bills until 23 December.'}],
            'context': {'access_token': 'test-session-secret'}}


def tool_message(name, arguments):
    call = {'id': name, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)}}
    return SimpleNamespace(content=None, tool_calls=[SimpleNamespace(id=name, function=SimpleNamespace(**call['function']))],
                           model_dump=lambda **kwargs: {'role': 'assistant', 'tool_calls': [call]})


def mock_pipeline(monkeypatch):
    async def bank(token, path, params=None):
        assert token == 'test-session-secret'
        if path == '/customer':
            return {'first_name': 'Test', 'last_name': 'Customer'}
        if path == '/system/info':
            return {'today': '2026-11-27'}
        if path == '/accounts':
            return {'items': [{'account_id': 'PRIVATE', 'type': 'current', 'name': 'Private', 'currency': 'CHF', 'current_balance_chf': '100.00'}]}
        assert path == '/upcoming-payments'
        return {'items': [{'due_date': '2026-12-01', 'source_id': 'P1', 'payee_name': 'Test payee',
                           'type': 'payment', 'currency': 'CHF', 'amount_chf': '20.00'}]}

    async def plan(history, context):
        return banking.TimeframePlan(kind='future_period', needs_date=False, from_date='2026-11-27', to_date='2026-12-23')

    replies = [tool_message('get_accounts', {}), tool_message('get_upcoming_payments',
        {'account_id': 'PRIVATE', 'from_date': '2026-11-27', 'to_date': '2026-12-23'}),
        SimpleNamespace(content='The listed bills are covered; living costs are not included.', tool_calls=None)]
    count = 0

    async def complete(messages, tools):
        nonlocal count
        reply = replies[count % len(replies)]
        count += 1
        return reply

    monkeypatch.setattr(banking, 'bank_get', bank)
    monkeypatch.setattr(banking, 'plan_timeframe', plan)
    monkeypatch.setattr(banking, 'complete', complete)


def test_json_and_stream_share_arithmetic_sources_and_receipt(monkeypatch, configured):
    mock_pipeline(monkeypatch)
    client = TestClient(banking.app)
    plain = client.post('/api/chat', json=configured).json()
    response = client.post('/api/chat/stream', json=configured)
    assert response.headers['content-type'].startswith('application/x-ndjson')
    assert response.headers['cache-control'] == 'no-store'
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[0]['type'] == 'step' and events[0]['step']['status'] == 'running'
    assert [e['type'] for e in events].count('final') == 1 and events[-1]['type'] == 'final'
    streamed = events[-1]['data']
    for result in (plain, streamed):
        assert result['results'][-1]['remaining_chf'] == '80.00'
        assert result['reply_grounded']
        assert result['planner_model'] == 'apertus-v1-5-8b'
        receipt = result['receipt']
        assert receipt['models'] == ['apertus-v1-5-8b', 'apertus-v1-5-70b']
        assert all(step['status'] == 'done' for step in receipt['steps'])
        assert any('1 matched records' in step['label'] and '2026-12-23' in step['label'] for step in receipt['steps'])
        assert any(source['path'] == '/payments?tab=pending' for step in receipt['steps'] for source in step['sources'])
        assert any(step['label'] == 'Totals calculated in code' for step in receipt['steps'])
        assert 'test-session-secret' not in json.dumps(receipt)
    assert plain['receipt'] == streamed['receipt']


@pytest.mark.parametrize('failure', [HTTPException(401, 'Banking session expired. Log in again.'), RuntimeError('private-token-value')])
def test_stream_errors_are_terminal_safe_and_leave_failed_receipt(monkeypatch, configured, failure):
    async def fail(*args, **kwargs):
        raise failure
    monkeypatch.setattr(banking, 'bank_get', fail)
    response = TestClient(banking.app).post('/api/chat/stream', json=configured)
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1]['type'] == 'error' and not any(e['type'] == 'final' for e in events)
    assert events[-1]['receipt']['steps'][0]['status'] == 'failed'
    assert 'private-token-value' not in response.text and 'test-session-secret' not in response.text
    assert events[-1]['status_code'] == (401 if isinstance(failure, HTTPException) else 502)


def test_first_event_precedes_completion_and_disconnect_cancels_work(monkeypatch, configured):
    async def check():
        stopped = asyncio.Event()
        async def waiting(request, trace):
            try:
                await trace.start('Understanding your question', model='apertus-v1-5-8b')
                await asyncio.Event().wait()
            finally:
                stopped.set()
        monkeypatch.setattr(banking, 'run_chat', waiting)
        stream = banking.chat_events(banking.ChatRequest(**configured))
        first = json.loads(await asyncio.wait_for(anext(stream), timeout=1))
        assert first['type'] == 'step' and not stopped.is_set()
        await stream.aclose()
        assert stopped.is_set()
    asyncio.run(check())


def test_planner_uses_its_configured_model_without_authentication_context(monkeypatch, configured):
    seen = []
    async def create(**kwargs):
        seen.append(kwargs)
        function = SimpleNamespace(name='resolve_timeframe', arguments=json.dumps({'kind': 'future_period',
            'needs_date': False, 'from_date': '2026-11-27', 'to_date': '2026-12-23', 'requires_subset': False}))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=[SimpleNamespace(function=function)]))])
    monkeypatch.setattr(banking, 'llm', SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    plan = asyncio.run(banking.plan_timeframe([banking.Message(**configured['messages'][0])],
        {'today': '2026-11-27', 'access_token': 'private-token-value'}))
    assert plan.to_date == '2026-12-23' and seen[0]['model'] == 'apertus-v1-5-8b'
    assert 'private-token-value' not in json.dumps(seen)
    monkeypatch.setattr(banking, 'LLM_PLANNER_NAME', 'apertus-v1-5-70b')
    asyncio.run(banking.plan_timeframe([banking.Message(**configured['messages'][0])], {'today': '2026-11-27'}))
    assert seen[-1]['model'] == 'apertus-v1-5-70b'


def test_unknown_endpoints_do_not_claim_bank_only_processing(monkeypatch, configured):
    assert 'no external services' in banking.processing_notice()['notice']
    assert 'Keera' in banking.processing_notice()['detail']
    monkeypatch.setattr(banking, 'LLM_BASE_URL', 'https://unverified.example/v1')
    assert 'no external services' not in banking.processing_notice()['notice']
    assert 'not been verified' in banking.processing_notice()['detail']


def test_failed_explanation_repair_is_not_left_running(monkeypatch):
    async def fail(*args):
        raise HTTPException(502, 'Apertus unavailable')
    monkeypatch.setattr(banking, 'complete', fail)
    async def check():
        trace = banking.RequestTrace()
        with pytest.raises(HTTPException):
            await banking.traced_complete([], [], trace, repair=True)
        assert trace.steps[0]['status'] == 'failed'
    asyncio.run(check())


def test_receipt_only_links_to_supported_local_sources():
    result = {'items': [{'source_path': 'javascript:alert(1)'}, {'source_path': 'https://external.example'},
                        {'source_path': '/payments?tab=pending'}, {'source_path': '/payments?tab=pending'}]}
    assert banking.receipt_sources(result) == [{'path': '/payments?tab=pending', 'label': 'Open source list'}]


def test_browser_stream_parser_handles_chunk_boundaries_errors_and_early_eof():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node required for the browser stream-parser check')
    html = (Path(__file__).parents[1] / 'index.html').read_text()
    source = html[html.index('async function readChatStream('):html.index('async function ask(')]
    script = source + '''
const assert=require('node:assert/strict');
const encoded=new TextEncoder().encode(JSON.stringify({type:'step',step:{id:0,label:'Reading · bookings'}})+'\\n'+JSON.stringify({type:'final',data:{reply:'Ready ✓'}})+'\\n');
const response=()=>new Response(new ReadableStream({start(controller){for(const byte of encoded)controller.enqueue(new Uint8Array([byte]));controller.close()}}));
(async()=>{
 const steps=[];const final=await readChatStream(response(),s=>steps.push(s));
 assert.equal(final.reply,'Ready ✓');assert.equal(steps[0].label,'Reading · bookings');
 await assert.rejects(readChatStream(new Response('{"type":"step","step":{"id":0}}\\n'),()=>{}),/connection ended/);
 await assert.rejects(readChatStream(new Response('{"type":"error","detail":"Session expired","receipt":{"steps":[]}}\\n'),()=>{}),error=>error.message==='Session expired'&&error.receipt.steps.length===0);
 await assert.rejects(readChatStream(new Response('{"type":"final","data":{}}\\n{"type":"step","step":{}}\\n'),()=>{}),/after the final/);
})().catch(error=>{console.error(error);process.exit(1)});
'''
    result = subprocess.run([node], input=script, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_recent_receipt_ignores_unused_planner_calendar_bounds(monkeypatch):
    async def plan(history, context):
        return banking.TimeframePlan(kind="recent_records", needs_date=False, from_date="2026-08-01", to_date="2026-10-31")
    monkeypatch.setattr(banking, "plan_timeframe", plan)
    async def check():
        trace = banking.RequestTrace()
        await banking.traced_plan([], {}, trace)
        assert trace.steps[0]["label"] == "Requested newest-record lookup resolved"
        assert "2026-08" not in json.dumps(trace.payload())
    asyncio.run(check())
