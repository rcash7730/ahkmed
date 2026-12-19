# -*- coding: utf- -*-

import logging
import os
import json
from typing import Dict, List

from research_agent import ResearchAgent
from file_search_agent import FileSearchAgent
from document_analysis_agent import DocumentAnalysisAgent
from coding_agent import CodingAgent
from writing_agent import WritingAgent
from knowledge_base_agent import KnowledgeBaseAgent
from project_assistant import ProjectAssistant
from general_task_agent import GeneralTaskAgent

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
        if agent_name not in self.agents