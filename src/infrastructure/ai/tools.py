from typing import Callable, Dict, Any, List
from src.infrastructure.desktop.controller import DesktopController

class JarvisToolSystem:
    """
    Bridges the gap between AI reasoning and Desktop actions.
    Translates AI 'intent' into actual DesktopController calls.
    """
    def __init__(self):
        self.controller = DesktopController()
        # Map of tool names to their actual functions
        self._tools: Dict[str, Callable] = {
            "click_at": self._tool_click_at,
            "type_text": self._tool_type_text,
            "press_key": self._tool_press_key,
            "take_screenshot": self._tool_take_screenshot,
            "hotkey": self._tool_hotkey,
        }

    def execute_tool(self, tool_name: str, params: Dict[str, Any]) -> str:
        """Executes a tool by name with given parameters."""
        if tool_name not in self._tools:
            return f"Error: Tool '{tool_name}' not found."

        try:
            return self._tools[tool_name](**params)
        except Exception as e:
            return f"Error executing {tool_name}: {str(e)}"

    def get_available_tools(self) -> List[str]:
        """Returns a list of all tools Jarvis can use."""
        return list(self._tools.keys())

    # ==========================================================================
    # TOOL IMPLEMENTATIONS
    # ==========================================================================
    def _tool_click_at(self, x: int, y: int, button: str = 'left') -> str:
        self.controller.click(x, y, button=button)
        return f"Successfully clicked at ({x}, {y}) with {button} button."

    def _tool_type_text(self, text: str) -> str:
        self.controller.type_text(text)
        return f"Typed text: '{text}'"

    def _tool_press_key(self, key: str) -> str:
        self.controller.press_key(key)
        return f"Pressed key: {key}"

    def _tool_take_screenshot(self, filename: str = "current_state.png") -> str:
        path = self.controller.take_screenshot(filename)
        return f"Screenshot taken and saved to {path}"

    def _tool_hotkey(self, keys: List[str]) -> str:
        self.controller.hotkey(*keys)
        return f"Executed hotkey: {' + '.join(keys)}"
