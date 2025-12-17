import argparse
import base64
import io
import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Optional
from zipfile import ZipFile

from shared.protocol import LobbyClient, LOBBY_HOST, LOBBY_PORT

BASE_DIR = Path(__file__).resolve().parent
DOWNLOAD_ROOT = BASE_DIR / "downloads"


class LobbyCLI:
    def __init__(self, host: str = LOBBY_HOST, port: int = LOBBY_PORT, local_ip: str = None) -> None:
        self.client = LobbyClient(host=host, port=port)
        self.username: Optional[str] = None
        self.local_ip = local_ip
        DOWNLOAD_ROOT.mkdir(parents=True, exist_ok=True)

    def send(self, action: str, **payload) -> Dict:
        try:
            return self.client.request(action, **payload)
        except ConnectionError as exc:
            print(f"Lobby Server 連線中斷: {exc}")
            raise SystemExit

    def run(self) -> None:
        print("=== Lobby Client ===")
        try:
            while True:
                if not self.username:
                    self.auth_menu()
                else:
                    self.main_menu()
        finally:
            self.client.close()

    def auth_menu(self) -> None:
        while not self.username:
            print("\n1. 註冊  2. 登入  3. 離開")
            choice = input("選擇功能: ").strip()
            if choice == "1":
                self.register()
            elif choice == "2":
                self.login()
            elif choice == "3":
                raise SystemExit
            else:
                print("請輸入合法的選項（1-3）")

    def register(self) -> None:
        username = input("建立帳號名稱: ").strip()
        password = input("設定密碼: ").strip()
        resp = self.send("register", username=username, password=password)
        if resp.get("status") == "ok":
            print("註冊成功，請重新登入。")
        else:
            print(f"註冊失敗: {resp.get('error')}")

    def login(self) -> None:
        username = input("帳號: ").strip()
        password = input("密碼: ").strip()
        resp = self.send("login", username=username, password=password)
        if resp.get("status") == "ok":
            self.username = username
            (DOWNLOAD_ROOT / username).mkdir(parents=True, exist_ok=True)
            print(f"登入成功，歡迎 {username}")
        else:
            print(f"登入失敗: {resp.get('error')}")

    def main_menu(self) -> None:
        while self.username:
            print(
                "\n玩家主選單\n"
                "1. 瀏覽商城\n"
                "2. 已下載的遊戲\n"
                "3. 房間 / 遊戲管理\n"
                "4. 評分與評論\n"
                "5. 登出\n"
            )
            choice = input("選擇功能: ").strip()
            if choice not in {"1", "2", "3", "4", "5"}:
                print("請輸入合法的選項（1-5）")
                continue
            if choice == "1":
                self.browse_store()
            elif choice == "2":
                self.view_downloads()
            elif choice == "3":
                self.room_menu()
            elif choice == "4":
                self.review_game()
            elif choice == "5":
                self.logout()
                break

    def logout(self) -> None:
        self.send("logout")
        self.username = None
        print("已登出")

    def browse_store(self) -> None:
        resp = self.send("list_games")
        if resp.get("status") != "ok":
            print(resp.get("error"))
            return
        downloaded = {gid: ver for gid, ver, _ in self._list_local_games()}
        games = resp.get("games", [])
        if not games:
            print("目前商城沒有遊戲")
            return
        annotated = []
        for game in games:
            latest = game.get("latest_version") or self._server_latest_version(game)
            status = ""
            if game["game_id"] in downloaded:
                if latest and downloaded[game["game_id"]] != latest:
                    status = "（已下載，有可用的更新）"
                else:
                    status = "（已下載）"
            annotated.append((game, status))
        for idx, (game, status) in enumerate(annotated, 1):
            rating = game.get("average_rating")
            rating_text = f"平均 {rating}" if rating else "尚無評分"
            print(f"[{idx}] {game['name']} - {rating_text} {status}")
        choice = input("選擇遊戲編號 (Enter 取消): ").strip()
        if not choice:
            return
        if not choice.isdigit() or not (1 <= int(choice) <= len(annotated)):
            print("請輸入合法的編號")
            return
        game = annotated[int(choice) - 1][0]
        detail = self.show_game_details(game["game_id"], source="server")
        if not detail:
            return
        print(f"作者: {detail.get('developer')}")
        downloaded_ver = downloaded.get(game["game_id"])
        latest = detail.get("latest_version") or self._server_latest_version(detail)
        if not downloaded_ver:
            action = input("1. 下載  2. 返回: ").strip()
            if action == "1":
                self._download_game(detail["game_id"], detail)
        else:
            if latest and downloaded_ver != latest:
                action = input("1. 更新  2. 返回: ").strip()
                if action == "1":
                    self._download_game(detail["game_id"], detail)
            else:
                action = input("1. 重新下載  2. 返回: ").strip()
                if action == "1":
                    self._download_game(detail["game_id"], detail)

    def show_game_details(self, game_id: str, source: str = "server") -> Optional[Dict]:
        resp = self.send("get_game", game_id=game_id)
        if resp.get("status") != "ok":
            if source == "local_down":
                print("此遊戲已下架，無法取得評分")
            else:
                print(resp.get("error"))
            return None
        game = resp["game"]
        print(f"\n=== {game['name']} ===")
        print(game["description"])
        min_p = game.get("min_players", "N/A")
        max_p = game.get("max_players", "N/A")
        print(f"類型: {game['game_type']} | 最少玩家數: {min_p} | 最大玩家數: {max_p}")
        latest_version = None
        if game.get("versions"):
            latest_version = game["versions"][-1]
            print(f"最新版本: {latest_version['version']} (上傳於 {latest_version['uploaded_at']})")
        reviews = game.get("reviews", [])
        if reviews:
            print("\n玩家評論:")
            for review in reviews[:5]:
                print(f" {review['username']}：{review['rating']}分 - {review['comment']}")
        else:
            print("\n尚無評論。")
        return game

    def _download_game(self, game_id: str, game_detail: Optional[Dict] = None) -> None:
        payload: Dict[str, str] = {"game_id": game_id}
        resp = self.send("download_game", **payload)
        if resp.get("status") != "ok":
            print(resp.get("error"))
            return
        if game_detail is None:
            game_detail = self.show_game_details(game_id)
            if not game_detail:
                return
        bundle_bytes = base64.b64decode(resp["bundle_b64"])
        version = resp["version"]
        manifest = resp.get("manifest", {})
        target = self._install_game(game_id, version, bundle_bytes, manifest, game_detail)
        print(f"已安裝 {game_detail.get('name', game_id)} 版本 {version} -> {target}")

    def room_menu(self) -> None:
        while True:
            print(
                "\n房間管理\n"
                "1. 查看房間列表\n"
                "2. 建立房間\n"
                "3. 加入房間\n"
                "4. 離開房間\n"
                "5. 開始遊戲\n"
                "6. 返回上一層\n"
            )
            choice = input("選擇功能: ").strip()
            if choice not in {"1", "2", "3", "4", "5", "6"}:
                print("請輸入合法的選項（1-6）")
                continue
            if choice == "1":
                self.list_rooms()
            elif choice == "2":
                self.create_room()
            elif choice == "3":
                self.join_room()
            elif choice == "4":
                self.leave_room()
            elif choice == "5":
                self.start_game()
            elif choice == "6":
                break

    def list_rooms(self) -> None:
        resp = self.send("list_rooms")
        if resp.get("status") != "ok":
            print(resp.get("error"))
            return
        rooms = resp.get("rooms", [])
        if not rooms:
            print("目前沒有房間，請建立新的房間")
            return
        for room in rooms:
            players = ", ".join(room["players"])
            host = "(房主)" if room["is_host"] else ""
            game_name = self._get_game_name(room["game_id"])
            print(
                f"房間 {room['room_id']} 遊戲:{game_name} "
                f"版本:{room['version']} 狀態:{room['status']} {host}"
            )
            print(f" 玩家: {players}")

    def create_room(self) -> None:
        if self._current_room():
            print("您已在房間中，請先離開。")
            return
        local_games = self._list_local_games()
        if not local_games:
            print("尚未安裝任何遊戲，請先下載。")
            return
        server_resp = self.send("list_games")
        if server_resp.get("status") != "ok":
            print(server_resp.get("error"))
            return
        server_games = {g["game_id"]: g for g in server_resp.get("games", [])}
        available_games = [(gid, ver, path) for gid, ver, path in local_games if gid in server_games]
        if not available_games:
            print("本地已下載的遊戲都已下架，無法建立房間。")
            return
        print("可用的已下載遊戲：")
        for idx, (game_id, version, path) in enumerate(available_games, 1):
            meta = self._load_installed_metadata(path)
            name = meta.get("name", game_id) if meta else game_id
            print(f"[{idx}] {name} v{version} -> {path}")
        selection = input("選擇要建立房間的編號: ").strip()
        if not selection.isdigit() or not (1 <= int(selection) <= len(available_games)):
            print("請輸入合法的編號")
            return
        idx = int(selection) - 1
        game_id, version, _ = available_games[idx]
        # 確認使用最新版本
        latest = self._latest_version_on_server(game_id)
        if latest and latest != version:
            print("請先更新到最新版本後再建立房間。")
            return
        payload = {
            "game_id": game_id,
            "version": version
        }
        if self.local_ip:
            payload["host_ip"] = self.local_ip  # 告訴 Server 用這個 IP 給對手連線
        resp = self.send("create_room", **payload)
        if resp.get("status") == "ok":
            room = resp["room"]
            room_game = self._get_game_name(room["game_id"])
            print(f"已建立房間，遊戲：{room_game}，等待玩家加入。")
        else:
            print(resp.get("error"))

    def join_room(self) -> None:
        if self._current_room():
            print("您已在房間中，請先離開再加入其他房間。")
            return
        resp_list = self.send("list_rooms")
        if resp_list.get("status") != "ok":
            print(resp_list.get("error"))
            return
        rooms_raw = resp_list.get("rooms", [])
        if isinstance(rooms_raw, dict):
            rooms_raw = list(rooms_raw.values())
        rooms = [
            r for r in rooms_raw
            if r.get("status") == "waiting"
            and len(r.get("players", [])) < r.get("max_players", 0)
            and self.username not in r.get("players", [])
        ]
        if not rooms:
            print("目前沒有可加入的房間")
            return
        print("可加入的房間：")
        for idx, room in enumerate(rooms, 1):
            players = ", ".join(room["players"])
            game_name = self._get_game_name(room["game_id"])
            print(f"[{idx}] 房間 {room['room_id']} 遊戲:{game_name} 版本:{room['version']} 玩家:{players}")
        choice = input("選擇房間編號 (Enter 取消): ").strip()
        if not choice:
            return
        if not choice.isdigit() or not (1 <= int(choice) <= len(rooms)):
            print("請輸入合法的編號")
            return
        room = rooms[int(choice) - 1]
        local_versions = {gid: ver for gid, ver, _ in self._list_local_games()}
        local_ver = local_versions.get(room["game_id"])
        if not local_ver or local_ver != room["version"]:
            print("請先下載或更新到最新版本後再加入房間")
            return
        room_id = room["room_id"]
        payload = {"room_id": room_id}
        if self.local_ip:
            payload["player_ip"] = self.local_ip
        resp = self.send("join_room", **payload)
        if resp.get("status") == "ok":
            game_name = self._get_game_name(resp["room"]["game_id"])
            print(f"已加入房間，遊戲：{game_name}")
        else:
            print(resp.get("error"))

    def leave_room(self) -> None:
        room = self._current_room()
        if not room:
            print("您目前不在任何房間")
            return
        confirm = input(f"確定要離開房間 {room['room_id']}? (y/N): ").strip().lower()
        if confirm != "y":
            return
        resp = self.send("leave_room", room_id=room["room_id"])
        if resp.get("status") == "ok":
            print("已離開房間")
        else:
            print(resp.get("error"))

    def start_game(self) -> None:
        room = self._current_room()
        if not room:
            print("請先加入或建立房間才能開始遊戲。")
            return
        if len(room["players"]) < 2:
            print("房間尚未滿員，請等待其他玩家加入。")
            return
        latest = self._latest_version_on_server(room["game_id"])
        local_path = self._get_local_game_path(room["game_id"], room["version"])
        if latest and room["version"] != latest:
            print("請先更新到最新版本")
            return
        if not local_path:
            print("本地沒有對應版本，請先下載")
            return
        resp = self.send("room_start", room_id=room["room_id"])
        if resp.get("status") != "ok":
            print(resp.get("error"))
            return
        updated = resp.get("room", room)
        if updated.get("status") != "started":
            print("已送出開始遊戲請求，等待其他玩家同意...")
            for _ in range(30):
                time.sleep(1)
                check = self._current_room()
                if check and check.get("status") == "started":
                    updated = check
                    break
            if updated.get("status") != "started":
                print("仍在等待其他玩家，稍後再試。")
                return
        manifest = self._load_installed_manifest(local_path)
        command = manifest.get("client")
        if not command:
            print("此遊戲未定義 client 指令")
            return
        # 如果 manifest 使用通用的 `python`，改為實際的執行緒路徑，避免系統找不到命令
        import sys

        tokens = command.strip().split()
        if tokens and tokens[0] in {"python", "python3"}:
            tokens[0] = sys.executable
            command = " ".join(tokens)
        # 將房主設定為 Player A、加入者為 Player B，於啟動指令帶入角色
        role_token = "a" if self.username == updated.get("host") else "b"
        # 取得對手與自己 IP（由 LobbyServer 帶回）
        player_ips = updated.get("player_ips", {})
        host_ip = player_ips.get(updated.get("host"))
        peer_ip = None
        for uname, ip in player_ips.items():
            if uname != self.username:
                peer_ip = ip
                break
        args = []
        if role_token == "a":
            if host_ip:
                args.extend(["--public-host", host_ip])
            if peer_ip:
                args.extend(["--peer-host", peer_ip])
        else:
            if peer_ip is None:
                peer_ip = host_ip
            if peer_ip:
                args.extend(["--peer-host", peer_ip])
        if role_token not in command.split():
            command = f"{command} {role_token}"
        if args:
            command = f"{command} " + " ".join(args)
        game_name = self._get_game_name(updated["game_id"])
        print(f"啟動遊戲 {game_name} 於 {local_path}")
        try:
            subprocess.run(command, cwd=local_path, shell=True, check=False)
        except KeyboardInterrupt:
            print("遊戲已中斷，正在結束房間...")
        finally:
            try:
                self.send("room_status", room_id=updated["room_id"], status="finished")
            except SystemExit:
                pass
            except Exception as exc:
                print(f"回報房間狀態失敗: {exc}")

    def review_game(self) -> None:
        resp = self.send("list_games")
        if resp.get("status") != "ok":
            print(resp.get("error"))
            return
        game = self._select_game_from_list(resp.get("games", []))
        if not game:
            return
        # 先確認是否曾經遊玩
        check = self.send("can_review", game_id=game["game_id"])
        if check.get("status") == "ok" and not check.get("can_review"):
            print("尚未遊玩此遊戲，無法評論。")
            return
        # 輸入評分，直到合法為止
        while True:
            rating = input("評分 (1-5): ").strip()
            if rating == "0":
                return
            if rating.isdigit() and 1 <= int(rating) <= 5:
                break
            print("請輸入 1 到 5 的數字評分（或輸入 0 返回）")
        comment = input("評論: ").strip()
        resp = self.send("add_review", game_id=game["game_id"], rating=rating, comment=comment)
        if resp.get("status") == "ok":
            print("感謝您的評論！")
        else:
            print(resp.get("error"))

    def _install_game(
        self,
        game_id: str,
        version: str,
        bundle_bytes: bytes,
        manifest: Dict[str, str],
        game_detail: Optional[Dict] = None,
    ) -> Path:
        base = DOWNLOAD_ROOT / (self.username or "player")
        target = base / game_id / version
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
        with ZipFile(io.BytesIO(bundle_bytes)) as zf:
            zf.extractall(target)
        meta_file = target / "metadata.json"
        meta_payload = {
            "game_id": game_id,
            "version": version,
            "manifest": manifest,
        }
        if game_detail:
            meta_payload.update(
                {
                    "name": game_detail.get("name"),
                    "description": game_detail.get("description"),
                    "game_type": game_detail.get("game_type"),
                    "min_players": game_detail.get("min_players"),
                    "max_players": game_detail.get("max_players"),
                }
            )
        meta_file.write_text(json.dumps(meta_payload, indent=2), encoding="utf-8")
        return target

    def _list_local_games(self) -> List:
        results = []
        base = DOWNLOAD_ROOT / (self.username or "player")
        if not base.exists():
            return results
        for game_dir in base.iterdir():
            if not game_dir.is_dir():
                continue
            versions = [v for v in game_dir.iterdir() if v.is_dir()]
            if not versions:
                continue
            # 以資料夾名稱排序，取最後當最新
            latest_dir = sorted(versions, key=lambda p: p.name)[-1]
            results.append((game_dir.name, latest_dir.name, latest_dir))
        return results

    def _get_local_game_path(self, game_id: str, version: str) -> Optional[Path]:
        base = DOWNLOAD_ROOT / (self.username or "player")
        candidate = base / game_id / version
        return candidate if candidate.exists() else None

    def _load_installed_manifest(self, path: Path) -> Dict[str, str]:
        meta = path / "metadata.json"
        if meta.exists():
            return json.loads(meta.read_text(encoding="utf-8")).get("manifest", {})
        return {}

    def _load_installed_metadata(self, path: Path) -> Optional[Dict]:
        meta = path / "metadata.json"
        if meta.exists():
            try:
                return json.loads(meta.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return None
        return None

    def _delete_local_game(self, version_path: Path) -> None:
        try:
            game_folder = version_path.parent
            if game_folder.exists():
                shutil.rmtree(game_folder)
                print("已刪除本地遊戲檔案")
        except OSError as exc:
            print(f"刪除失敗: {exc}")

    def _select_game_from_list(self, games: List[Dict], downloaded_ids: Optional[set] = None) -> Optional[Dict]:
        if not games:
            print("目前沒有可選擇的遊戲")
            return None
        for idx, game in enumerate(games, 1):
            rating = game.get("average_rating")
            rating_text = f"平均 {rating}" if rating else "尚無評分"
            downloaded = " (已下載)" if downloaded_ids and game["game_id"] in downloaded_ids else ""
            print(f"[{idx}] {game['name']} - {rating_text}{downloaded}")
        choice = input("選擇遊戲編號 (Enter 取消): ").strip()
        if not choice:
            return None
        if not choice.isdigit() or not (1 <= int(choice) <= len(games)):
            print("請輸入合法的編號")
            return None
        return games[int(choice) - 1]

    def _current_room(self) -> Optional[Dict]:
        resp = self.send("list_rooms")
        if resp.get("status") != "ok":
            return None
        for room in resp.get("rooms", []):
            if self.username in room.get("players", []):
                return room
        return None

    def _server_latest_version(self, game: Dict) -> Optional[str]:
        if game.get("latest_version"):
            return game["latest_version"]
        versions = game.get("versions", [])
        if not versions:
            return None
        versions_sorted = sorted(versions, key=lambda v: v.get("uploaded_at", ""))
        return versions_sorted[-1]["version"]

    def _latest_version_on_server(self, game_id: str) -> Optional[str]:
        resp = self.send("get_game", game_id=game_id)
        if resp.get("status") != "ok":
            return None
        return self._server_latest_version(resp["game"])

    def _get_game_name(self, game_id: str) -> str:
        try:
            resp = self.send("get_game", game_id=game_id)
            if resp.get("status") == "ok":
                return resp["game"].get("name", game_id)
        except SystemExit:
            pass
        # fallback to local metadata
        for gid, version, path in self._list_local_games():
            if gid == game_id:
                meta = self._load_installed_metadata(path)
                if meta and meta.get("name"):
                    return meta["name"]
        return game_id

    def view_downloads(self) -> None:
        local_games = self._list_local_games()
        if not local_games:
            print("尚未下載任何遊戲")
            return
        server_resp = self.send("list_games")
        server_games = {g["game_id"]: g for g in server_resp.get("games", [])} if server_resp.get("status") == "ok" else {}

        print("已下載的遊戲：")
        for idx, (game_id, version, path) in enumerate(local_games, 1):
            server_game = server_games.get(game_id)
            status = ""
            if not server_game:
                status = "（已下架）"
            else:
                latest = self._server_latest_version(server_game)
                if latest and version != latest:
                    status = "（有可用的更新）"
            meta = self._load_installed_metadata(path)
            display_name = meta.get("name", game_id) if meta else game_id
            print(f"[{idx}] {display_name} 版本 {version} {status}")
        choice = input("選擇遊戲查看詳情 (Enter 返回): ").strip()
        if not choice:
            return
        if not choice.isdigit() or not (1 <= int(choice) <= len(local_games)):
            print("請輸入合法的選項")
            return
        game_id, version, path = local_games[int(choice) - 1]
        server_game = server_games.get(game_id)
        meta = self._load_installed_metadata(path)
        display_name = meta.get("name", game_id) if meta else game_id
        latest = self._server_latest_version(server_game) if server_game else None
        if server_game:
            self.show_game_details(game_id, source="server")
            latest = server_game.get("latest_version") or self._server_latest_version(server_game)
            if latest and version != latest:
                action = input("1. 更新  2. 刪除  3. 返回: ").strip()
                if action == "1":
                    self._download_game(game_id, server_game)
                elif action == "2":
                    self._delete_local_game(path)
            else:
                action = input("1. 刪除  2. 返回: ").strip()
                if action == "1":
                    self._delete_local_game(path)
        else:
            print("此遊戲已下架，無法取得評分")
            if meta:
                print(f"\n=== {display_name} ===")
                print(meta.get("description", ""))
                print(f"本地版本: {meta.get('version')}")
            else:
                print(f"本地版本: {version}")
            action = input("1. 刪除  2. 返回: ").strip()
            if action == "1":
                self._delete_local_game(path)

    def update_games(self) -> None:
        local_games = self._list_local_games()
        if not local_games:
            print("尚未下載任何遊戲")
            return
        server_resp = self.send("list_games")
        if server_resp.get("status") != "ok":
            print(server_resp.get("error"))
            return
        server_games = {g["game_id"]: g for g in server_resp.get("games", [])}
        candidates = []
        for game_id, version, path in local_games:
            server_game = server_games.get(game_id)
            if not server_game:
                continue
            latest = self._server_latest_version(server_game)
            if latest and version != latest:
                candidates.append((game_id, latest, server_game))
        if not candidates:
            print("目前沒有可更新的遊戲")
            return
        print("可更新的遊戲：")
        for idx, (gid, latest, sg) in enumerate(candidates, 1):
            print(f"[{idx}] {sg['name']} -> 最新版本 {latest}")
        choice = input("選擇要更新的遊戲編號 (Enter 取消): ").strip()
        if not choice:
            return
        if not choice.isdigit() or not (1 <= int(choice) <= len(candidates)):
            print("請輸入合法的編號")
            return
        game_id, latest, server_game = candidates[int(choice) - 1]
        self._download_game(game_id, server_game)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Player lobby client")
    parser.add_argument("--host", default=LOBBY_HOST, help="Lobby server host")
    parser.add_argument("--port", type=int, default=LOBBY_PORT, help="Lobby server port")
    parser.add_argument("--local-ip", default="127.0.0.1", help="Manually specify local IP for P2P connection")
    args = parser.parse_args()
    LobbyCLI(host=args.host, port=args.port, local_ip=args.local_ip).run()
