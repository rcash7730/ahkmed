# -*- coding: utf- -*-

import logging
import os
import json
from typing import Dict, List

from ollama import Ollama
from openrouter import OpenRouter
from openai import OpenAI

class InferenceEngine:
    def __init__(self, config: Dict):
        self.config = config
        self.providers = {
            'openrouter': OpenRouter,
            'ollama': Ollama,
            'openai': OpenAI
        }
        self.provider = None
        self.model = None
        self.api_config = None
        self.temperature = None
        self.top_p = None
        self.max_tokens = None
        self.context_window = None
        self.conversation_history = None
        self.system_prompt = None
        self.provider_specific_settings = None

    def select_provider(self):
        provider = self.config['provider']
        if provider not in self.providers:
            raise ValueError(f"Unsupported provider: {provider}")
        self.provider = self.providers[provider](self.config)

    def select_model(self):
        model = self.config['model']
        if self.provider ==