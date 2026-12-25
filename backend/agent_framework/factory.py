"""Adapters connecting Phase C agents to Ahkmed's inference, FTS5, and memory."""
from .agents import CodingAgent, GeneralAgent, KnowledgeAgent, MemoryAgent, ResearchAgent
from .orchestrator import AgentOrchestrator
from .permissions import SQLitePermissionManager
from .registry import ToolRegistry, ToolSpec
from .sandbox import PythonSandbox


def build_default_framework(*, library_root=None, enable_python=False, python_rootfs=None, nsjail_path=None):
    """Build agents using persistent grants; Python remains fail-closed."""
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
    permissions = SQLitePermissionManager()
    orchestrator = AgentOrchestrator(
        agents,
        permissions=permissions,
        agent_capabilities={"knowledge": "knowledge.search", "memory": "memory.read"},
    )
    registry = ToolRegistry(permissions)
    # Register only read-only, bounded built-in tools by default. Each call
    # passes through persistent capability checks and the SQLite audit log.
    query_schema = {
        "properties": {"query": {"type": "string", "maxLength": 4000}},
        "required": ["query"],
        "additionalProperties": False,
    }
    registry.register(ToolSpec(
        name="knowledge.search",
        handler=lambda query: documents.search_document(query),
        capability="knowledge.search",
        description="Search Ahkmed's indexed document library.",
        timeout_seconds=15,
        argument_schema=query_schema,
    ))
    registry.register(ToolSpec(
        name="memory.recall",
        handler=lambda query: recall_memories(query),
        capability="memory.read",
        description="Recall relevant persistent Ahkmed memories.",
        timeout_seconds=10,
        argument_schema=query_schema,
    ))
    if enable_python:
        import os
        # Missing configuration intentionally leaves execution fail-closed.
        sandbox = PythonSandbox(
            rootfs=python_rootfs or os.environ.get("AHKMED_PYTHON_ROOTFS"),
            nsjail_path=nsjail_path or os.environ.get("AHKMED_NSJAIL_PATH"),
        )
        registry.register(ToolSpec(
            name="python.execute",
            handler=lambda code: sandbox.run(code).__dict__,
            capability="python.execute",
            description="Python execution requires a verified read-only rootfs and nsjail isolation",
            approval_required=True,
            timeout_seconds=5,
            argument_schema={"properties": {"code": {"type": "string", "maxLength": 20000}},
                             "required": ["code"], "additionalProperties": False},
        ))
    return orchestrator, registry, permissions
