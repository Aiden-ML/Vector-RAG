"""Standalone Agno AgentOS app factory exposing Vector Assistant + Multi-Agent Team for agent-ui."""

import os
import sys
from contextlib import asynccontextmanager

from agno.agent import Agent
from agno.os import AgentOS
from agno.team import Team, TeamMode

from ..core.config import get_settings
from ..platform import Platform
from .service import AGENT_ID
from .tools import VectorTurnLedger, build_vector_tools

TEAM_ID = "vector-team"


def create_agent_os_app(default_user_id: str | None = None):
    """Create a Vector-branded Agno AgentOS FastAPI app with Agent + Specialist Team."""
    settings = get_settings()
    platform = Platform(settings)
    owner = default_user_id or os.getenv("VRAG_AGENT_UI_USER_ID", "demo-user")
    ledger = VectorTurnLedger(max_items=50)
    tools = build_vector_tools(platform, owner, ledger, enable_subagents=True)
    agent = platform.agent._build_agent(
        owner, "vector-ui-default", tools, enable_memory=True, async_memory=False
    )

    researcher = Agent(
        id="vector-knowledge-researcher",
        name="Vector Knowledge Researcher",
        role="Search internal Vector documents, codebases, and external documentation links.",
        model=platform.agent._build_model(),
        tools=build_vector_tools(
            platform, owner, ledger, read_only=True, include_groups={"rag", "web", "workspace"}
        ),
        telemetry=False,
    )
    analyst = Agent(
        id="vector-data-analyst",
        name="Vector Data Analyst",
        role="Inspect allowlisted external databases and run safe read-only SQL analytics.",
        model=platform.agent._build_model(),
        tools=build_vector_tools(platform, owner, ledger, read_only=True, include_groups={"sql"}),
        telemetry=False,
    )
    writer = Agent(
        id="vector-report-writer",
        name="Vector Report Writer",
        role="Draft and save Markdown reports and scripts into the user's isolated artifacts workspace.",
        model=platform.agent._build_model(),
        tools=build_vector_tools(
            platform, owner, ledger, read_only=False, include_groups={"workspace"}
        ),
        telemetry=False,
    )
    team = Team(
        id=TEAM_ID,
        name="Vector Specialist Team",
        mode=TeamMode.coordinate,
        model=platform.agent._build_model(),
        members=[researcher, analyst, writer],
        db=platform.agent.db,
        user_id=owner,
        add_history_to_context=True,
        telemetry=False,
    )

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            await platform.close()

    agent_os = AgentOS(
        id="vector-agent-os",
        name="Vector AgentOS",
        description="Vector enterprise knowledge, codebase, workspace, and database assistant.",
        agents=[agent],
        teams=[team],
        db=platform.agent.db,
        cors_allowed_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
        lifespan=lifespan,
        telemetry=False,
    )
    app = agent_os.get_app()
    app.state.platform = platform
    app.state.vector_agent_id = AGENT_ID
    app.state.vector_team_id = TEAM_ID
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
