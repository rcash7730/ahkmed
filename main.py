# -*- coding: utf- -*-

import logging
import os
import json
from typing import Dict, List

from script_manager import ScriptManager

class Main:
    def __init__(self, config: Dict):
        self.config = config
        self.script_manager = ScriptManager()

    def create_script(self):
        script_name = input("Enter script name: ")
        script_content = ""
        while True:
            line = input("Enter script line (or 'done' to finish): ")
            if line.lower() == "done":
                break
            script_content += line + "\n"
        self.script_manager.create_script(script_name, script_content)

    def edit_script(self):
        script_name = input("Enter script name: ")
        script_content = self.script_manager.get_script(script_name)
        print("Current script content:")
        print(script_content)
        while True:
            line = input("Enter new script line (or 'done' to finish): ")
            if line.lower() == "done":
                break
            script_content += line + "\n"
        self