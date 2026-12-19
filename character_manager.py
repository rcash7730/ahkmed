# -*- coding: utf- -*-

import json
from typing import Dict, List

class CharacterManager:
    def __init__(self, config: Dict):
        self.config = config
        self.characters =    def create_character(self, name: str, description: str):
        character = {
            'name': name,
            'description': description,
            'personality': 'General Assistant',
            'system_prompt': 'Hello, I am here to assist you.',
            'speaking_style': 'Formal',
            'inference_provider': 'openrouter',
            'model': 'default',
            'memory_settings': {
                'max_tokens': ,
                'context_window': 
            },
            'voice': 'default'
        }
        self.characters[name] = character
        return character

    def edit_character(self, name: str, **kwargs):
        if name not in self.characters:
            raise ValueError(f"Character '{name}' does not exist.")
        for key, value in kwargs.items():
            self.characters[name][