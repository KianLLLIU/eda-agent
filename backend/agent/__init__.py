# -*- coding: utf-8 -*-
"""Agent 编排层：NLU 理解 → 设计生成 → 工程文件 / 对话助手"""
from .pipeline import (
    generate_design_json,
    generate_design_selfhealed,
    electrical_selfheal,
    apply_revision,
    extract_keywords,
    build_project_files,
    package_project,
    list_templates,
    list_template_categories,
    load_template_by_name,
)
from .validator import validate_design, DesignError
from .llm import LLMClient, LLMError
from . import nlu
from . import assistant
from . import dialogue

__all__ = [
    "generate_design_json",
    "generate_design_selfhealed",
    "electrical_selfheal",
    "apply_revision",
    "extract_keywords",
    "build_project_files",
    "package_project",
    "list_templates",
    "list_template_categories",
    "load_template_by_name",
    "validate_design",
    "DesignError",
    "LLMClient",
    "LLMError",
    "nlu",
    "assistant",
    "dialogue",
]
