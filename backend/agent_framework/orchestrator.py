"""Intent routing and permission-aware execution coordinator."""
from dataclasses import dataclass, field
from .agents import AgentContext
from .permissions import PermissionDenied


@dataclass
class AgentRequest:
    text: str
    principal: str = "user"
    conversation_id: str | None = None
    preferred_agent: str | None = None
    metadata: dict = field(default_factory=dict)


@dataclass
class AgentResult:
    agent: str
    output: object
    route_reason: str


class AgentOrchestrator:
    def __init__(self, agents: dict, *, default_agent: str = "general",
                 permissions=None, agent_capabilities=None):
        if default_agent not in agents:
            raise ValueError("Default agent must be registered")
        self.agents = dict(agents)
        self.default_agent = default_agent
        self.permissions = permissions
        self.agent_capabilities = dict(agent_capabilities or {})

    @staticmethod
    def route(text: str) -> tuple[str, str]:
        value = (text or "").strip().lower()
        if not value:
            raise ValueError("Request text cannot be empty")
        if any(k in value for k in ("search my documents", "in my documents", "knowledge base", "find in my books")):
            return "knowledge", "document/knowledge retrieval intent"
        if any(k in value for k in ("remember", "what do you know about me", "recall")):
            return "memory", "memory recall intent"
        if any(k in value for k in ("write code", "debug", "python", "program", "script", "function")):
            return "coding", "software development intent"
        if any(k in value for k in ("research", "sources", "investigate", "look up")):
            return "research", "research intent"
        return "general", "default conversational intent"

    def handle(self, request: AgentRequest) -> AgentResult:
        if not isinstance(request, AgentRequest):
            raise TypeError("request must be an AgentRequest")
        if not isinstance(request.text, str) or not request.text.strip():
            raise ValueError("Request text cannot be empty")
        if request.preferred_agent:
            selected, reason = request.preferred_agent, "explicit agent selection"
        else:
            selected, reason = self.route(request.text)
        if selected not in self.agents:
            selected, reason = self.default_agent, "requested route unavailable; used default agent"
        capability = self.agent_capabilities.get(selected)
        if capability and self.permissions is not None:
            self.permissions.require(request.principal, capability)
        context = AgentContext(request.principal, request.conversation_id, request.metadata)
        output = self.agents[selected].run(request.text, context)
        return AgentResult(selected, output, reason)
