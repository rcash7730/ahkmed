# -*- coding: utf- -*-

import logging
import os
import json
from typing import Dict, List

class RoleplaySystem:
    def __init__(self, config: Dict):
        self.config = config
        self.characters =        self.scenarios =        self.world_descriptions =        self.story_context =        self.persistent_story_memory =        self.character_relationships =        self.dialogue_history =        self.lorebooks =        self.context_injection =        self.custom_roleplay_instructions =    def add_character(self, character: Dict):
        self.characters.append(character)

    def add_scenario(self, scenario: Dict):
        self.scenarios.append(scenario)

    def add_world_description(self, description: Dict):
        self.world_descriptions.append(description)

    def add_story_context(self, context: Dict):
        self.story_context.append(context)

    def add_persistent_story_memory(self, memory: Dict):
        self.persistent_story_memory.append(memory)

    def add_character_relationship(self, relationship: Dict