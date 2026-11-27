from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class RoleAgentState:
    """Session-scoped state owned by one participant in a roundtable."""
    role_id: str
    stance: dict[str, Any] = field(default_factory=dict)
    observations: list[dict[str, Any]] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)

    def observe(self, message: dict[str, Any]) -> None:
        self.observations.append(dict(message))

    def record_action(self, action: dict[str, Any]) -> None:
        if action.get('type') not in {'speak', 'ask', 'pass'}:
            raise ValueError('unsupported role action')
        self.actions.append(dict(action))

    def snapshot(self) -> dict[str, Any]:
        return {'role_id': self.role_id, 'stance': dict(self.stance),
                'observations': list(self.observations), 'actions': list(self.actions)}
