import json
import os
import platform
import socket
import select
import threading
from typing import Any, Dict, Optional, Tuple

INTERRUPT_TOKEN = "__USER_INTERRUPT__"


class JsonSocket:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self._reader = sock.makefile("r", encoding="utf-8")
        self._send_lock = threading.Lock()

    def send(self, message: Dict[str, Any]) -> None:
        data = json.dumps(message, separators=(",", ":"))
        payload = f"{data}\n".encode("utf-8")
        with self._send_lock:
            self.sock.sendall(payload)

    def receive(self) -> Optional[Dict[str, Any]]:
        line = self._reader.readline()
        if not line:
            return None
        return json.loads(line)

    def close(self) -> None:
        try:
            self._reader.close()
        finally:
            self.sock.close()

    def is_disconnected(self) -> bool:
        if self.sock._closed:
            return True
        try:
            readable, _, _ = select.select([self.sock], [], [], 0)
            if readable:
                data = self.sock.recv(1, socket.MSG_PEEK)
                if not data:
                    return True
        except (OSError, ConnectionResetError, BrokenPipeError):
            return True
        return False

    def poll(self, timeout: float = 0.0) -> Tuple[bool, Optional[Dict[str, Any]]]:
        """Check if a full JSON message is ready without blocking longer than timeout."""
        if self.sock._closed:
            return True, None
        try:
            readable, _, _ = select.select([self.sock], [], [], timeout)
        except (OSError, ValueError):
            # Socket most likely became invalid.
            return True, None
        if not readable:
            return False, None
        message = self.receive()
        return True, message


def create_tcp_server_socket(host: str, port: int, backlog: int = 5) -> socket.socket:
    """Create a TCP server socket with common options pre-configured."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(backlog)
    return srv


def create_tcp_client_socket(host: str, port: int, timeout: Optional[float] = None) -> socket.socket:
    """Create a TCP client socket and connect to the specified endpoint."""
    cli = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if timeout is not None:
        cli.settimeout(timeout)
    cli.connect((host, port))
    return cli


class LobbyProtocolError(Exception):
    """Raised when the lobby protocol encounters unexpected input."""


def safe_close(sock: Optional[socket.socket]) -> None:
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    finally:
        sock.close()

def clear_terminal_screen():
    """No-op for this game to避免清空終端內容。"""
    return
