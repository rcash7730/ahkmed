# -*- coding: utf- -*-

import logging
import os
import json
from typing import Dict, List

from stable_diffusion import StableDiffusion
from comfyui import ComfyUI
from automatic import Automatic

class ImageGenerator:
    def __init__(self, config: Dict):
        self.config = config
        self.backends = {
            'stable_diffusion': StableDiffusion,
            'comfyui': ComfyUI,
            'automatic': Automatic
        }
        self.selected_backend = None

    def select_backend(self, backend_name: str):
        if backend_name not in self.backends:
            raise ValueError(f"Unsupported backend: {backend_name}")
        self.selected_backend = self.backends[backend_name](self.config)

    def generate_image(self, prompt: str):
        if not self.selected_backend:
            raise ValueError("No backend selected")
        return self.selected_backend.generate_image(prompt)
