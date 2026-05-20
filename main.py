import uvicorn
import socket
from config import SERVER_HOST, SERVER_PORT

def get_local_ip() -> str:
    """Get local LAN IP address (the one reachable from phone on same WiFi)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))  # doesn't actually send data
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

if __name__ == "__main__":
    ip = get_local_ip()
    print(f"\n  DMXcat Clone starting...")
    print(f"  Open on your phone: http://{ip}:{SERVER_PORT}\n")
    uvicorn.run("server.app:app", host=SERVER_HOST, port=SERVER_PORT, reload=False)
