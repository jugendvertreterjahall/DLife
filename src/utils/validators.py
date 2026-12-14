from datetime import datetime

def ist_gueltiges_datum(text: str) -> bool:
    """Prüft, ob ein Text im Format JJJJ-MM-TT vorliegt."""
    try:
        datetime.strptime(text, "%Y-%m-%d")
        return True
    except (ValueError, TypeError):
        return False

def ist_gueltige_uhrzeit(text: str) -> bool:
    """Prüft, ob ein Text im Format HH:MM vorliegt."""
    try:
        datetime.strptime(text, "%H:%M")
        return True
    except (ValueError, TypeError):
        return False
