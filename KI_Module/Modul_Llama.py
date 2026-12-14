import requests

def _ollama_request(model_name, prompt):
    """Zentrale, robuste Funktion für Ollama-Aufrufe."""
    url = "http://localhost:11434/api/generate"

    # WICHTIG: Proxy deaktivieren, um 'Connection Refused' auf localhost zu vermeiden
    session = requests.Session()
    session.trust_env = False

    data = {
        "model": model_name,
        "prompt": prompt,
        "stream": False,
    }

    try:
        # Timeout auf 120s setzen, da Modelle Zeit zum Denken brauchen
        response = session.post(url, json=data, timeout=120)
        response.raise_for_status()
        return response.json().get("response", "Keine Antwort vom Modell erhalten.")
    except requests.exceptions.ConnectionError:
        return "Fehler: Verbindung zu Ollama fehlgeschlagen. Bitte prüfe, ob Ollama läuft."
    except requests.exceptions.HTTPError as e:
        return f"Fehler: Ollama antwortete mit Status {response.status_code}. Modell {model_name} eventuell nicht installiert."
    except Exception as e:
        return f"Ein unerwarteter Fehler ist aufgetreten: {str(e)}"

def frage_llama(frage, key=None):
    # Standardmäßig llama3 oder llama3.2
    return _ollama_request("llama3.2", frage)
