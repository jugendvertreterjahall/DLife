import requests
import json

def test_ollama_connection():
    url = "http://localhost:11434/api/tags"
    print(f"Testing connection to Ollama at {url}...")

    try:
        response = requests.get(url, timeout=5)
        if response.status_code == 200:
            print("✅ SUCCESS: Ollama is running and reachable!")
            models = response.json().get('models', [])
            print(f"Found {len(models)} models:")
            for m in models:
                print(f" - {m['name']}")
            return True
        else:
            print(f"❌ FAILED: Ollama responded with status code {response.status_code}")
            return False
    except requests.exceptions.ConnectionError:
        print("❌ FAILED: Connection refused. Is Ollama running?")
        print("\nTroubleshooting steps:")
        print("1. Open your Task Manager and check if 'ollama.exe' is running.")
        print("2. Try opening http://localhost:11434 in your browser.")
        print("3. If you use a VPN or Firewall, make sure port 11434 is open.")
        return False
    except Exception as e:
        print(f"❌ AN UNEXPECTED ERROR OCCURRED: {e}")
        return False

if __name__ == "__main__":
    test_ollama_connection()
