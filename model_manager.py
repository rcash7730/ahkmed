# -*- coding: utf- -*-

import logging
import os
import json
from typing import Dict, List

from ollama_model import OllamaModel
from gguf_model import GGUFModel
from open_router_model import OpenRouterModel

class ModelManager:
    def __init__(self, config: Dict):
        self.config = config
        self.models = {
            'ollama': OllamaModel,
            'gguf': GGUFModel,
            'openrouter': OpenRouterModel
        }
        self.selected_model = None

    def select_model(self, model_name: str):
        if model_name not in self.models:
            raise ValueError(f"Unsupported model: {model_name}")
        self.selected_model = self.models[model_name](self.config)

    def get_model_metadata(self, model_name: str):
        if model_name not in self.models:
            raise ValueError(f"Unsupported model: {model_name}")
        return self.models[model_name].get_metadata()

    def set_context_settings(self, context_settings: Dict):
        if