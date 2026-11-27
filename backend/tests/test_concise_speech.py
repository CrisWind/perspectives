from app.config import Settings
from app.content import Content
from app.prompts import persona_system, persona_user
from app.quality import normalize


def test_speech_prompt_asks_for_one_reasoned_point():
    content = Content()
    persona = next(iter(content.personas.values()))
    prompt = persona_system(persona, content.framework_of(persona), Settings().speech_limit, None, False)
    assert Settings().speech_limit == 100
    assert '每次只表达一个具体观点' in prompt
    assert '避免评价用户的人格' in prompt


def test_quality_rejects_significantly_overlong_speech():
    output = {'speech': '观点' * 70, 'claims': [{'text': '这是一条具体的观点'}]}
    _, issues = normalize(output, [], set(), Settings().speech_limit)
    assert any(issue['code'] == 'too_long' for issue in issues)
