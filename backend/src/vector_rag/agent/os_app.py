"""Standalone Agno AgentOS app factory for connecting official agno-agi/agent-ui."""

import os
import sys
from contextlib import asynccontextmanager

from agno.os import AgentOS

from ..core.config import get_settings
from ..platform import Platform
from .service import AGENT_ID
from .tools import VectorTurnLedger, build_vector_tools


def create_agent_os_app(default_user_id: str | None = None):
    """Create a Vector-branded Agno AgentOS FastAPI app for local UI integration."""
    settings = get_settings()
    platform = Platform(settings)
    owner = default_user_id or os.getenv("VRAG_AGENT_UI_USER_ID", "demo-user")
    ledger = VectorTurnLedger(max_items=50)
    tools = build_vector_tools(platform, owner, ledger)
    agent = platform.agent._build_agent(owner, "vector-ui-default", tools, enable_memory=True)

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            await platform.close()

    agent_os = AgentOS(
        id="vector-agent-os",
        name="Vector AgentOS",
        description="Vector enterprise knowledge, codebase, and database assistant.",
        agents=[agent],
        db=platform.agent.db,
        lifespan=lifespan,
        telemetry=False,
    )
    app = agent_os.get_app()
    app.state.platform = platform
    app.state.vector_agent_id = AGENT_ID
    return app


def main() -> None:
    """Run Vector AgentOS on port 7777 for agno-agi/agent-ui."""
    import uvicorn

    port = int(os.getenv("VRAG_AGENT_OS_PORT", "7777"))
    loop = "vector_rag.main:selector_loop" if sys.platform == "win32" else "auto"
    uvicorn.run(
        "vector_rag.agent.os_app:create_agent_os_app",
        factory=True,
        host="127.0.0.1",
        port=port,
        loop=loop,
        access_log=False,
    )
