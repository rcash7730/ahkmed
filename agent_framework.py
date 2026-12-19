# -*- coding: utf- -*-

import logging
import os
import json
from typing import Dict, List

class AgentFramework:
    def __init__(self, config: Dict):
        self.config = config
        self.agents = {
            'research_agent': ResearchAgent,
            'file_search_agent': FileSearchAgent,
            'document_analysis_agent': DocumentAnalysisAgent,
            'coding_agent': CodingAgent,
            'writing_agent': WritingAgent,
            'knowledge_base_agent': KnowledgeBaseAgent,
            'project_assistant': ProjectAssistant,
            'general_task_agent': GeneralTaskAgent
        }
        self.selected_agent = None

    def select_agent(self, agent_name: str):
        if agent_name not in self.agents:
            raise ValueError(f"Unsupported agent: {agent_name}")
        self.selected_agent = self.agents[agent_name](self.config)

    def execute_task(self, task: Dict):
        if not self.selected_agent:
            raise ValueError("No agent selected")
        self.selected_agent.execute