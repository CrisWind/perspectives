import pytest
from app.user_models import UserModel, SessionModelVault


def test_model_endpoint_uses_only_known_https_service():
    model = UserModel(provider='deepseek', model='example', api_key='test-secret')
    assert model.endpoint() == 'https://api.deepseek.com/chat/completions'
    assert 'test-secret' not in repr(model)


@pytest.mark.parametrize('provider', ['http://127.0.0.1', 'http://169.254.169.254', 'unknown'])
def test_untrusted_addresses_are_rejected(provider):
    with pytest.raises(ValueError):
        UserModel(provider=provider, model='example', api_key='test').endpoint()


def test_secret_with_newline_is_rejected():
    with pytest.raises(ValueError):
        UserModel(provider='deepseek', model='example', api_key='x\ny').endpoint()


def test_session_model_vault_isolates_credentials_and_revokes():
    vault = SessionModelVault()
    a = UserModel('deepseek', 'model-a', 'secret-a')
    b = UserModel('deepseek', 'model-b', 'secret-b')
    token_a = vault.put('a', a)
    token_b = vault.put('b', b)
    assert vault.get('a', token_a) is a
    assert vault.get('a', token_b) is None
    assert vault.get('b', token_a) is None
    vault.discard('a')
    assert vault.get('a', token_a) is None
    assert vault.get('b', token_b) is b


def test_session_model_vault_expires():
    vault = SessionModelVault(ttl_seconds=0)
    token = vault.put('a', UserModel('deepseek', 'example', 'secret'))
    assert vault.get('a', token) is None


def test_connection_test_does_not_echo_secret(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.config import Settings
    import httpx

    async def fake_post(self, url, **kwargs):
        assert url == 'https://api.deepseek.com/chat/completions'
        assert kwargs['headers']['Authorization'] == 'Bearer secret-example'
        return httpx.Response(401, text='secret-example')
    monkeypatch.setattr(httpx.AsyncClient, 'post', fake_post)
    with TestClient(create_app(Settings(db_path=str(tmp_path / 'db.sqlite'), force_mock=True)), base_url='https://testserver') as client:
        response = client.post('/api/model-connections/test', json={
            'provider': 'deepseek', 'model': 'example', 'api_key': 'secret-example',
        })
        assert response.status_code == 200
        assert response.json() == {'ok': False, 'status_code': 401}
        assert 'secret-example' not in response.text


def test_saved_model_runs_discussion_and_isolated_from_other_browsers(tmp_path, monkeypatch):
    import json
    import time
    import httpx
    from fastapi.testclient import TestClient
    from app.config import Settings
    from app.main import create_app

    calls = []
    async def provider(self, url, **kwargs):
        payload = kwargs['json']
        authorization = kwargs['headers']['Authorization']
        calls.append((url, payload['model'], authorization, payload['messages']))
        if len(payload['messages']) == 1:
            content = {'ok': True}
        else:
            content = {
                'crisis': False, 'reasons': ['交通时间'], 'questions': [],
                'speech': '可以比较两处的交通时间。', 'claims': [{'text': '比较通勤时间', 'type': 'new'}],
                'stance': {'position': 'conditional'},
                'recommendations': [
                    {'condition': '通勤更短', 'suggestion': '考虑搬家'},
                    {'condition': '通勤更长', 'suggestion': '先试乘公共交通'},
                ],
            }
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(content)}}]})

    monkeypatch.setattr(httpx.AsyncClient, 'post', provider)
    app = create_app(Settings(db_path=str(tmp_path / 'db.sqlite'), force_mock=True, mock_delay=0))
    with TestClient(app, base_url='https://testserver') as client:
        for name, provider_id in [('alice', 'deepseek'), ('bob', 'moonshot')]:
            client.cookies.clear()
            result = client.put('/api/model-connections', json={
                'provider': provider_id, 'model': name, 'api_key': 'key-' + name,
            })
            assert result.status_code == 200 and 'key-' not in result.text
            if name == 'alice':
                alice = dict(client.cookies)
        bob = dict(client.cookies)
        client.cookies.clear()
        client.cookies.update(alice)
        start = client.post('/api/sessions', json={
            'dilemma': '我要不要搬到新城区', 'use_personal_model': True,
            'options': {'skip_questions': True, 'rounds': 1, 'quality_engine': False},
        })
        assert start.status_code == 200
        sid = start.json()['id']
        path = '/api/sessions/' + sid
        assert client.post(path + '/start').status_code == 200
        for _ in range(100):
            snapshot = client.get(path).json()
            if snapshot['status'] in ('completed', 'failed'):
                break
            time.sleep(.03)
        assert snapshot['status'] == 'completed'
        assert snapshot['utterances']
        generation = [call for call in calls if len(call[3]) > 1]
        assert len(generation) > 2
        assert all(call[:3] == ('https://api.deepseek.com/chat/completions', 'alice', 'Bearer key-alice')
                   for call in generation)
        assert 'key-alice' not in json.dumps(app.state.svc.store.get_session(sid))
        client.cookies.clear()
        client.cookies.update(bob)
        assert client.get(path).status_code == 404
        assert client.get(path + '/events?format=json').status_code == 404
        assert client.post(path + '/card').status_code == 404
        client.cookies.clear()
        client.cookies.update(alice)
        assert client.delete('/api/model-connections').status_code == 200
        assert client.get(path).status_code == 200
        assert client.post(path + '/card').status_code == 409


def test_personal_upstream_failure_does_not_fall_back(tmp_path, monkeypatch):
    import httpx
    from fastapi.testclient import TestClient
    from app.config import Settings
    from app.main import create_app

    calls = []
    async def provider(self, url, **kwargs):
        calls.append(url)
        if len(kwargs['json']['messages']) == 1:
            return httpx.Response(200, json={'choices': [{'message': {'content': '{"ok":true}'}}]})
        return httpx.Response(401, text='private-upstream-content')

    monkeypatch.setattr(httpx.AsyncClient, 'post', provider)
    app = create_app(Settings(db_path=str(tmp_path / 'db.sqlite'), force_mock=True))
    with TestClient(app, base_url='https://testserver') as client:
        assert client.put('/api/model-connections', json={
            'provider': 'deepseek', 'model': 'example', 'api_key': 'test-secret',
        }).status_code == 200
        result = client.post('/api/sessions', json={
            'dilemma': '我要不要搬到新城区', 'use_personal_model': True,
        })
        assert result.status_code == 502
        assert 'private-upstream-content' not in result.text
        assert len(calls) == 3 and set(calls) == {'https://api.deepseek.com/chat/completions'}


def test_credentials_require_secure_same_origin_and_validation_redacts(tmp_path):
    from fastapi.testclient import TestClient
    from app.config import Settings
    from app.main import create_app

    app = create_app(Settings(db_path=str(tmp_path / 'db.sqlite'), force_mock=True))
    config = {'provider': 'deepseek', 'model': 'example', 'api_key': 'secret-example'}
    with TestClient(app, base_url='http://preview.example') as client:
        assert client.put('/api/model-connections', json=config).status_code == 403
    with TestClient(app, base_url='https://preview.example') as client:
        denied = client.put('/api/model-connections', json=config, headers={'Origin': 'https://other.example'})
        assert denied.status_code == 403
        invalid = client.post('/api/model-connections/test', json={**config, 'api_key': 'a-secret' * 100})
        assert invalid.status_code == 422 and 'a-secret' not in invalid.text


def test_roundtable_with_two_personal_models_and_one_platform_model(tmp_path, monkeypatch):
    import json
    import time
    import httpx
    from fastapi.testclient import TestClient
    from app.config import Settings
    from app.llm import Provider
    from app.main import create_app

    monkeypatch.setattr('app.llm.load_providers', lambda: [
        Provider('team-a', 'https://platform.example/v1', 'platform-a', 'platform-a'),
        Provider('team-b', 'https://platform.example/v1', 'platform-b', 'platform-b'),
    ])
    speeches = []

    async def upstream(self, url, **kwargs):
        payload = kwargs['json']
        model = payload['model']
        key = kwargs['headers']['Authorization']
        content = {'ok': True, 'crisis': False, 'reasons': ['通勤时间'], 'questions': [],
                   'speech': '先考虑实际的通勤时间。', 'claims': [{'text': '实际通勤时间很重要'}],
                   'stance': {'position': 'conditional'},
                   'recommendations': [{'condition': '更近', 'suggestion': '搬家'},
                                       {'condition': '更远', 'suggestion': '继续住这里'}]}
        if payload.get('temperature') in (0.8, 0.9):
            speeches.append((model, key))
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(content)}}]})

    monkeypatch.setattr(httpx.AsyncClient, 'post', upstream)
    app = create_app(Settings(db_path=str(tmp_path / 'db.sqlite'), min_challenges=0))
    with TestClient(app, base_url='https://testserver') as client:
        ids = []
        for model in ('first', 'second'):
            result = client.put('/api/model-connections?add=true', json={
                'provider': 'deepseek', 'model': model, 'api_key': 'key-' + model,
            })
            assert result.status_code == 200
            ids.append(result.json()['id'])
        assert len(client.get('/api/model-connections').json()['connections']) == 2
        catalog = client.get('/api/personas').json()
        roles = [item['id'] for item in catalog['personas'][:2]]
        sage = next(item['id'] for item in catalog['sages'] if item['id'] == 'sushi')
        result = client.post('/api/sessions', json={
            'dilemma': '我要不要搬到新的城区',
            'options': {'team': roles, 'sage': sage, 'rounds': 1, 'quality_engine': False, 'skip_questions': True},
            'role_models': dict(zip([*roles, sage], ['personal:' + ids[0], 'platform:team-b', 'personal:' + ids[1]])),
        })
        assert result.status_code == 200, result.text
        path = '/api/sessions/' + result.json()['id']
        assert client.post(path + '/start').status_code == 200
        for _ in range(100):
            state = client.get(path).json()
            if state['status'] in ('completed', 'failed'):
                break
            time.sleep(.03)
        assert state['status'] == 'completed'
        assert sorted(speeches) == [('first', 'Bearer key-first'), ('platform-b', 'Bearer platform-b'),
                                    ('second', 'Bearer key-second')]
        assert client.delete('/api/model-connections', params={'connection_id': ids[0]}).status_code == 200
        assert client.post(path + '/card').status_code == 409
        assert [row['id'] for row in client.get('/api/model-connections').json()['connections']] == ids[1:]
