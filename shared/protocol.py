import json
import socket
from typing import Any, Dict

# 預設連線目標（Client 用），可透過 CLI 覆寫
DEV_HOST = "linux1.cs.nycu.edu.tw"
DEV_PORT = 62900
LOBBY_HOST = "linux1.cs.nycu.edu.tw"
LOBBY_PORT = 62901


class JsonClient:
    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.sock = socket.create_connection((host, port))
        self.stream = self.sock.makefile("rwb")

    def request(self, action: str, **payload: Any) -> Dict[str, Any]:
        envelope = dict(payload)
        envelope["action"] = action
        try:
            self.stream.write(json.dumps(envelope).encode() + b"\n")
            self.stream.flush()
            line = self.stream.readline()
        except OSError as exc:
            raise ConnectionError("無法連線至伺服器") from exc
        if not line:
            raise ConnectionError("伺服器已關閉連線")
        try:
            return json.loads(line.decode())
        except json.JSONDecodeError as exc:
            raise ConnectionError("收到無效的伺服器回應") from exc

    def close(self) -> None:
        try:
            self.stream.close()
        finally:
            self.sock.close()


class DevClient(JsonClient):
    def __init__(self, host: str = DEV_HOST, port: int = DEV_PORT) -> None:
        super().__init__(host, port)


class LobbyClient(JsonClient):
    def __init__(self, host: str = LOBBY_HOST, port: int = LOBBY_PORT) -> None:
        super().__init__(host, port)
