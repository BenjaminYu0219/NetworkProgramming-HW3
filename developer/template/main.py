import socket
import sys
import argparse
import json
import struct
import threading
import time

# ==========================================
# [平台核心區] 通訊協定輔助函式
# 開發者請勿移除此區塊，以免破壞與 Server 的溝通機制
# ==========================================

def send_json(sock, data):
    """將字典資料轉換為 JSON 並發送 (Header + Body)"""
    try:
        json_data = json.dumps(data).encode('utf-8')
        # Big-endian, 4 bytes unsigned int for length
        header = struct.pack('>I', len(json_data))
        sock.sendall(header + json_data)
    except Exception as e:
        print(f"[系統錯誤] 發送失敗: {e}")
        # raise e # 視情況決定是否拋出錯誤或僅記錄

def recv_json(sock):
    """接收 JSON 資料 (Header + Body)"""
    try:
        # 1. 先讀取 4 bytes 的長度檔頭
        header = _recv_all(sock, 4)
        if not header:
            return None
        length = struct.unpack('>I', header)[0]
        
        # 2. 再根據長度讀取內容
        body = _recv_all(sock, length)
        if not body:
            return None
        return json.loads(body.decode('utf-8'))
    except Exception as e:
        print(f"[系統錯誤] 接收失敗: {e}")
        return None

def _recv_all(sock, n):
    """輔助函式：確保讀滿 n 個 bytes"""
    data = b''
    while len(data) < n:
        packet = sock.recv(n - len(data))
        if not packet:
            return None
        data += packet
    return data

# ==========================================
# [遊戲邏輯區] 這裡填入您的遊戲程式碼
# ==========================================

class GameServer:
    def __init__(self, port):
        self.port = port
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.running = False
        self.clients = {} # 儲存連線的玩家

    def start(self):
        try:
            self.sock.bind(('0.0.0.0', self.port))
            self.sock.listen(5)
            print(f"[Server] 遊戲伺服器啟動於 Port {self.port}")
            self.running = True
            
            # 這裡可以啟動一個 Thread 處理遊戲主迴圈
            # threading.Thread(target=self.game_loop, daemon=True).start()

            while self.running:
                client_sock, addr = self.sock.accept()
                print(f"[Server] 玩家連線: {addr}")
                # 簡單範例：為每個玩家啟動一個處理 Thread
                threading.Thread(target=self.handle_client, args=(client_sock,), daemon=True).start()
        except Exception as e:
            print(f"[Server] 錯誤: {e}")
        finally:
            self.sock.close()

    def handle_client(self, client_sock):
        """處理單一玩家的訊息"""
        try:
            while self.running:
                data = recv_json(client_sock)
                if not data: break
                
                # TODO: 處理玩家輸入
                print(f"[Server] 收到: {data}")
                
                # TODO: 回傳遊戲狀態 (範例)
                # send_json(client_sock, {"type": "SNAPSHOT", "data": "..."})
        except:
            pass
        finally:
            client_sock.close()

class GameClient:
    def __init__(self, ip, port, user_id):
        self.server_ip = ip
        self.server_port = port
        self.user_id = user_id
        self.sock = None
        self.running = False

    def start(self):
        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.connect((self.server_ip, self.server_port))
            print(f"[Client] 已連線至 {self.server_ip}:{self.server_port}")
            self.running = True
            
            # 發送握手包
            send_json(self.sock, {"type": "HELLO", "user_id": self.user_id})

            # 啟動接收 Thread
            threading.Thread(target=self.listen, daemon=True).start()
            
            # TODO: 這裡啟動 Pygame 或 CLI 介面
            self.run_ui()
            
        except Exception as e:
            print(f"[Client] 連線失敗: {e}")
        finally:
            if self.sock: self.sock.close()

    def listen(self):
        while self.running:
            try:
                data = recv_json(self.sock)
                if not data: break
                # TODO: 更新本地遊戲狀態
                # self.state = data
            except:
                break

    def run_ui(self):
        """簡單的 CLI 測試介面 (請換成 Pygame)"""
        print("遊戲輸入迴圈啟動 (輸入 q 離開)...")
        while self.running:
            cmd = input()
            if cmd == 'q': 
                self.running = False
                break
            if self.sock:
                send_json(self.sock, {"type": "INPUT", "cmd": cmd})

# ==========================================
# [平台入口區] 程式啟動點
# ==========================================

def main():
    parser = argparse.ArgumentParser(description="Game Standard Entry Point")
    
    # 平台會傳入 role (a=Host/Server, b=Client)
    parser.add_argument("role", choices=["a", "b"], help="Role: a=Host, b=Client", nargs="?")
    
    # 連線參數
    parser.add_argument("--public-host", default="127.0.0.1", help="Host IP")
    parser.add_argument("--peer-host", help="Target Host IP")
    parser.add_argument("--port", type=int, required=True, help="Game Port")
    
    # 其他可能參數
    parser.add_argument("--user-id", type=int, default=0, help="User ID")

    args, _ = parser.parse_known_args()

    # 如果沒有給 role，可能是測試模式，預設當 Client
    if not args.role:
        args.role = "b"

    if args.role == "a":
        # === 啟動 Server (Host) ===
        # 為了 P2P 單機雙開，Server 通常跑在背景，然後自己也起一個 Client 連自己
        print(f"[Launcher] 啟動 Host (Server + Client 1) 於 Port {args.port}...")
        
        # 1. 啟動 Server
        server = GameServer(args.port)
        server_thread = threading.Thread(target=server.start, daemon=True)
        server_thread.start()
        time.sleep(0.5) # 等待 Server Ready
        
        # 2. 啟動 Client 連自己
        client = GameClient("127.0.0.1", args.port, user_id=1)
        client.start()

    elif args.role == "b":
        # === 啟動 Client (Guest) ===
        target_ip = args.peer_host if args.peer_host else args.public_host
        print(f"[Launcher] 啟動 Client (Player 2) 連線至 {target_ip}:{args.port}...")
        
        client = GameClient(target_ip, args.port, user_id=2)
        client.start()

if __name__ == "__main__":
    main()