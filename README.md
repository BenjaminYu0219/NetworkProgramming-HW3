# Network Programming HW3 - Game Store System

> 由於相關套件 pygame 僅支援 Python 3.11，請務必使用 3.11 版環境。

## 安裝 Python 3.11
- Windows（在 CMD 執行）：`winget install --id Python.Python.3.11 -e`
- macOS：
  1. 安裝 Homebrew  
     `/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"`
  2. 安裝 Python 3.11  
     `brew install python@3.11`

## 安裝套件
切換到專案根目錄後執行：
```
pip install -r requirements.txt
```

## 執行方式
- 啟動伺服器（可帶入要綁定的 host/port）  
  ```
  python -m server.server --dev-port {dev-port} --lobby-port {lobby-port}
  ```
- 開發者端（指定要連線的 server host/port，host 需為 server 的 IP、port 需為 server 的 dev-port）  
  ```
  python -m developer.developer_client --host {host} --port {dev-port}
  ```
- 玩家端（指定要連線的 server host/port，host 需為 server 的 IP、port 需為 server 的 lobby-port，`--local-ip` 可選填本機可被對手連線的 IP）  
  ```
  python -m player.lobby_client --host {host} --port {lobby-port} [--local-ip {local-ip-for-game-connection}]
  ```
