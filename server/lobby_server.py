import asyncio
import base64
from pathlib import Path
from typing import Any, Dict, Optional

from server.db_server import GameStoreDB
from shared.protocol import LOBBY_HOST, LOBBY_PORT


class ClientSession:
    def __init__(self) -> None:
        self.username: Optional[str] = None
        self.peer_ip: Optional[str] = None

    def is_authenticated(self) -> bool:
        return self.username is not None


class LobbyServer:
    def __init__(self, host: str = "0.0.0.0", port: int = LOBBY_PORT) -> None:
        root = Path(__file__).resolve().parent
        data_path = root / "database.json"
        games_path = root / "games"
        self.db = GameStoreDB(data_path=data_path, games_path=games_path)
        self.host = host
        self.port = port

    async def start(self) -> None:
        server = await asyncio.start_server(self.handle_client, self.host, self.port)
        addresses = ", ".join(str(sock.getsockname()) for sock in server.sockets or [])
        print(f"[LobbyServer] Listening on {addresses}")
        async with server:
            await server.serve_forever()

    async def handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        session = ClientSession()
        peer = writer.get_extra_info("peername")
        if peer and len(peer) >= 1:
            session.peer_ip = peer[0]
        print(f"[Lobby] {peer} connected.")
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
                self.db.logout("player", session.username)
            writer.close()
            await writer.wait_closed()
            print(f"[Lobby] {peer} disconnected.")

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
                    self.db.logout("player", session.username)
                session.username = None
                return self._dumps({"status": "ok"})

            # Auth-required actions
            self._require_auth(session)
            if action == "list_games":
                return self._list_games()
            if action == "get_game":
                return self._get_game(message)
            if action == "download_game":
                return self._download_game(message)
            if action == "list_rooms":
                return self._list_rooms(session.username or "")
            if action == "create_room":
                return self._create_room(message, session)
            if action == "join_room":
                return self._join_room(message, session)
            if action == "leave_room":
                return self._leave_room(message, session.username or "")
            if action == "room_status":
                return self._room_status(message)
            if action == "room_start":
                return self._room_start(message, session.username or "")
            if action == "add_review":
                return self._add_review(message, session.username or "")
            if action == "can_review":
                return self._can_review(message, session.username or "")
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
        self.db.register_user("player", username, password)
        return self._dumps({"status": "ok", "message": "註冊成功"})

    def _login(self, message: Dict[str, Any], session: ClientSession) -> str:
        username = message.get("username")
        password = message.get("password")
        if not username or not password:
            return self._dumps({"status": "error", "error": "缺少必要欄位"})
        if not self.db.verify_login("player", username, password):
            return self._dumps({"status": "error", "error": "帳號或密碼錯誤"})
        session.username = username
        return self._dumps({"status": "ok", "message": "登入成功"})

    def _list_games(self) -> str:
        games = [
            self._serialize_game(game, include_versions=False, include_reviews=True)
            for game in self.db.list_games()
        ]
        return self._dumps({"status": "ok", "games": games})

    def _get_game(self, message: Dict[str, Any]) -> str:
        game_id = message.get("game_id")
        if not game_id:
            return self._dumps({"status": "error", "error": "缺少遊戲 ID"})
        game = self.db.get_game(game_id)
        if not game or not game.is_active:
            return self._dumps({"status": "error", "error": "遊戲不可用"})
        return self._dumps(
            {
                "status": "ok",
                "game": self._serialize_game(game, include_reviews=True),
            }
        )

    def _download_game(self, message: Dict[str, Any]) -> str:
        game_id = message.get("game_id")
        version = message.get("version")
        if not game_id:
            return self._dumps({"status": "error", "error": "缺少遊戲 ID"})
        game = self.db.get_game(game_id)
        if not game or not game.is_active:
            return self._dumps({"status": "error", "error": "遊戲不可用"})
        target_version = None
        if version:
            for entry in game.versions:
                if entry.version == version:
                    target_version = entry
                    break
            if not target_version:
                return self._dumps({"status": "error", "error": "版本不存在"})
        else:
            target_version = game.latest_version()
        if not target_version:
            return self._dumps({"status": "error", "error": "尚未提供版本"})
        bundle_bytes = Path(target_version.bundle_path).read_bytes()
        payload = {
            "status": "ok",
            "game_id": game_id,
            "version": target_version.version,
            "manifest": target_version.manifest,
            "bundle_b64": base64.b64encode(bundle_bytes).decode(),
        }
        return self._dumps(payload)

    def _list_rooms(self, username: str) -> str:
        rooms = self.db.list_rooms()
        for room in rooms:
            room["is_host"] = room["host"] == username
        return self._dumps({"status": "ok", "rooms": rooms})

    def _create_room(self, message: Dict[str, Any], session: ClientSession) -> str:
        game_id = message.get("game_id")
        version = message.get("version")
        client_specified_ip = message.get("host_ip")
        final_host_ip = client_specified_ip if client_specified_ip else session.peer_ip
        if not game_id or not version:
            return self._dumps({"status": "error", "error": "缺少遊戲與版本資訊"})
        # 傳入 db 的時候使用 final_host_ip
        room = self.db.create_room(session.username or "", game_id, version, host_ip=final_host_ip)
        return self._dumps({"status": "ok", "room": room})

    def _join_room(self, message: Dict[str, Any], session: ClientSession) -> str:
        room_id = message.get("room_id")
        client_specified_ip = message.get("player_ip")
        final_peer_ip = client_specified_ip if client_specified_ip else session.peer_ip
        if not room_id:
            return self._dumps({"status": "error", "error": "缺少房間 ID"})
        # 傳入 db
        room = self.db.join_room(session.username or "", room_id, peer_ip=final_peer_ip)
        return self._dumps({"status": "ok", "room": room})

    def _leave_room(self, message: Dict[str, Any], username: str) -> str:
        room_id = message.get("room_id")
        if not room_id:
            return self._dumps({"status": "error", "error": "缺少房間 ID"})
        room = self.db.leave_room(username, room_id)
        return self._dumps({"status": "ok", "room": room})

    def _room_status(self, message: Dict[str, Any]) -> str:
        room_id = message.get("room_id")
        status = message.get("status")
        if not room_id or status not in {"waiting", "started", "finished"}:
            return self._dumps({"status": "error", "error": "狀態無效"})
        room = self.db.update_room_status(room_id, status)
        return self._dumps({"status": "ok", "room": room})

    def _room_start(self, message: Dict[str, Any], username: str) -> str:
        room_id = message.get("room_id")
        if not room_id:
            return self._dumps({"status": "error", "error": "缺少房間 ID"})
        room = self.db.start_game(room_id, username)
        return self._dumps({"status": "ok", "room": room})

    def _add_review(self, message: Dict[str, Any], username: str) -> str:
        game_id = message.get("game_id")
        rating = int(message.get("rating", 0))
        comment = message.get("comment", "")
        review = self.db.add_review(username, game_id, rating, comment)
        return self._dumps({"status": "ok", "review": review})

    def _can_review(self, message: Dict[str, Any], username: str) -> str:
        game_id = message.get("game_id")
        if not game_id:
            return self._dumps({"status": "error", "error": "缺少遊戲 ID"})
        ok = self.db.can_review(username, game_id)
        return self._dumps({"status": "ok", "can_review": ok})

    def _serialize_game(
        self,
        game,
        include_versions: bool = True,
        include_reviews: bool = False,
    ) -> Dict[str, Any]:
        payload = {
            "game_id": game.game_id,
            "name": game.name,
            "developer": game.developer,
            "description": game.description,
            "game_type": game.game_type,
            "max_players": game.max_players,
            "min_players": getattr(game, "min_players", None),
            "is_active": game.is_active,
            "latest_version": game.latest_version().version if game.latest_version() else None,
        }
        if include_versions:
            versions = sorted(game.versions, key=lambda v: v.uploaded_at)
            if versions:
                latest = versions[-1]
                payload["versions"] = [
                    {
                        "version": latest.version,
                        "changelog": latest.changelog,
                        "uploaded_at": latest.uploaded_at,
                    }
                ]
            else:
                payload["versions"] = []
        if include_reviews:
            reviews = self.db.list_reviews(game.game_id)
            avg = (
                sum(review["rating"] for review in reviews) / len(reviews)
                if reviews
                else 0
            )
            payload["reviews"] = reviews
            payload["average_rating"] = round(avg, 2) if reviews else None
        return payload

    def _loads(self, raw: str) -> Dict[str, Any]:
        import json

        return json.loads(raw)

    def _dumps(self, payload: Dict[str, Any]) -> str:
        import json

        return json.dumps(payload)


async def main() -> None:
    server = LobbyServer()
    await server.start()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Lobby server stopped.")
