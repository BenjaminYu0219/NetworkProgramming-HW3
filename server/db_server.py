import json
import shutil
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional


def utc_timestamp() -> str:
    return datetime.utcnow().isoformat()


def slugify(value: str) -> str:
    slug = "".join(ch.lower() if ch.isalnum() else "-" for ch in value)
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-") or f"game-{uuid.uuid4().hex[:8]}"


@dataclass
class GameVersion:
    version: str
    changelog: str
    bundle_path: str
    uploaded_at: str
    manifest: Dict[str, str]


@dataclass
class GameEntry:
    game_id: str
    name: str
    slug: str
    developer: str
    description: str
    game_type: str
    max_players: int
    min_players: int = 1
    is_active: bool = True
    versions: List[GameVersion] = field(default_factory=list)

    def latest_version(self) -> Optional[GameVersion]:
        if not self.versions:
            return None
        return sorted(self.versions, key=lambda v: v.uploaded_at)[-1]


class GameStoreDB:
    """
    Thread-safe JSON persistence layer shared by both developer and lobby servers.
    """

    def __init__(self, data_path: Path, games_path: Path) -> None:
        self.data_path = data_path
        self.games_path = games_path
        self.games_path.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        if not self.data_path.exists():
            self.data = {
                "developers": {},
                "players": {},
                "games": {},
                "rooms": {},
                "reviews": {},
                "player_history": {},
                "sessions": {"developer": {}, "player": {}},
            }
            self._persist()
            return
        with self.data_path.open("r", encoding="utf-8") as fh:
            self.data = json.load(fh)

    def _refresh(self) -> None:
        if self.data_path.exists():
            with self.data_path.open("r", encoding="utf-8") as fh:
                self.data = json.load(fh)
        else:
            self._load()

    def _persist(self) -> None:
        tmp_path = self.data_path.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2)
        tmp_path.replace(self.data_path)

    # Account management -------------------------------------------------
    def register_user(self, role: str, username: str, password: str) -> None:
        if role not in {"developer", "player"}:
            raise ValueError("Unknown role")
        bucket = "developers" if role == "developer" else "players"
        with self.lock:
            self._refresh()
            if username in self.data[bucket]:
                raise ValueError("帳號已被使用")
            self.data[bucket][username] = {"password": password, "games": []}
            if role == "player":
                self.data[bucket][username].pop("games", None)
                self.data["player_history"].setdefault(username, [])
            self.data["sessions"].setdefault(role, {})
            self._persist()

    def verify_login(self, role: str, username: str, password: str) -> bool:
        bucket = "developers" if role == "developer" else "players"
        with self.lock:
            self._refresh()
            record = self.data[bucket].get(username)
            if not record or record.get("password") != password:
                return False
            if username in self.data["sessions"].get(role, {}):
                raise PermissionError("帳號已在其他裝置登入")
            self.data["sessions"][role][username] = utc_timestamp()
            self._persist()
        return True

    def logout(self, role: str, username: str) -> None:
        with self.lock:
            self._refresh()
            self.data["sessions"].setdefault(role, {}).pop(username, None)
            self._persist()

    # Game management ----------------------------------------------------
    def create_game(
        self,
        developer: str,
        name: str,
        description: str,
        game_type: str,
        max_players: int,
        min_players: int,
        version: str,
        changelog: str,
        manifest: Dict[str, str],
        bundle_bytes: bytes,
    ) -> GameEntry:
        slug = slugify(name)
        with self.lock:
            self._refresh()
            for existing in self.data["games"].values():
                if existing["name"].lower() == name.lower():
                    raise ValueError("已有同名遊戲")
            game_id = uuid.uuid4().hex
            bundle_path = self._write_bundle(game_id, version, bundle_bytes)
            version_entry = {
                "version": version,
                "changelog": changelog,
                "bundle_path": bundle_path,
                "uploaded_at": utc_timestamp(),
                "manifest": manifest,
            }
            game_payload = {
                "game_id": game_id,
                "name": name,
                "slug": slug,
                "developer": developer,
                "description": description,
                "game_type": game_type,
                "max_players": max_players,
                "min_players": min_players,
                "is_active": True,
                "versions": [version_entry],
            }
            self.data["games"][game_id] = game_payload
            self.data["developers"][developer]["games"].append(game_id)
            self._persist()
            return self._to_game_entry(game_payload)

    def update_game_version(
        self,
        developer: str,
        game_id: str,
        version: str,
        changelog: str,
        manifest: Dict[str, str],
        bundle_bytes: bytes,
    ) -> GameEntry:
        with self.lock:
            self._refresh()
            game = self.data["games"].get(game_id)
            if not game:
                raise ValueError("遊戲不存在")
            if game["developer"] != developer:
                raise PermissionError("無權限更新此遊戲")
            if any(v["version"] == version for v in game["versions"]):
                raise ValueError("版本已存在")
            bundle_path = self._write_bundle(game_id, version, bundle_bytes)
            game["versions"].append(
                {
                    "version": version,
                    "changelog": changelog,
                    "bundle_path": bundle_path,
                    "uploaded_at": utc_timestamp(),
                    "manifest": manifest,
                }
            )
            # 若 metadata 有更新過 min/max players，可同步（可選）
            if "min_players" in manifest:
                try:
                    game["min_players"] = int(manifest["min_players"])
                except Exception:
                    pass
            self._persist()
            return self._to_game_entry(game)

    def deactivate_game(self, developer: str, game_id: str) -> GameEntry:
        with self.lock:
            self._refresh()
            game = self.data["games"].get(game_id)
            if not game:
                raise ValueError("遊戲不存在")
            if game["developer"] != developer:
                raise PermissionError("無權限下架此遊戲")
            # 移除實體檔案
            bundle_dir = self.games_path / game_id
            if bundle_dir.exists():
                shutil.rmtree(bundle_dir, ignore_errors=True)
            # 從資料庫移除遊戲與相關引用
            self.data["games"].pop(game_id, None)
            dev_games = self.data["developers"].get(developer, {}).get("games", [])
            if game_id in dev_games:
                dev_games.remove(game_id)
            # 清除相關房間
            rooms_to_delete = [
                rid for rid, room in self.data["rooms"].items() if room.get("game_id") == game_id
            ]
            for rid in rooms_to_delete:
                self.data["rooms"].pop(rid, None)
            # 清除評論
            self.data["reviews"].pop(game_id, None)
            self._persist()
            return self._to_game_entry(game)

    def list_games(self, include_inactive: bool = False) -> List[GameEntry]:
        self._refresh()
        games = []
        for record in self.data["games"].values():
            if include_inactive or record.get("is_active", True):
                games.append(self._to_game_entry(record))
        games.sort(key=lambda g: g.name)
        return games

    def get_game(self, game_id: str) -> Optional[GameEntry]:
        self._refresh()
        record = self.data["games"].get(game_id)
        return self._to_game_entry(record) if record else None

    def _write_bundle(self, game_id: str, version: str, bundle_bytes: bytes) -> str:
        folder = self.games_path / game_id / version
        folder.mkdir(parents=True, exist_ok=True)
        bundle_path = folder / "bundle.zip"
        bundle_path.write_bytes(bundle_bytes)
        return str(bundle_path)

    # Room management ----------------------------------------------------
    def list_rooms(self) -> List[Dict]:
        self._refresh()
        rooms = list(self.data["rooms"].values())
        rooms.sort(key=lambda r: r["created_at"], reverse=True)
        return rooms

    def create_room(self, host: str, game_id: str, version: str, host_ip: Optional[str] = None) -> Dict:
        with self.lock:
            self._refresh()
            self._ensure_not_in_other_room(host)
            game = self.data["games"].get(game_id)
            if not game or not game.get("is_active", True):
                raise ValueError("遊戲不可用")
            if version not in [v["version"] for v in game["versions"]]:
                raise ValueError("版本不存在")
            room_id = uuid.uuid4().hex[:8]
            room = {
                "room_id": room_id,
                "game_id": game_id,
                "version": version,
                "host": host,
                "players": [host],
                "player_ips": {host: host_ip} if host_ip else {},
                "ready": [],
                "status": "waiting",
                "created_at": utc_timestamp(),
                "max_players": game["max_players"],
            }
            self.data["rooms"][room_id] = room
            self._persist()
            return room

    def join_room(self, username: str, room_id: str, peer_ip: Optional[str] = None) -> Dict:
        with self.lock:
            self._refresh()
            room = self._require_room(room_id)
            if room["status"] != "waiting":
                raise ValueError("該房間目前無法加入")
            if username in room["players"]:
                return room
            self._ensure_not_in_other_room(username)
            if len(room["players"]) >= room["max_players"]:
                raise ValueError("房間人數已滿")
            room["players"].append(username)
            if peer_ip:
                room.setdefault("player_ips", {})[username] = peer_ip
            room.setdefault("ready", [])
            self._persist()
            return room

    def leave_room(self, username: str, room_id: str) -> Dict:
        with self.lock:
            self._refresh()
            room = self._require_room(room_id)
            if username in room["players"]:
                room["players"].remove(username)
            if "ready" in room and username in room.get("ready", []):
                room["ready"].remove(username)
            if not room["players"]:
                del self.data["rooms"][room_id]
            else:
                if room["host"] == username:
                    room["host"] = room["players"][0]
                self.data["rooms"][room_id] = room
            self._persist()
            return room

    def update_room_status(self, room_id: str, status: str) -> Dict:
        with self.lock:
            self._refresh()
            room = self._require_room(room_id)
            room["status"] = status
            if status == "finished":
                room["ready"] = []
                for username in room["players"]:
                    history = self.data["player_history"].setdefault(username, [])
                    history.append(
                        {
                            "game_id": room["game_id"],
                            "version": room["version"],
                            "room_id": room_id,
                            "finished_at": utc_timestamp(),
                            "can_review": True,
                        }
                    )
            self._persist()
            return room

    def start_game(self, room_id: str, username: str) -> Dict:
        with self.lock:
            self._refresh()
            room = self._require_room(room_id)
            if username not in room["players"]:
                raise PermissionError("您不在此房間中")
            if len(room["players"]) < 2:
                raise ValueError("至少需要兩位玩家才能開始遊戲")
            ready = room.setdefault("ready", [])
            if username not in ready:
                ready.append(username)
            if len(ready) >= len(room["players"]):
                room["status"] = "started"
            self._persist()
            return room

    def _require_room(self, room_id: str) -> Dict:
        room = self.data["rooms"].get(room_id)
        if not room:
            raise ValueError("房間不存在")
        room.setdefault("ready", [])
        return room

    def _ensure_not_in_other_room(self, username: str) -> None:
        for room in self.data["rooms"].values():
            if username in room.get("players", []):
                raise ValueError("使用者已在其他房間，請先離開")

    # Reviews ------------------------------------------------------------
    def add_review(
        self, username: str, game_id: str, rating: int, comment: str
    ) -> Dict:
        if rating < 1 or rating > 5:
            raise ValueError("評分範圍為 1-5")
        with self.lock:
            self._refresh()
            history = self.data["player_history"].get(username, [])
            if not any(entry["game_id"] == game_id for entry in history):
                raise PermissionError("尚未遊玩此遊戲")
            reviews = self.data["reviews"].setdefault(game_id, [])
            reviews.append(
                {
                    "username": username,
                    "rating": rating,
                    "comment": comment,
                    "created_at": utc_timestamp(),
                }
            )
            self._persist()
            return reviews[-1]

    def can_review(self, username: str, game_id: str) -> bool:
        self._refresh()
        history = self.data["player_history"].get(username, [])
        return any(entry["game_id"] == game_id for entry in history)

    def list_reviews(self, game_id: str) -> List[Dict]:
        self._refresh()
        reviews = self.data["reviews"].get(game_id, [])
        reviews = sorted(reviews, key=lambda r: r["created_at"], reverse=True)
        return reviews

    # Helpers ------------------------------------------------------------
    def _to_game_entry(self, payload: Optional[Dict]) -> Optional[GameEntry]:
        if payload is None:
            return None
        versions = [
            GameVersion(
                version=v["version"],
                changelog=v.get("changelog", ""),
                bundle_path=v["bundle_path"],
                uploaded_at=v["uploaded_at"],
                manifest=v.get("manifest", {}),
            )
            for v in payload.get("versions", [])
        ]
        return GameEntry(
            game_id=payload["game_id"],
            name=payload["name"],
            slug=payload["slug"],
            developer=payload["developer"],
            description=payload["description"],
            game_type=payload["game_type"],
            max_players=payload["max_players"],
            min_players=payload.get("min_players", payload.get("max_players", 1)),
            is_active=payload.get("is_active", True),
            versions=versions,
        )
