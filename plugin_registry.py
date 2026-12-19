# -*- coding: utf- -*-

import logging
import os
import json
from typing import Dict, List

class PluginRegistry:
    def __init__(self, config: Dict):
        self.config = config
        self.plugins = {
            'plugin': Plugin,
            'plugin': Plugin,
            'plugin': Plugin
        }
        self.enabled_plugins =  # Initialize enabled_plugins as an empty list

    def register_plugin(self, plugin_name: str):
        if plugin_name not in self.plugins:
            raise ValueError(f"Unsupported plugin: {plugin_name}")
        self.plugins[plugin_name](self.config)

    def enable_plugin(self, plugin_name: str):
        if plugin_name not in self.enabled_plugins:
            self.enabled_plugins.append(plugin_name)

    def disable_plugin(self, plugin_name: str):
        if plugin_name in self.enabled_plugins:
            self.enabled_plugins.remove(plugin_name)
