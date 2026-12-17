"""侧栏标题及会话状态回归。"""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from vector_rag.agent.contracts import VectorSessionPatch
from vector_rag.agent.service import VectorAgentService


@pytest.mark.parametrize(
    "payload", [{}, {"title": " "}, {"title": "a" * 101}, {"user_id": "other"}]
)
def test_invalid_session_patch(payload):
    with pytest.raises(ValidationError):
        VectorSessionPatch(**payload)


def test_sidebar_summary_uses_first_run_and_respects_manual_title():
    item = SimpleNamespace(
        session_id="demo",
        runs=[SimpleNamespace(run_id="first"), SimpleNamespace(run_id="second")],
        session_data={
            "run_display": {
                "second": {"user_message": "后续追问"},
                "first": {"user_message": "你好，请帮我查一下订单状态？"},
            }
        },
    )
    service = object.__new__(VectorAgentService)
    assert service._session_to_summary(item).title == "订单状态"
    item.session_data.update(session_name="自定义标题", pinned=True, archived=True)
    row = service._session_to_summary(item)
    assert row.title == "自定义标题" and row.pinned and row.archived
