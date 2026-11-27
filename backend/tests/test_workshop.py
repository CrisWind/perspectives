from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app


def test_custom_role_sources_are_stored_with_session(tmp_path, monkeypatch):
    from app import prompts
    captured = []
    original = prompts.persona_user
    def capture(*args, **kwargs):
        if kwargs.get('sage') and '以下资料仅供参考' in kwargs['sage']:
            captured.append(kwargs['sage'])
        return original(*args, **kwargs)
    monkeypatch.setattr(prompts, 'persona_user', capture)
    settings = Settings(db_path=str(tmp_path / 'test.sqlite'), force_mock=True, mock_delay=0)
    with TestClient(create_app(settings)) as client:
        catalog = client.get('/api/personas').json()
        sources = [s['id'] for s in catalog['sages'][:2]]
        framework = catalog['frameworks'][0]['id']
        response = client.post('/api/sessions', json={
            'dilemma': '我想改变工作环境但担心风险', 'reasons': ['担心收入不稳定'],
            'options': {'skip_questions': True, 'interactive': True},
            'custom_persona': {'name': '东坡猫', 'framework': framework, 'style': '温柔', 'corpus_ids': sources},
        })
        assert response.status_code == 200
        sid = response.json()['id']
        assert client.post(f'/api/sessions/{sid}/start').status_code == 200
        import time
        for _ in range(200):
            events = client.get(f'/api/sessions/{sid}/events?format=json').json()['events']
            team = next((e['data']['team'] for e in events if e['type'] == 'team.selected'), None)
            if team and captured:
                break
            time.sleep(.05)
        assert any(role['name'] == '东坡猫' and role['custom'] for role in team)
        assert captured
        assert all(source in captured[0] for source in [s['name'] for s in catalog['sages'][:2]])


def test_unknown_corpus_is_rejected(tmp_path):
    settings = Settings(db_path=str(tmp_path / 'test.sqlite'), force_mock=True)
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        framework = client.get('/api/personas').json()['frameworks'][0]['id']
        response = client.post('/api/sessions', json={'dilemma':'如何解决这个问题', 'custom_persona':{'name':'猫', 'framework':framework, 'corpus_ids':['missing']}})
        assert response.status_code == 400
