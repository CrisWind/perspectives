import pytest
from app.role_agent import RoleAgentState


def test_role_agents_own_separate_observations_and_actions():
    cat = RoleAgentState('cat')
    thinker = RoleAgentState('thinker')
    cat.observe({'text': '用户有一只猫'})
    cat.record_action({'type': 'ask', 'text': '你更在意什么？'})
    assert thinker.observations == []
    assert thinker.actions == []
    assert cat.snapshot()['actions'][0]['type'] == 'ask'


def test_role_actions_reject_unknown_types():
    with pytest.raises(ValueError):
        RoleAgentState('cat').record_action({'type': 'delete'})
