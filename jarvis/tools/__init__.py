from __future__ import annotations

from jarvis.tools.context import ToolBuilder, ToolContext, ToolFunction
from jarvis.tools.expenses import build_expense_tools
from jarvis.tools.memory import build_memory_tools
from jarvis.tools.notes import build_notes_tools
from jarvis.tools.proactive import build_proactive_tools
from jarvis.tools.reminders import build_reminder_tools
from jarvis.tools.study import build_study_tools
from jarvis.tools.weather import build_weather_tools
from jarvis.tools.web_search import build_web_search_tools

# =====================================================================
# REGISTRY DEI PLUGIN DI JARVIS 3.0 ("le N cose")
# Ogni plugin aggiunge nuove abilità che Gemini impara a combinare!
# =====================================================================
REGISTERED_PLUGINS: list[ToolBuilder] = [
    build_reminder_tools,
    build_memory_tools,
    build_weather_tools,
    build_notes_tools,
    build_expense_tools,
    build_web_search_tools,
    build_proactive_tools,
    build_study_tools,
]


def build_tools_for_context(ctx: ToolContext) -> list[ToolFunction]:
    tools: list[ToolFunction] = []
    for builder in REGISTERED_PLUGINS:
        tools.extend(builder(ctx))
    return tools


__all__ = ["ToolContext", "ToolFunction", "REGISTERED_PLUGINS", "build_tools_for_context"]
