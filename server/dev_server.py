import asyncio
import base64
from pathlib import Path
from typing import Any, Dict, Optional

from server.db_server import GameStoreDB
from shared.protocol import DEV_HOST, DEV_PORT

MAX_MESSAGE_BYTES = 50 * 1024 * 1024  # allow large bundle uploads


class ClientSession:
    def __init__(self) -> None:
        self.username: Optional[str] = None

    def is_authenticated(self) -> bool:
        return self.username is not None


class DeveloperServer:
    def __init__(self, host: str = "0.0.0.0", port: int = DEV_PORT) -> None:
        root = Path(__file__).resolve().parent
        data_path = root / "database.json"
        games_path = root / "games"
        self.db = GameStoreDB(data_path=data_path, games_path=games_path)
        self.host = host
        self.port = port

    async def start(self) -> None:
        server = await asyncio.start_server(
            self.handle_client, self.host, self.port, limit=MAX_MESSAGE_BYTES
        )
        addresses = ", ".join(str(sock.getsockname()) for sock in server.sockets or [])
        print(f"[DeveloperServer] Listening on {addresses}")
        async with server:
            await server.serve_forever()

    async def handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        session = ClientSession()
        peer = writer.get_extra_info("peername")
        print(f"[Dev] {peer} connected.")
        try:
            while not reader.at_eof():
                raw = await reader.readline()
                if not raw:
                    break
                response = await self.dispatch(raw.decode(), session)
                writer.write(response.encode() + b"\n")
                await writer.drain()
        finally:
            if session.username:
                self.db.logout("developer", session.username)
            writer.close()
            await writer.wait_closed()
            print(f"[Dev] {peer} disconnected.")

    async def dispatch(self, raw: str, session: ClientSession) -> str:
        try:
            message = self._loads(raw)
        except Exception:
            return self._dumps({"status": "error", "error": "JSON 格式錯誤"})
        action = message.get("action")
        try:
            if action == "register":
                return self._register(message)
            if action == "login":
                return self._login(message, session)
            if action == "logout":
                if session.username:
                    self.db.logout("developer", session.username)
                session.username = None
                return self._dumps({"status": "ok"})
            if action == "list_games":
                self._require_auth(session)
                return self._list_games(session.username or "")
            if action == "create_game":
                self._require_auth(session)
                return self._create_game(message, session.username or "")
            if action == "update_game":
                self._require_auth(session)
                return self._update_game(message, session.username or "")
            if action == "deactivate_game":
                self._require_auth(session)
                return self._deactivate_game(message, session.username or "")
            return self._dumps({"status": "error", "error": "未知 action"})
        except (ValueError, PermissionError) as exc:
            return self._dumps({"status": "error", "error": str(exc)})
        except Exception as exc:  # pragma: no cover
            return self._dumps({"status": "error", "error": f"Server error: {exc}"})

    def _require_auth(self, session: ClientSession) -> None:
        if not session.is_authenticated():
            raise PermissionError("請先登入")

    def _register(self, message: Dict[str, Any]) -> str:
        username = message.get("username")
        password = message.get("password")
        if not username or not password:
            return self._dumps({"status": "error", "error": "缺少必要欄位"})
        self.db.register_user("developer", username, password)
        return self._dumps({"status": "ok", "message": "註冊成功"})

    def _login(self, message: Dict[str, Any], session: ClientSession) -> str:
        username = message.get("username")
        password = message.get("password")
        if not username or not password:
            return self._dumps({"status": "error", "error": "缺少必要欄位"})
        if not self.db.verify_login("developer", username, password):
            return self._dumps({"status": "error", "error": "帳號或密碼錯誤"})
        session.username = username
        return self._dumps({"status": "ok", "message": "登入成功"})

    def _list_games(self, username: str) -> str:
        games = [
            self._serialize_game(game)
            for game in self.db.list_games(include_inactive=True)
            if game.developer == username
        ]
        return self._dumps({"status": "ok", "games": games})

    def _create_game(self, message: Dict[str, Any], username: str) -> str:
        required = [
            "name",
            "description",
            "game_type",
            "max_players",
            "min_players",
            "version",
            "manifest",
            "bundle_b64",
        ]
        if not all(field in message for field in required):
            return self._dumps({"status": "error", "error": "缺少必要欄位"})
        bundle_bytes = base64.b64decode(message["bundle_b64"])
        game = self.db.create_game(
            developer=username,
            name=message["name"],
            description=message["description"],
            game_type=message["game_type"],
            max_players=int(message["max_players"]),
            min_players=int(message.get("min_players", 1)),
            version=message["version"],
            changelog=message.get("changelog", ""),
            manifest=message.get("manifest", {}),
            bundle_bytes=bundle_bytes,
        )
        return self._dumps({"status": "ok", "game": self._serialize_game(game)})

    def _update_game(self, message: Dict[str, Any], username: str) -> str:
        required = ["game_id", "version", "manifest", "bundle_b64"]
        if not all(field in message for field in required):
            return self._dumps({"status": "error", "error": "缺少必要欄位"})
        bundle_bytes = base64.b64decode(message["bundle_b64"])
        game = self.db.update_game_version(
            developer=username,
            game_id=message["game_id"],
            version=message["version"],
            changelog=message.get("changelog", ""),
            manifest=message.get("manifest", {}),
            bundle_bytes=bundle_bytes,
        )
        return self._dumps({"status": "ok", "game": self._serialize_game(game)})

    def _deactivate_game(self, message: Dict[str, Any], username: str) -> str:
        game_id = message.get("game_id")
        if not game_id:
            return self._dumps({"status": "error", "error": "缺少遊戲 ID"})
        game = self.db.deactivate_game(username, game_id)
        return self._dumps({"status": "ok", "game": self._serialize_game(game)})

    def _serialize_game(self, game) -> Dict[str, Any]:
        versions = sorted(game.versions, key=lambda v: v.uploaded_at)
        payload = {
            "game_id": game.game_id,
            "name": game.name,
            "developer": game.developer,
            "description": game.description,
            "game_type": game.game_type,
            "max_players": game.max_players,
            "min_players": getattr(game, "min_players", None),
            "is_active": game.is_active,
            "latest_version": versions[-1].version if versions else None,
            "versions": [
                {
                    "version": versions[-1].version,
                    "changelog": versions[-1].changelog,
                    "uploaded_at": versions[-1].uploaded_at,
                }
            ]
            if versions
            else [],
        }
        return payload

    def _loads(self, raw: str) -> Dict[str, Any]:
        import json

        return json.loads(raw)

    def _dumps(self, payload: Dict[str, Any]) -> str:
        import json

        return json.dumps(payload)


async def main() -> None:
    server = DeveloperServer()
    await server.start()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Developer server stopped.")
