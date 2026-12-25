import asyncio
import json
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.rest_mcp import router
from app.mcp.client import StdioMcpClient, StreamableHttpMcpClient, _resolve_stdio_executable
from app.mcp.manager import McpToolManager
from app.db.database import Database
from app.mcp.models import McpConnectionError, McpServerConfig, McpToolResult
from app.mcp.store import McpServerStore


@pytest.fixture
def store(tmp_path: Path) -> McpServerStore:
    db = Database(tmp_path / 'cine.db')
    db.initialize()
    return McpServerStore(db)


def stdio_payload(**overrides):
    return {
        'id': 'catalog', 'name': '本地片库', 'transport': 'stdio',
        'command': sys.executable, 'args': ['-u', 'server.py'],
        'env': {'TOKEN': 'secret-value'}, 'timeout_seconds': 10.0,
        **overrides,
    }


def test_store_crud_redacts_secrets_and_preserves_unspecified_keys(store: McpServerStore) -> None:
    created = store.create(stdio_payload(headers={'X-Key': 'header-secret'}))
    assert created.id == 'catalog'
    assert store.get('catalog').env == {'TOKEN': 'secret-value'}
    view = created.redacted()
    assert view['env_masked'] == {'TOKEN': '****alue'}
    assert view['headers_masked'] == {'X-Key': '****cret'}
    assert 'secret-value' not in json.dumps(view)

    updated = store.update('catalog', {'name': '新片库', 'env': {'MODE': 'safe'}})
    assert updated is not None
    assert updated.env == {'TOKEN': 'secret-value', 'MODE': 'safe'}
    assert store.update('catalog', {'remove_env_keys': ['TOKEN']}).env == {'MODE': 'safe'}
    assert store.delete('catalog') is True
    assert store.get('catalog') is None
    assert store.delete('catalog') is False


@pytest.mark.parametrize('payload', [
    {'id': '../bad'}, {'name': ' '}, {'name': 'x' * 121},
    {'transport': 'other'}, {'timeout_seconds': 2.99}, {'timeout_seconds': 120.1},
    {'command': 'python\nmalicious'}, {'args': ['bad\x00arg']},
    {'transport': 'streamable_http', 'url': 'https://user@example.com/mcp'},
    {'transport': 'streamable_http', 'url': 'https://example.com/mcp#fragment'},
    {'transport': 'streamable_http', 'url': 'https://example.com /mcp'},
])
def test_store_rejects_invalid_configuration_without_echoing_input(store: McpServerStore, payload: dict) -> None:
    with pytest.raises(ValueError) as error:
        store.create(stdio_payload(**payload))
    assert 'secret-value' not in str(error.value)


def test_store_refuses_to_forward_saved_headers_to_a_changed_url(store: McpServerStore) -> None:
    store.create({'id': 'remote', 'name': '远程', 'transport': 'streamable_http',
                 'url': 'https://old.example/mcp', 'headers': {'Authorization': 'Bearer private'}})
    with pytest.raises(ValueError, match='请求头'):
        store.update('remote', {'url': 'https://new.example/mcp'})
    changed = store.update('remote', {'url': 'https://new.example/mcp', 'clear_headers': True})
    assert changed.url == 'https://new.example/mcp' and changed.headers == {}


def test_store_generated_id_and_case_insensitive_header_updates(store):
    created = store.create({'name': '远程', 'transport': 'streamable_http', 'url': 'http://localhost:8080',
                            'headers': {'Authorization': 'first-secret', 'X-Key': 'keep-me'}})
    assert re.fullmatch('[a-zA-Z0-9_-]{1,64}', created.id)
    assert store.list_servers() == [created]
    updated = store.update(created.id, {'headers': {'authorization': 'second-secret'}})
    assert updated.headers == {'authorization': 'second-secret', 'X-Key': 'keep-me'}
    assert store.update(created.id, {'remove_header_keys': ['x-key']}).headers == {'authorization': 'second-secret'}
    assert store.update(created.id, {'clear_headers': True}).headers == {}
    assert store.update('missing', {}) is None


def test_store_changed_url_cannot_reuse_any_old_headers(store):
    store.create({'id': 'remote', 'name': '远程', 'transport': 'streamable_http',
                  'url': 'https://old.test', 'headers': {'Authorization': 'previous-secret'}})
    with pytest.raises(ValueError):
        store.update('remote', {'url': 'https://new.test', 'headers': {}})
    updated = store.update('remote', {'url': 'https://new.test', 'headers': {'X-Key': 'new-secret'}})
    assert updated.headers == {'X-Key': 'new-secret'}


def test_store_duplicate_id_never_overwrites(store):
    store.create(stdio_payload())
    with pytest.raises(ValueError):
        store.create(stdio_payload(name='another'))
    assert store.get('catalog').name == '本地片库'
    assert store.update('catalog', {'clear_env': True}).env == {}




def _fake_stdio_script(path: Path) -> Path:
    script = path / 'server.py'
    script.write_text('''import json, sys, time
print('starting fake MCP server', flush=True)
initialized = False
started = False
for line in sys.stdin:
    request = json.loads(line)
    method = request.get('method')
    if method == 'initialize':
        assert request['params']['protocolVersion'] == '2025-03-26'
        assert request['params']['clientInfo'] == {'name': 'cine-companion', 'version': '0.1.0'}
        started = True
        result = {'protocolVersion': '2025-03-26', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'fake', 'version': '1'}}
    elif method == 'notifications/initialized':
        assert started
        initialized = True
        continue
    elif method == 'tools/list':
        assert initialized
        cursor = request.get('params', {}).get('cursor')
        result = {'tools': [{'name': 'second', 'inputSchema': {'type': 'object', 'properties': {}}}]} if cursor else {'tools': [{'name': 'first', 'inputSchema': {'type': 'object', 'properties': {}}}], 'nextCursor': 'page-2'}
    elif method == 'tools/call':
        assert initialized
        mode = request['params']['arguments'].get('mode')
        if mode == 'timeout': time.sleep(2)
        text = 'x' * 15000 if mode == 'large' else 'fake result'
        result = {'content': [{'type': 'text', 'text': text}], 'isError': mode == 'error'}
        if mode == 'resource': result = {'content': [{'type': 'image', 'mimeType': 'image/png', 'data': 'huge-base64-payload'}, {'type': 'resource', 'resource': {'uri': 'file:///notes', 'text': 'note'}}]}
    else:
        result = {}
    print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': result}), flush=True)
''', encoding='utf-8')
    return script


@pytest.mark.asyncio
async def test_stdio_initializes_paginates_calls_and_truncates(tmp_path: Path) -> None:
    script = _fake_stdio_script(tmp_path)
    cfg = McpServerConfig('fake', 'Fake', 'stdio', command=sys.executable, args=('-u', str(script)))
    client = StdioMcpClient(cfg)
    assert [item['name'] for item in await client.list_tools()] == ['first', 'second']
    result = await client.call_tool('first', {})
    assert result.ok and result.text == 'fake result' and result.server_name == 'Fake'
    huge = await client.call_tool('first', {'mode': 'large'})
    assert len(huge.text) == 12000 and huge.truncated
    failure = await client.call_tool('first', {'mode': 'error'})
    assert not failure.ok and failure.is_error
    resource = await client.call_tool('first', {'mode': 'resource'})
    assert 'image/png' in resource.text and 'note' in resource.text
    assert 'huge-base64-payload' not in resource.text


@pytest.mark.asyncio
async def test_stdio_times_out_and_always_reaps_the_child(tmp_path: Path, monkeypatch) -> None:
    import app.mcp.client as module
    script = _fake_stdio_script(tmp_path)
    processes = []
    real_spawn = asyncio.create_subprocess_exec
    async def record_spawn(*args, **kwargs):
        process = await real_spawn(*args, **kwargs)
        processes.append(process)
        return process
    monkeypatch.setattr(module.asyncio, 'create_subprocess_exec', record_spawn)
    cfg = McpServerConfig('fake', 'Fake', 'stdio', command=sys.executable, args=('-u', str(script)),
                          env={'SENSITIVE': 'do-not-leak'}, timeout_seconds=0.2)
    with pytest.raises(McpConnectionError) as error:
        await StdioMcpClient(cfg).call_tool('first', {'mode': 'timeout'})
    assert error.value.status_code == 504
    assert 'do-not-leak' not in str(error.value)
    assert len(processes) == 1 and processes[0].returncode is not None


@pytest.mark.asyncio
async def test_stdio_missing_command_reports_sanitized_installation_guidance() -> None:
    cfg = McpServerConfig('bad', 'Missing', 'stdio', command='cine-companion-no-such-command', env={'TOKEN': 'secret-value'})
    with pytest.raises(McpConnectionError) as error:
        await StdioMcpClient(cfg).list_tools()
    assert error.value.status_code == 502 and '启动命令' in str(error.value)
    assert 'secret-value' not in str(error.value)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows executable shim handling")
def test_windows_resolves_npx_via_node_cli_and_keeps_python_direct(tmp_path: Path, monkeypatch) -> None:
    import app.mcp.client as module
    shim = tmp_path / 'npx.cmd'
    shim.write_text('@echo off', encoding='utf-8')
    cli = tmp_path / 'node_modules' / 'npm' / 'bin' / 'npx-cli.js'
    cli.parent.mkdir(parents=True)
    cli.write_text('// local fixture only', encoding='utf-8')
    paths = {'npx': str(shim), 'node': sys.executable}
    monkeypatch.setattr(module.shutil, 'which', lambda command: paths.get(command, sys.executable if command == sys.executable else None))
    executable, args = _resolve_stdio_executable('npx', ['-y', 'local-package'])
    assert executable == sys.executable
    assert args == [str(cli), '-y', 'local-package']
    assert _resolve_stdio_executable(sys.executable, ['-u']) == (sys.executable, ['-u'])


@pytest.mark.skipif(sys.platform != "win32", reason="Windows batch-file execution")
@pytest.mark.asyncio
async def test_windows_batch_shim_with_spaces_executes_without_shell_true(tmp_path: Path) -> None:
    script = _fake_stdio_script(tmp_path)
    shim = tmp_path / 'server shim.cmd'
    shim.write_text(f'@echo off\n"{sys.executable}" -u "{script}" %*\n', encoding='utf-8')
    cfg = McpServerConfig('shim', 'Shim', 'stdio', command=str(shim))
    assert (await StdioMcpClient(cfg).list_tools())[0]['name'] == 'first'


def _http_client(cfg, handler):
    injected = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)
    return StreamableHttpMcpClient(cfg, http_client=injected), injected


def _initialize_response():
    return {'protocolVersion': '2025-03-26', 'capabilities': {'tools': {}},
            'serverInfo': {'name': 'fake', 'version': '1'}}


@pytest.mark.asyncio
async def test_http_json_protocol_pagination_session_and_caller_owned_client() -> None:
    seen = []
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append((body, request.headers.get('mcp-session-id')))
        method = body['method']
        if method == 'notifications/initialized': return httpx.Response(202)
        if method == 'initialize': result = _initialize_response()
        elif method == 'tools/list':
            result = {'tools': [{'name': 'two'}]} if body.get('params', {}).get('cursor') else {'tools': [{'name': 'one'}], 'nextCursor': 'p2'}
        else: result = {'content': [{'type': 'text', 'text': 'found'}]}
        headers = {'Mcp-Session-Id': 'session-123'} if method == 'initialize' else {}
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': body['id'], 'result': result}, headers=headers)
    cfg = McpServerConfig('remote', 'Remote', 'streamable_http', url='https://example.test/mcp', headers={'Authorization': 'Bearer hidden'})
    client, injected = _http_client(cfg, handler)
    try:
        assert [t['name'] for t in await client.list_tools()] == ['one', 'two']
        assert (await client.call_tool('one', {})).text == 'found'
        assert not injected.is_closed
    finally:
        await injected.aclose()
    assert seen[0][0]['params']['protocolVersion'] == '2025-03-26'
    assert seen[0][0]['params']['clientInfo'] == {'name': 'cine-companion', 'version': '0.1.0'}
    assert seen[1][1] == seen[2][1] == 'session-123'


@pytest.mark.asyncio
async def test_http_parses_sse_multiline_comments_notifications_and_required_headers() -> None:
    seen_headers = []
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_headers.append((request.headers.get('accept'), request.headers.get('content-type')))
        if body['method'] == 'notifications/initialized': return httpx.Response(202)
        result = _initialize_response() if body['method'] == 'initialize' else {'tools': [{'name': 'sse-tool'}]}
        payload = json.dumps({'jsonrpc': '2.0', 'id': body['id'], 'result': result}, indent=2)
        preamble = ': heartbeat\nevent: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\n\n'
        event = 'event: message\n' + '\n'.join('data: ' + line for line in payload.splitlines()) + '\n\n'
        return httpx.Response(200, text=preamble + event, headers={'content-type': 'text/event-stream'})
    cfg = McpServerConfig('remote', 'Remote', 'streamable_http', url='https://example.test/mcp')
    client, injected = _http_client(cfg, handler)
    try:
        assert (await client.list_tools())[0]['name'] == 'sse-tool'
    finally:
        await injected.aclose()
    assert all('application/json' in accept and 'text/event-stream' in accept for accept, _ in seen_headers)
    assert all(content_type == 'application/json' for _, content_type in seen_headers)


@pytest.mark.parametrize('status, guidance', [(401, '鉴权'), (404, '路径'), (500, '异常'), (302, '重定向')])
@pytest.mark.asyncio
async def test_http_auth_path_server_and_redirect_failures_do_not_leak(status, guidance) -> None:
    requests = []
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url)
        return httpx.Response(status, text='Bearer leaked-secret', headers={'location': 'https://elsewhere.test'})
    cfg = McpServerConfig('remote', 'Remote', 'streamable_http', url='https://example.test/mcp', headers={'Authorization': 'Bearer leaked-secret'})
    client, injected = _http_client(cfg, handler)
    try:
        with pytest.raises(McpConnectionError) as error:
            await client.list_tools()
    finally:
        await injected.aclose()
    assert error.value.status_code == 502 and guidance in str(error.value)
    assert 'leaked-secret' not in str(error.value)
    assert len(requests) == 1


@pytest.mark.parametrize('mode', ['timeout', 'network', 'json', 'rpc'])
@pytest.mark.asyncio
async def test_http_timeout_network_json_and_rpc_errors_are_clean(mode) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if mode == 'timeout': raise httpx.ReadTimeout('private-input', request=request)
        if mode == 'network': raise httpx.ConnectError('private-input', request=request)
        if mode == 'json': return httpx.Response(200, text='private-input')
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': 1, 'error': {'code': -32603, 'message': 'private-input'}})
    cfg = McpServerConfig('remote', 'Remote', 'streamable_http', url='https://example.test/mcp', headers={'Authorization': 'private-input'})
    client, injected = _http_client(cfg, handler)
    try:
        with pytest.raises(McpConnectionError) as error:
            await client.list_tools()
    finally:
        await injected.aclose()
    assert error.value.status_code == (504 if mode == 'timeout' else 502)
    assert 'private-input' not in str(error.value)




class _FakeClient:
    def __init__(self, tools, failure=False):
        self.tools, self.failure = tools, failure
        self.calls = []
        self.discoveries = 0
    async def list_tools(self):
        self.discoveries += 1
        if self.failure:
            raise McpConnectionError(502, '无法连接到 MCP 服务。')
        return self.tools
    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return McpToolResult(True, 'external result')


class _Catalog:
    async def search(self, query, media_type=None):
        assert query == 'Dune' and media_type == 'movie'
        return [{'title': 'Dune', 'year': 2021, 'media_type': 'movie', 'overview': 'Desert politics', 'external_ratings': {'tmdb': 8.1}}]


@pytest.mark.asyncio
async def test_manager_builtin_search_formats_real_catalog_contract(store):
    manager = McpToolManager(store, cine_catalog=_Catalog())
    specs, errors = await manager.list_available_tools()
    assert not errors and specs[0].qualified_name == 'builtin__search_media'
    assert specs[0].server_name == '影视片库' and specs[0].is_builtin
    assert specs[0].input_schema['required'] == ['query']
    result = await manager.execute_tool('builtin__search_media', {'query': 'Dune', 'media_type': 'movie'})
    assert result.ok and all(value in result.text for value in ('Dune', '2021', '电影', 'Desert politics', '8.1'))


@pytest.mark.asyncio
async def test_manager_builtin_max_five_empty_results_and_invalid_arguments(store):
    class Catalog:
        async def search(self, query, media_type=None):
            return [{'title': f'Title {i}', 'media_type': 'tv', 'year': 2024} for i in range(7)] if query else []
    manager = McpToolManager(store, cine_catalog=Catalog())
    result = await manager.execute_tool('builtin__search_media', {'query': 'drama', 'media_type': 'tv'})
    assert result.ok and 'Title 4' in result.text and 'Title 5' not in result.text
    invalid = await manager.execute_tool('builtin__search_media', {'query': 9})
    assert not invalid.ok and invalid.is_error


@pytest.mark.asyncio
async def test_manager_filters_long_names_and_isolates_server_failures(store):
    raw_name = 'x' * 90
    store.create(stdio_payload(id='good', name='Good', allowed_tools=[raw_name]))
    store.create(stdio_payload(id='broken', name='Broken'))
    good = _FakeClient([{'name': raw_name, 'description': 'long tool', 'inputSchema': {'type': 'object', 'properties': {}}}, {'name': 'hidden'}])
    broken = _FakeClient([], failure=True)
    manager = McpToolManager(store, cine_catalog=_Catalog(), client_factory=lambda cfg: good if cfg.id == 'good' else broken)
    specs, errors = await manager.list_available_tools()
    assert len(specs) == 2 and len(errors) == 1 and errors[0]['server_id'] == 'broken'
    qualified = specs[1].qualified_name
    assert len(qualified) <= 64 and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', qualified)
    result = await manager.execute_tool(qualified, {'q': 'ok'})
    assert result.ok and good.calls == [(raw_name, {'q': 'ok'})]
    again, _ = await manager.list_available_tools(force_refresh=True)
    assert again[1].qualified_name == qualified


@pytest.mark.asyncio
async def test_manager_ttl_invalidation_disabled_servers_and_allowlist(store, monkeypatch):
    import app.mcp.manager as module
    clock = [100.0]
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock[0], perf_counter=time.perf_counter))
    store.create(stdio_payload(id='filtered', allowed_tools=['only']))
    store.create(stdio_payload(id='disabled', enabled=False))
    external = _FakeClient([{'name': 'hidden'}, {'name': 'only'}])
    manager = McpToolManager(store, client_factory=lambda cfg: external, cache_ttl_seconds=0.05)
    specs, errors = await manager.list_available_tools()
    assert not errors and [spec.name for spec in specs] == ['only']
    await manager.list_available_tools()
    assert external.discoveries == 1
    manager.invalidate_cache()
    await manager.list_available_tools()
    assert external.discoveries == 2
    clock[0] += 0.06
    await manager.list_available_tools()
    assert external.discoveries == 3


@pytest.mark.asyncio
async def test_manager_safe_names_do_not_alias_distinct_raw_names(store):
    store.create(stdio_payload(id='safe'))
    external = _FakeClient([{'name': 'find.items'}, {'name': 'find items'}, {'name': 'find_items'}])
    manager = McpToolManager(store, client_factory=lambda cfg: external)
    specs, _ = await manager.list_available_tools()
    assert len({spec.qualified_name for spec in specs}) == 3
    for spec in specs:
        assert re.fullmatch('[a-zA-Z0-9_-]{1,64}', spec.qualified_name)
        await manager.execute_tool(spec.qualified_name, {})
    assert [name for name, _ in external.calls] == ['find.items', 'find items', 'find_items']


@pytest.mark.asyncio
async def test_manager_test_draft_is_fresh_and_never_persists(store):
    external = _FakeClient([{'name': 'allowed'}, {'name': 'hidden'}])
    manager = McpToolManager(store, client_factory=lambda cfg: external)
    cfg = McpServerConfig('draft', 'Draft', 'stdio', command=sys.executable, allowed_tools=('allowed',))
    result = await manager.test_server(cfg)
    assert result['ok'] and result['server_name'] == 'Draft' and result['latency_ms'] >= 0
    assert [tool['name'] for tool in result['tools']] == ['allowed']
    assert store.list_servers() == []
    await manager.test_server(cfg)
    assert external.discoveries == 2


@pytest.mark.parametrize('failure', [McpConnectionError(502, '连接失败'), RuntimeError('sensitive')])
@pytest.mark.asyncio
async def test_manager_execution_errors_never_crash_chat_and_disabled_tool_is_denied(store, failure):
    store.create(stdio_payload(id='bad'))
    class Failing(_FakeClient):
        async def call_tool(self, name, arguments):
            raise failure
    manager = McpToolManager(store, client_factory=lambda cfg: Failing([{'name': 'error'}]))
    specs, _ = await manager.list_available_tools()
    result = await manager.execute_tool(specs[0].qualified_name, {})
    assert not result.ok and result.is_error and 'sensitive' not in result.text
    store.update('bad', {'enabled': False})
    denied = await manager.execute_tool(specs[0].qualified_name, {})
    assert not denied.ok and denied.is_error
    unknown = await manager.execute_tool('unlisted', {})
    assert not unknown.ok and unknown.is_error




def _test_app(store, manager=None):
    app = FastAPI()
    app.state.mcp_store = store
    app.state.mcp_manager = manager or McpToolManager(store, cine_catalog=_Catalog(), client_factory=lambda cfg: _FakeClient([{'name': 'remote_tool'}]))
    app.include_router(router)
    return app


def test_rest_presets_create_list_update_delete_and_tools(store):
    app = _test_app(store)
    with TestClient(app) as client:
        presets = client.get('/api/v1/mcp/presets')
        assert presets.status_code == 200 and len(presets.json()['presets']) >= 1
        initial = client.get('/api/v1/mcp/servers')
        assert initial.status_code == 200 and initial.json()['servers'] == []
        created = client.post('/api/v1/mcp/servers', json=stdio_payload())
        assert created.status_code == 201 and created.json()['env_masked']['TOKEN'] == '****alue'
        assert 'secret-value' not in created.text
        listed = client.get('/api/v1/mcp/servers').json()
        assert listed['builtin_tools'][0]['qualified_name'] == 'builtin__search_media'
        assert listed['servers'][0]['id'] == 'catalog'
        updated = client.put('/api/v1/mcp/servers/catalog', json={'name': 'Updated'})
        assert updated.status_code == 200 and updated.json()['name'] == 'Updated'
        assert store.get('catalog').env == {'TOKEN': 'secret-value'}
        tools = client.get('/api/v1/mcp/tools')
        assert tools.status_code == 200 and tools.json()['errors'] == []
        assert [t['name'] for t in tools.json()['tools']] == ['search_media', 'remote_tool']
        assert client.get('/api/v1/mcp/tools?refresh=true').status_code == 200
        assert client.delete('/api/v1/mcp/servers/catalog').json() == {'deleted': True, 'id': 'catalog'}
        assert client.get('/api/v1/mcp/tools').json()['tools'][0]['is_builtin']
        assert client.put('/api/v1/mcp/servers/missing', json={'name': 'no'}).status_code == 404
        assert client.delete('/api/v1/mcp/servers/missing').status_code == 404


def test_rest_successful_draft_test_does_not_save_and_can_reuse_existing_secrets(store):
    seen = []
    def factory(cfg):
        seen.append(cfg)
        return _FakeClient([{'name': 'search'}])
    manager = McpToolManager(store, client_factory=factory)
    with TestClient(_test_app(store, manager)) as client:
        draft = client.post('/api/v1/mcp/servers/test', json=stdio_payload(id='draft'))
        assert draft.status_code == 200 and draft.json()['ok'] and draft.json()['latency_ms'] >= 0
        assert draft.json()['tools'][0]['name'] == 'search'
        assert store.list_servers() == []
        store.create(stdio_payload())
        reused = client.post('/api/v1/mcp/servers/test', json={'server_id': 'catalog', 'name': 'Test draft', 'env': {'NEW': 'testing'}})
        assert reused.status_code == 200 and reused.json()['server_name'] == 'Test draft'
        assert seen[-1].env == {'TOKEN': 'secret-value', 'NEW': 'testing'}
        assert store.get('catalog').name == '本地片库' and 'NEW' not in store.get('catalog').env
        assert client.post('/api/v1/mcp/servers/test', json={'server_id': 'unknown'}).status_code == 404


def test_rest_url_change_guard_applies_to_update_and_draft_test(store):
    store.create({'id': 'remote', 'name': 'Remote', 'transport': 'streamable_http', 'url': 'https://old.test/mcp',
                  'headers': {'Authorization': 'Bearer saved-value'}})
    seen = []
    def factory(cfg):
        seen.append(cfg)
        return _FakeClient([])
    app = _test_app(store, McpToolManager(store, client_factory=factory))
    with TestClient(app) as client:
        change = client.put('/api/v1/mcp/servers/remote', json={'url': 'https://new.test/mcp'})
        assert change.status_code == 422 and '请求头' in change.text
        assert 'saved-value' not in change.text
        tested = client.post('/api/v1/mcp/servers/test', json={'server_id': 'remote', 'url': 'https://new.test/mcp'})
        assert tested.status_code == 422 and 'saved-value' not in tested.text
        cleared = client.post('/api/v1/mcp/servers/test', json={'server_id': 'remote', 'url': 'https://new.test/mcp', 'clear_headers': True})
        assert cleared.status_code == 200 and seen[-1].headers == {}
    assert store.get('remote').url == 'https://old.test/mcp'


def test_rest_connection_failures_propagate_safe_status_and_detail(store):
    app = _test_app(store, McpToolManager(store, client_factory=lambda cfg: _FakeClient([], failure=True)))
    with TestClient(app) as client:
        response = client.post('/api/v1/mcp/servers/test', json=stdio_payload())
    assert response.status_code == 502 and '无法连接' in response.json()['detail']
    assert 'secret-value' not in response.text and store.list_servers() == []


@pytest.mark.parametrize('path', ['/api/v1/mcp/servers', '/api/v1/mcp/servers/test'])
@pytest.mark.parametrize('payload', [[], {'name': 'secret-value', 'extra': 'secret-value'}, {'id': 'secret-value'}])
def test_rest_invalid_payloads_do_not_echo_secrets(store, path, payload):
    with TestClient(_test_app(store)) as client:
        response = client.post(path, json=payload)
    assert response.status_code == 422
    assert 'secret-value' not in response.text


def test_rest_malformed_json_does_not_echo_secrets(store):
    with TestClient(_test_app(store)) as client:
        response = client.post('/api/v1/mcp/servers', content='secret-value', headers={'content-type': 'application/json'})
    assert response.status_code == 422
    assert 'secret-value' not in response.text


def test_rest_mutations_invalidate_tool_cache_and_refresh_query_forces_discovery(store):
    external = _FakeClient([{'name': 'tool'}])
    app = _test_app(store, McpToolManager(store, cine_catalog=_Catalog(), client_factory=lambda cfg: external))
    with TestClient(app) as client:
        client.post('/api/v1/mcp/servers', json=stdio_payload())
        client.get('/api/v1/mcp/tools')
        client.get('/api/v1/mcp/tools')
        assert external.discoveries == 1
        client.get('/api/v1/mcp/tools?refresh=true')
        assert external.discoveries == 2
        client.put('/api/v1/mcp/servers/catalog', json={'allowed_tools': ['other']})
        assert client.get('/api/v1/mcp/tools').json()['tools'][0]['is_builtin']
        assert external.discoveries == 3
        client.delete('/api/v1/mcp/servers/catalog')
        assert len(client.get('/api/v1/mcp/tools').json()['tools']) == 1


def test_store_empty_header_value_explicitly_overwrites_a_saved_secret(store):
    store.create(stdio_payload(headers={'Authorization': 'saved-header'}))
    changed = store.update('catalog', {'headers': {'Authorization': ''}})
    assert changed.headers == {'Authorization': ''}


@pytest.mark.asyncio
async def test_manager_delimited_names_stay_stable_when_another_server_is_removed(store):
    store.create(stdio_payload(id='a'))
    store.create(stdio_payload(id='a__b'))
    manager = McpToolManager(store, client_factory=lambda cfg: _FakeClient([{'name': 'b__search' if cfg.id == 'a' else 'search'}]))
    original, _ = await manager.list_available_tools()
    name_before = next(spec.qualified_name for spec in original if spec.server_id == 'a__b')
    store.delete('a')
    manager.invalidate_cache()
    updated, _ = await manager.list_available_tools()
    assert len(updated) == 1 and updated[0].qualified_name == name_before


@pytest.mark.asyncio
async def test_manager_truncates_external_results_after_secret_redaction(store):
    store.create(stdio_payload(id='long'))
    class Large(_FakeClient):
        async def call_tool(self, name, arguments):
            return McpToolResult(True, 'secret-value ' + '字' * 16000)
    manager = McpToolManager(store, client_factory=lambda cfg: Large([{'name': 'tool'}]))
    tools, _ = await manager.list_available_tools()
    result = await manager.execute_tool(tools[0].qualified_name, {})
    assert result.ok and 'secret-value' not in result.text and len(result.text) == 12000 and result.truncated


@pytest.mark.parametrize('url', ['ftp://localhost/mcp', 'https://', 'https://localhost:65536/mcp',
                                 'https://localhost/mcp#', 'https://localhost/\x7f', 'https://localhost/\t'])
def test_store_rejects_invalid_urls_without_mutating_existing_config(store, url):
    store.create({'id': 'remote', 'name': 'Remote', 'transport': 'streamable_http', 'url': 'https://localhost/mcp'})
    with pytest.raises(ValueError):
        store.update('remote', {'url': url, 'name': 'invalid draft'})
    assert store.get('remote').name == 'Remote' and store.get('remote').url == 'https://localhost/mcp'


@pytest.mark.parametrize('changes', [{'args': ['bad\x00value']}, {'args': [1]}, {'env': {'TOKEN': 9}},
                                      {'env': {'BAD=NAME': 'value'}}, {'headers': {'X-Key': 'line\nvalue'}},
                                      {'clear_env': 'true'}, {'remove_header_keys': 'Authorization'}, {'id': 'changed'}])
def test_store_invalid_updates_preserve_saved_config(store, changes):
    original = store.create(stdio_payload())
    with pytest.raises(ValueError):
        store.update('catalog', changes)
    assert store.get('catalog') == original


@pytest.mark.asyncio
async def test_builtin_search_uses_the_offline_cine_catalog_service(store):
    from app.cine.adapters import CineCatalogService
    from app.schemas.common import MediaRef
    catalog = CineCatalogService(store.db)
    media = MediaRef(media_key='tmdb:movie:438631', title='Dune', year=2021, media_type='movie')
    catalog.upsert_media_status(media, 'watchlist', external_ratings={'tmdb': 8.1})
    manager = McpToolManager(store, cine_catalog=catalog)
    result = await manager.execute_tool('builtin__search_media', {'query': 'Dune', 'media_type': 'movie'})
    assert result.ok and 'Dune' in result.text and '8.1' in result.text
    none = await manager.execute_tool('builtin__search_media', {'query': 'no-match'})
    assert none.ok and '没有找到' in none.text


@pytest.mark.asyncio
async def test_http_sse_returns_matching_frame_without_waiting_for_stream_end():
    streams = []
    class Stream(httpx.AsyncByteStream):
        def __init__(self, payload):
            self.payload, self.closed = payload, False
        async def __aiter__(self):
            yield ('data: ' + json.dumps(self.payload) + '\n\n').encode()
            raise AssertionError('client consumed past the matching response')
        async def aclose(self):
            self.closed = True
    def handler(request):
        body = json.loads(request.content)
        if body['method'] == 'notifications/initialized': return httpx.Response(202)
        result = _initialize_response() if body['method'] == 'initialize' else {'tools': [{'name': 'live'}]}
        stream = Stream({'jsonrpc': '2.0', 'id': body['id'], 'result': result})
        streams.append(stream)
        return httpx.Response(200, stream=stream, headers={'content-type': 'text/event-stream'})
    cfg = McpServerConfig('remote', 'Remote', 'streamable_http', url='https://example.test/mcp')
    client, injected = _http_client(cfg, handler)
    try:
        assert (await client.list_tools())[0]['name'] == 'live'
    finally:
        await injected.aclose()
    assert streams and all(stream.closed for stream in streams)


@pytest.mark.asyncio
async def test_http_enforces_total_timeout_even_when_injected_transport_ignores_it():
    async def handler(request):
        await asyncio.sleep(0.5)
        return httpx.Response(200, json={})
    cfg = McpServerConfig('remote', 'Remote', 'streamable_http', url='https://example.test/mcp', timeout_seconds=0.02)
    client, injected = _http_client(cfg, handler)
    try:
        with pytest.raises(McpConnectionError) as error:
            await client.list_tools()
    finally:
        await injected.aclose()
    assert error.value.status_code == 504


@pytest.mark.parametrize('mode', ['repeated-cursor', 'malformed-tools', 'bool-id'])
@pytest.mark.asyncio
async def test_http_rejects_invalid_json_rpc_results_and_pagination_cycles(mode):
    def handler(request):
        body = json.loads(request.content)
        if body['method'] == 'notifications/initialized': return httpx.Response(202)
        if body['method'] == 'initialize': result = _initialize_response()
        elif mode == 'malformed-tools': result = {'tools': 'not a list'}
        else: result = {'tools': [], 'nextCursor': 'same'} if mode == 'repeated-cursor' else {'tools': []}
        response_id = True if mode == 'bool-id' and body['method'] == 'initialize' else body['id']
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': response_id, 'result': result})
    cfg = McpServerConfig('remote', 'Remote', 'streamable_http', url='https://example.test/mcp')
    client, injected = _http_client(cfg, handler)
    try:
        with pytest.raises(McpConnectionError) as error:
            await client.list_tools()
    finally:
        await injected.aclose()
    assert error.value.status_code == 502


@pytest.mark.asyncio
async def test_stdio_cancellation_kills_when_terminate_does_not_stop_process(tmp_path, monkeypatch):
    script = _fake_stdio_script(tmp_path)
    script.write_text(script.read_text(encoding='utf-8').replace('time.sleep(2)', 'time.sleep(30)'), encoding='utf-8')
    processes, killed = [], []
    requested = asyncio.Event()
    real_spawn = asyncio.create_subprocess_exec
    async def spawn(*args, **kwargs):
        process = await real_spawn(*args, **kwargs)
        processes.append(process)
        original_kill, original_write = process.kill, process.stdin.write
        def write(data):
            original_write(data)
            if json.loads(data).get('method') == 'tools/call':
                requested.set()
        def kill():
            killed.append(True)
            original_kill()
        monkeypatch.setattr(process.stdin, 'write', write)
        monkeypatch.setattr(process, 'terminate', lambda: None)
        monkeypatch.setattr(process, 'kill', kill)
        return process
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', spawn)
    cfg = McpServerConfig('fake', 'Fake', 'stdio', command=sys.executable, args=('-u', str(script)), timeout_seconds=10)
    task = asyncio.create_task(StdioMcpClient(cfg).call_tool('first', {'mode': 'timeout'}))
    try:
        await asyncio.wait_for(requested.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert killed == [True] and processes[0].returncode is not None


@pytest.mark.asyncio
async def test_manager_concurrent_discovery_reuses_one_cache_refresh(store):
    store.create(stdio_payload(id='one'))
    started, finish = asyncio.Event(), asyncio.Event()
    class Slow(_FakeClient):
        async def list_tools(self):
            started.set()
            await finish.wait()
            return await super().list_tools()
    external = Slow([{'name': 'tool'}])
    manager = McpToolManager(store, client_factory=lambda cfg: external)
    first = asyncio.create_task(manager.list_available_tools())
    await asyncio.wait_for(started.wait(), 1)
    second = asyncio.create_task(manager.list_available_tools())
    finish.set()
    results = await asyncio.wait_for(asyncio.gather(first, second), 1)
    assert external.discoveries == 1 and results[0] == results[1]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows batch arguments")
def test_windows_batch_shell_metacharacters_are_rejected_without_execution(tmp_path):
    shim = tmp_path / 'local.cmd'
    shim.write_text('@echo off', encoding='utf-8')
    with pytest.raises(McpConnectionError) as error:
        _resolve_stdio_executable(str(shim), ['ok&echo hacked'])
    assert error.value.status_code == 422


def test_build_stdio_env_injects_writable_npm_cache_and_legacy_peer_deps(tmp_path, monkeypatch):
    from app.mcp.client import _build_stdio_env

    monkeypatch.setenv('CINE_DATA_DIR', str(tmp_path))
    env = _build_stdio_env('npx', {})
    assert env['npm_config_legacy_peer_deps'] == 'true'
    assert Path(env['npm_config_cache']) == tmp_path / 'mcp-cache' / 'npm'
    assert (tmp_path / 'mcp-cache' / 'npm').is_dir()
    assert Path(env['TEMP']) == tmp_path / 'mcp-cache' / 'tmp'
    custom = _build_stdio_env('npx', {'npm_config_cache': 'D:/my-cache', 'npm_config_legacy_peer_deps': 'false'})
    assert custom['npm_config_cache'] == 'D:/my-cache'
    assert custom['npm_config_legacy_peer_deps'] == 'false'
