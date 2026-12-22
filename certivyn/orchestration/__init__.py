"""Run the loop: the agent works, the gate checks, a critic says what to fix, and a person decides when needed.

The critic needs nothing extra. The Supervisor needs LangGraph: pip install "certivyn[orchestration]".
"""

from certivyn.orchestration.critic import Critic, RuleCritic

__all__ = ["AgentRequest", "Attempt", "Critic", "OrchestrationError", "RuleCritic", "SupervisedRun", "Supervisor"]


def __getattr__(name: str):
    if name in __all__:
        try:
            from certivyn.orchestration import supervisor
        except ModuleNotFoundError as exc:
            if (exc.name or "").split(".")[0] not in {"langgraph", "langsmith", "langchain_core"}:
                raise
            raise ModuleNotFoundError('the Supervisor needs LangGraph: pip install "certivyn[orchestration]"',
                                      name=exc.name) from exc
        return getattr(supervisor, name)
    raise AttributeError(name)
