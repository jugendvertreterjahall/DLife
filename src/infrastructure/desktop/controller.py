import pyautogui
import time
from PIL import Image
from pathlib import Path
from config.settings import DATA_PFAD

class DesktopController:
    """
    The 'Hands' of Jarvis.
    Provides low-level control over the mouse, keyboard, and screen.
    """
    def __init__(self):
        # Safety feature: Move mouse to any corner of the screen to abort pyautogui actions
        pyautogui.FAILSAFE = True
        self.screenshot_dir = DATA_PFAD / "Screenshots"
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)

    # ==========================================================================
    # MOUSE CONTROL
    # ==========================================================================
    def move_to(self, x: int, y: int, duration: float = 0.25):
        """Moves the mouse to specific coordinates."""
        pyautogui.moveTo(x, y, duration=duration)

    def click(self, x: int, y: int, button: str = 'left', clicks: int = 1, duration: float = 0.25):
        """Clicks at specific coordinates."""
        pyautogui.click(x, y, clicks=clicks, interval=0.1, button=button, duration=duration)

    def drag_to(self, x: int, y: int, duration: float = 0.5):
        """Drags the mouse to a position."""
        pyautogui.dragTo(x, y, duration=duration)

    # ==========================================================================
    # KEYBOARD CONTROL
    # ==========================================================================
    def type_text(self, text: str, interval: float = 0.05):
        """Types a string of text."""
        pyautogui.write(text, interval=interval)

    def press_key(self, key: str):
        """Presses a single key (e.g., 'enter', 'esc', 'win')."""
        pyautogui.press(key)

    def hotkey(self, *keys: str):
        """Executes a hotkey combination (e.g., 'ctrl', 'c')."""
        pyautogui.hotkey(*keys)

    # ==========================================================================
    # VISION (SCREENSHOTS)
    # ==========================================================================
    def take_screenshot(self, filename: str = "current_state.png") -> Path:
        """Takes a screenshot and saves it to the screenshots directory."""
        path = self.screenshot_dir / filename
        screenshot = pyautogui.screenshot()
        screenshot.save(path)
        return path

    def get_screen_size(self):
        """Returns the current screen resolution."""
        return pyautogui.size()

    def find_on_screen(self, image_path: str, confidence: float = 0.8):
        """
        Tries to find a specific image on the screen.
        Returns coordinates (x, y, width, height) or None.
        """
        try:
            location = pyautogui.locateOnScreen(image_path, confidence=confidence)
            return location
        except Exception as e:
            print(f"Vision Error: {e}")
            return None
