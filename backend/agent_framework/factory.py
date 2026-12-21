"""Adapters that connect Phase C agents to Ahkmed's existing backend."""
from .agents import CodingAgent, GeneralAgent, KnowledgeAgent, MemoryAgent, ResearchAgent
from .orchestrator import AgentOrchestrator
from .permissions import PermissionManager
from .registry import ToolRegistry, ToolSpec
from .sandbox import PythonSandbox


def build_default_framework(*, library_root=None, enable_python=False):
    """Build agents over the existing inference, FTS5, and memory functions."""
    from backend.agent1_cloud_inference import call_llm
    from backend.agent2_ltm import recall_memories
    from document_processor import DocumentProcessor

    documents = DocumentProcessor({"library_root": library_root} if library_root else {})
    def infer_as(system_prompt):
        def invoke(text):
            _, answer = call_llm([
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": text},
            ], stream=False)
            return answer
        return invoke

    agents = {
        "general": GeneralAgent(infer_as("You are Ahkmed, a helpful general assistant.")),
        "coding": CodingAgent(infer_as("You are Ahkmed's software engineering specialist. Explain assumptions and produce maintainable code.")),
        "research": ResearchAgent(infer_as("You are Ahkmed's research specialist. Separate verified facts from uncertainty.")),
        "knowledge": KnowledgeAgent(lambda query: documents.search_document(query)),
        "memory": MemoryAgent(lambda query: recall_memories(query)),
    }
    orchestrator = AgentOrchestrator(agents)
    permissions = PermissionManager()
    permissions.grant("user", "knowledge.search", "memory.read")
    registry = ToolRegistry(permissions)
    if enable_python:
        sandbox = PythonSandbox()
        permissions.grant("user", "python.execute")
        registry.register(ToolSpec(
            name="python.execute",
            handler=lambda code: sandbox.run(code).__dict__,
            capability="python.execute",
            description="Run restricted Python in a resource-limited subprocess",
            approval_required=True,
            timeout_seconds=5,
        ))
    return orchestrator, registry, permissions
