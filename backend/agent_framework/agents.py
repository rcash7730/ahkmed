"""Small, composable specialized agent implementations."""
from dataclasses import dataclass
from typing import Callable


@dataclass
class AgentContext:
    principal: str
    conversation_id: str | None = None
    metadata: dict | None = None


class BaseAgent:
    name = "base"

    def run(self, request: str, context: AgentContext) -> str:
        raise NotImplementedError


class GeneralAgent(BaseAgent):
    name = "general"

    def __init__(self, infer: Callable[[str], str]):
        self.infer = infer

    def run(self, request, context):
        return self.infer(request)


class KnowledgeAgent(BaseAgent):
    name = "knowledge"

    def __init__(self, search: Callable[[str], object]):
        self.search = search

    def run(self, request, context):
        return self.search(request)


class CodingAgent(GeneralAgent):
    name = "coding"


class ResearchAgent(GeneralAgent):
    name = "research"


class MemoryAgent(BaseAgent):
    name = "memory"

    def __init__(self, recall: Callable[[str], object]):
        self.recall = recall

    def run(self, request, context):
        return self.recall(request)
