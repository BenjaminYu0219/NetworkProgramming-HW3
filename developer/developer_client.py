import argparse
import base64
import io
import json
from pathlib import Path
from typing import Dict, Optional
from zipfile import ZipFile, ZIP_DEFLATED

from shared.protocol import DevClient, DEV_HOST, DEV_PORT

BASE_DIR = Path(__file__).resolve().parent
DEV_GAMES_DIR = BASE_DIR / "games"


class DeveloperCLI:
    def __init__(self, host: str = DEV_HOST, port: int = DEV_PORT) -> None:
        self.client = DevClient(host=host, port=port)
        self.username: Optional[str] = None
        self.workspace: Path = DEV_GAMES_DIR
        DEV_GAMES_DIR.mkdir(parents=True, exist_ok=True)

    def run(self) -> None:
        print("=== Developer Client ===")
        try:
            while True:
                if not self.username:
                    self.auth_menu()
                else:
                    self.main_menu()
        finally:
            self.client.close()

    def send(self, action: str, **payload) -> Dict:
        try:
            return self.client.request(action, **payload)
        except ConnectionError as exc:
            print(f"Developer Server 連線中斷: {exc}")
            raise SystemExit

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
            self.workspace = DEV_GAMES_DIR / username
            self.workspace.mkdir(parents=True, exist_ok=True)
            print(f"登入成功，歡迎 {username}")
        else:
            print(f"登入失敗: {resp.get('error')}")

    def main_menu(self) -> None:
        while self.username:
            print(
                "\nDeveloper 功能選單\n"
                "1. 查看我的遊戲\n"
                "2. 上架新遊戲\n"
                "3. 更新遊戲版本\n"
                "4. 下架遊戲\n"
                "5. 登出\n"
            )
            choice = input("選擇功能: ").strip()
            if choice not in {"1", "2", "3", "4", "5"}:
                print("請輸入合法的選項（1-5）")
                continue
            if choice == "1":
                self.list_games()
            elif choice == "2":
                self.create_game()
            elif choice == "3":
                self.update_game()
            elif choice == "4":
                self.deactivate_game()
            elif choice == "5":
                self.logout()
                break

    def logout(self) -> None:
        self.send("logout")
        print("已登出")
        self.username = None
        self.workspace = DEV_GAMES_DIR

    def list_games(self) -> None:
        if self.username and not self.workspace.exists():
            self.workspace.mkdir(parents=True, exist_ok=True)
        resp = self.send("list_games")
        if resp.get("status") != "ok":
            print(resp.get("error"))
            return
        server_games = {game.get("game_id"): game for game in resp.get("games", [])}
        folders = sorted([p for p in self.workspace.iterdir() if p.is_dir() and not p.name.startswith("__")])
        if not folders:
            print("目前沒有任何專案，請先建立。")
            return
        for folder in folders:
            meta = self._load_metadata(folder) or {}
            server_game = None
            if meta.get("game_id") and meta["game_id"] in server_games:
                server_game = server_games[meta["game_id"]]
            else:
                for g in resp.get("games", []):
                    if meta.get("game_name", folder.name).lower() == g["name"].lower():
                        server_game = g
                        break
            status = "已上架" if server_game and server_game.get("is_active") else "未上架"
            print(f"- {folder.name} ({status})")
            if server_game:
                for version in server_game.get("versions", []):
                    print(f"  • 版本 {version['version']} 上傳 {version['uploaded_at']}")

    def create_game(self) -> None:
        print("=== 新增遊戲 ===")
        selection = self._select_local_project_for_upload()
        if not selection:
            return
        directory, metadata = selection
        name = metadata.get("game_name") or directory.name
        description = metadata.get("description", "")
        game_type = metadata.get("game_type", "CLI")
        max_players = int(metadata.get("max_players", 2))
        min_players = int(metadata.get("min_players", 1))
        version = metadata.get("version", "1.0.0")
        changelog = ""
        manifest = self._load_manifest(directory, metadata)
        bundle_bytes = self._zip_directory(directory)
        resp = self.send(
            "create_game",
            name=name,
            description=description,
            game_type=game_type,
            max_players=max_players,
            min_players=min_players,
            version=version,
            changelog=changelog,
            manifest=manifest,
            bundle_b64=base64.b64encode(bundle_bytes).decode(),
        )
        if resp.get("status") == "ok":
            print(f"遊戲 {name} 已上架")
            self._persist_game_id(directory, metadata, resp["game"].get("game_id"))
        else:
            print(f"上架失敗: {resp.get('error')}")

    def update_game(self) -> None:
        print("=== 更新遊戲版本 ===")
        selection = self._select_uploaded_game()
        if not selection:
            return
        game_id = selection["game_id"]
        directory = self._locate_local_project(game_id, selection["name"])
        if not directory:
            print("找不到對應的本地專案資料夾，請確認 metadata 是否包含 game_id。")
            return
        version = input("新版本號: ").strip()
        changelog = input("版本更新內容: ").strip()
        manifest = self._load_manifest(directory)
        bundle_bytes = self._zip_directory(directory)
        resp = self.send(
            "update_game",
            game_id=game_id,
            version=version,
            changelog=changelog,
            manifest=manifest,
            bundle_b64=base64.b64encode(bundle_bytes).decode(),
        )
        if resp.get("status") == "ok":
            print("版本更新成功")
            meta = self._load_metadata(directory) or {}
            meta["version"] = version
            self._save_metadata(directory, meta)
        else:
            print(f"更新失敗: {resp.get('error')}")

    def deactivate_game(self) -> None:
        print("=== 下架遊戲 ===")
        selection = self._select_uploaded_game()
        if not selection:
            return
        resp = self.send("deactivate_game", game_id=selection["game_id"])
        if resp.get("status") == "ok":
            print("遊戲已下架")
        else:
            print(f"操作失敗: {resp.get('error')}")

    def _select_uploaded_game(self) -> Optional[Dict]:
        resp = self.send("list_games")
        if resp.get("status") != "ok":
            print(resp.get("error"))
            return None
        games = resp.get("games", [])
        if not games:
            print("尚未上架任何遊戲")
            return None
        for idx, game in enumerate(games, 1):
            print(f"[{idx}] {game['name']} (狀態: {'上架' if game['is_active'] else '下架'})")
        choice = input("選擇遊戲編號 (Enter 取消): ").strip()
        if not choice:
            return None
        if not choice.isdigit() or not (1 <= int(choice) <= len(games)):
            print("請輸入合法的編號")
            return None
        return games[int(choice) - 1]

    def _prompt_directory(self, label: str) -> Path:
        while True:
            path = Path(input(f"{label}: ").strip()).expanduser()
            if path.is_dir():
                return path
            print("路徑不存在，請重新輸入。")

    def _load_manifest(self, directory: Path, metadata: Optional[Dict] = None) -> Dict[str, str]:
        manifest_file = directory / "manifest.json"
        if manifest_file.exists():
            return json.loads(manifest_file.read_text(encoding="utf-8"))
        client_entry = (
            f"python {metadata.get('entry_point', 'main.py')}" if metadata else "python main.py"
        )
        server_entry = ""
        manifest = {"client": client_entry, "server": server_entry}
        manifest_file.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return manifest

    def _zip_directory(self, directory: Path) -> bytes:
        buffer = io.BytesIO()
        with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as zf:
            for file_path in directory.rglob("*"):
                if file_path.is_file():
                    arcname = file_path.relative_to(directory)
                    zf.write(file_path, arcname.as_posix())
        return buffer.getvalue()

    def _select_local_project_for_upload(self) -> Optional[tuple]:
        if self.username and not self.workspace.exists():
            self.workspace.mkdir(parents=True, exist_ok=True)
        folders = sorted([p for p in self.workspace.iterdir() if p.is_dir() and not p.name.startswith("__")])
        if not folders:
            print("目前沒有任何專案，請先建立。")
            return None
        while True:
            resp = self.send("list_games")
            server_games = {game.get("game_id"): game for game in resp.get("games", [])} if resp.get("status") == "ok" else {}
            print("選擇要上架的遊戲：")
            for idx, folder in enumerate(folders, 1):
                meta = self._load_metadata(folder)
                display_name = meta.get("game_name", folder.name) if meta else folder.name
                server_game = None
                if meta and meta.get("game_id") and meta["game_id"] in server_games:
                    server_game = server_games[meta["game_id"]]
                else:
                    for g in resp.get("games", []):
                        if display_name.lower() == g["name"].lower():
                            server_game = g
                            break
                status = "已上架" if server_game and server_game.get("is_active") else "未上架"
                print(f"[{idx}] {display_name} ({status}) -> {folder}")
            choice = input("請輸入編號 (Enter 取消): ").strip()
            if not choice:
                return None
            if not choice.isdigit() or not (1 <= int(choice) <= len(folders)):
                print("請輸入合法的編號")
                continue
            folder = folders[int(choice) - 1]

            metadata = self._load_metadata(folder)
            if metadata is None:
                print("找不到 metadata.json，請確認專案內容。")
                continue

            # 選擇後即檢查是否已上架
            if resp.get("status") == "ok":
                for g in resp.get("games", []):
                    if (metadata.get("game_id") and metadata["game_id"] == g.get("game_id")) or (
                        metadata.get("game_name") and metadata["game_name"].lower() == g["name"].lower()
                    ):
                        print("該遊戲已上架，如欲更新版本請用更新遊戲版本選單")
                        return None

            while True:
                self._print_metadata(metadata)
                opt = input("1. 確認上架  2. 修改並儲存  3. 取消: ").strip()
                if opt == "1":
                    return folder, metadata
                if opt == "2":
                    metadata = self._edit_metadata(folder, metadata)
                    continue
                if opt == "3":
                    return None
                print("請輸入 1/2/3。")

    def _load_metadata(self, directory: Path) -> Optional[Dict]:
        meta_file = directory / "metadata.json"
        if not meta_file.exists():
            return None
        try:
            return json.loads(meta_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print(f"metadata.json 內容無法解析：{meta_file}")
            return None

    def _edit_metadata(self, directory: Path, metadata: Dict) -> Dict:
        fields = [
            ("game_name", "遊戲名稱"),
            ("description", "簡介"),
            ("game_type", "遊戲類型 (CLI/GUI/多人)"),
            ("version", "版本號"),
            ("author", "作者"),
            ("min_players", "最少玩家數"),
            ("max_players", "最大玩家數"),
            ("entry_point", "Client 入口檔案"),
        ]
        for key, label in fields:
            current = metadata.get(key, "")
            new_val = input(f"{label} [{current}]: ").strip()
            if new_val:
                if key in {"min_players", "max_players"}:
                    try:
                        metadata[key] = int(new_val)
                    except ValueError:
                        print(f"{label} 必須為數字，已保留原值。")
                        continue
                else:
                    metadata[key] = new_val
        meta_file = directory / "metadata.json"
        meta_file.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        print("已更新 metadata.json")
        return metadata

    def _print_metadata(self, metadata: Dict) -> None:
        print("\n-- metadata.json --")
        for key, val in metadata.items():
            print(f"{key}: {val}")
        print("-------------------\n")

    def _save_metadata(self, directory: Path, metadata: Dict) -> None:
        (directory / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    def _persist_game_id(self, directory: Path, metadata: Dict, game_id: Optional[str]) -> None:
        if not game_id:
            return
        metadata["game_id"] = game_id
        self._save_metadata(directory, metadata)

    def _locate_local_project(self, game_id: str, game_name: str) -> Optional[Path]:
        candidates = []
        for folder in self.workspace.iterdir():
            if not folder.is_dir() or folder.name.startswith("__"):
                continue
            meta = self._load_metadata(folder)
            if not meta:
                continue
            if meta.get("game_id") == game_id or meta.get("game_name", "").lower() == game_name.lower():
                candidates.append(folder)
        if len(candidates) == 1:
            return candidates[0]
        if not candidates:
            return None
        # 多個匹配時取 first
        return candidates[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Developer client")
    parser.add_argument("--host", default=DEV_HOST, help="Developer server host")
    parser.add_argument("--port", type=int, default=DEV_PORT, help="Developer server port")
    args = parser.parse_args()
    DeveloperCLI(host=args.host, port=args.port).run()
