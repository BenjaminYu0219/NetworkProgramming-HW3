import socket
import sys
import argparse
import json
import struct
import threading
import time
import queue

# 引入既有的遊戲核心與介面
from memory_game import MemoryGameState, generate_shuffled_deck
from cli import MemoryGameCLI
from common import INTERRUPT_TOKEN

# ==========================================
# [平台核心區] 通訊協定輔助函式
# ==========================================

def send_json(sock, data):
    try:
        json_data = json.dumps(data).encode('utf-8')
        header = struct.pack('>I', len(json_data))
        sock.sendall(header + json_data)
    except Exception as e:
        print(f"[系統錯誤] 發送失敗: {e}")

def recv_json(sock):
    try:
        header = _recv_all(sock, 4)
        if not header: return None
        length = struct.unpack('>I', header)[0]
        body = _recv_all(sock, length)
        if not body: return None
        return json.loads(body.decode('utf-8'))
    except Exception as e:
        return None

def _recv_all(sock, n):
    data = b''
    while len(data) < n:
        packet = sock.recv(n - len(data))
        if not packet: return None
        data += packet
    return data

# ==========================================
# [遊戲邏輯區] Memory Matching Server & Client
# ==========================================

class GameServer:
    def __init__(self, base_port, port_range=20):
        self.base_port = base_port
        self.port_range = port_range
        self.port = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.running = False
        
        # 遊戲狀態管理
        self.clients = {}
        # [關鍵修正] 使用 RLock (可重入鎖) 避免 process_input -> broadcast 造成的死結
        self.lock = threading.RLock()
        self.game_state = None
        self.scores = {1: 0, 2: 0}
        self.turn = 1
        self.selected_indices = []
        
        self.match_score = 10
        self.mismatch_penalty = 5

        self._bind_available_port()

    def _bind_available_port(self):
        for p in range(self.base_port, self.base_port + self.port_range):
            try:
                self.sock.bind(('0.0.0.0', p))
                self.port = p
                print(f"[Server] 成功綁定 Port {self.port}")
                return
            except OSError:
                continue
        raise RuntimeError(f"[Server] 無法在範圍 {self.base_port}-{self.base_port+self.port_range} 內找到可用 Port")

    def start(self):
        try:
            self.sock.listen(5)
            print(f"[Server] 等待玩家連線中...")
            self.running = True

            while len(self.clients) < 2 and self.running:
                try:
                    client_sock, addr = self.sock.accept()
                    threading.Thread(target=self.accept_client, args=(client_sock, addr), daemon=True).start()
                except OSError:
                    break
            
            while self.running:
                time.sleep(1)

        except Exception as e:
            print(f"[Server] 錯誤: {e}")
        finally:
            try: self.sock.close()
            except: pass

    def accept_client(self, sock, addr):
        try:
            data = recv_json(sock)
            if not data or data.get("type") != "HELLO":
                sock.close()
                return

            user_id = data.get("user_id")
            print(f"[Server] 玩家 {user_id} ({addr}) 已連線")

            with self.lock:
                if user_id in self.clients:
                    try: self.clients[user_id].close()
                    except: pass
                self.clients[user_id] = sock

            if len(self.clients) == 2 and not self.game_state:
                self.start_game()
            
            self.handle_client(sock, user_id)

        except Exception as e:
            print(f"[Server] Handshake error: {e}")
            sock.close()

    def start_game(self):
        print("[Server] 雙方到齊，遊戲開始！")
        deck = generate_shuffled_deck()
        self.game_state = MemoryGameState(values=deck)
        self.scores = {1: 0, 2: 0}
        self.turn = 1
        self.selected_indices = []

        self.broadcast({
            "type": "INIT",
            "values": deck,
            "preview_time": 5
        })

        time.sleep(5)
        self.broadcast({"type": "HIDE_ALL"})
        self.broadcast_ui_update(message="遊戲開始！輪到 Player 1")

    def handle_client(self, sock, user_id):
        try:
            while self.running:
                data = recv_json(sock)
                if not data: break
                
                if data.get("type") == "INPUT":
                    self.process_input(user_id, data)
        except Exception:
            pass
        finally:
            with self.lock:
                if user_id in self.clients:
                    del self.clients[user_id]
            sock.close()
            if self.running:
                self.broadcast({"type": "TERMINATE", "reason": "對方已斷線"})
                self.running = False
                try: self.sock.close()
                except: pass

    def process_input(self, user_id, data):
        # 這裡取得 Lock
        with self.lock:
            if self.turn != user_id: return 

            if data.get("cmd") == "CLICK":
                idx = data.get("index")
                
                if not self.game_state.is_valid_choice(idx):
                    return
                if idx in self.selected_indices:
                    return

                val = self.game_state.reveal(idx)
                self.selected_indices.append(idx)
                # 這裡呼叫 broadcast，會再次嘗試取得 Lock (RLock 允許這樣做)
                self.broadcast({"type": "REVEAL", "index": idx, "value": val})

                if len(self.selected_indices) == 2:
                    self.check_match()

    def check_match(self):
        idx1, idx2 = self.selected_indices
        val1 = self.game_state.values[idx1]
        val2 = self.game_state.values[idx2]
        
        match = (val1 == val2)
        current_player = self.turn
        
        if match:
            self.game_state.remove_pair(idx1, idx2)
            self.scores[current_player] += self.match_score
            msg = f"Player {current_player} 配對成功！ (+{self.match_score})"
            self.broadcast({"type": "REMOVE", "indices": [idx1, idx2]})
        else:
            self.scores[current_player] -= self.mismatch_penalty
            msg = f"配對失敗... (-{self.mismatch_penalty})"
            self.broadcast_ui_update(message=msg)
            time.sleep(1.5) 
            
            self.game_state.hide(idx1)
            self.game_state.hide(idx2)
            self.broadcast({"type": "HIDE", "indices": [idx1, idx2]})
            
            self.turn = 2 if self.turn == 1 else 1

        self.selected_indices = []
        
        if self.game_state.all_pairs_found():
            winner = "平手"
            if self.scores[1] > self.scores[2]: winner = "Player 1"
            elif self.scores[2] > self.scores[1]: winner = "Player 2"
            
            self.broadcast_ui_update(message=f"遊戲結束！贏家: {winner}")
            self.broadcast({"type": "GAME_OVER", "winner": winner})
            print("[Server] 遊戲結束，關閉連線。")
            try: self.sock.close()
            except: pass
            self.running = False
        else:
            self.broadcast_ui_update(message=f"輪到 Player {self.turn}")

    def broadcast_ui_update(self, message=""):
        state_pkt = {
            "type": "UPDATE_UI",
            "scores": {
                "A": {"player": "Player 1", "score": self.scores[1]},
                "B": {"player": "Player 2", "score": self.scores[2]}
            },
            "turn": self.turn,
            "message": message
        }
        self.broadcast(state_pkt)

    def broadcast(self, data):
        with self.lock:
            targets = list(self.clients.values())
        for sock in targets:
            try: send_json(sock, data)
            except: pass

class GameClient:
    def __init__(self, ip, port, user_id, scan=False):
        self.server_ip = ip
        self.base_port = port
        self.scan = scan
        self.user_id = user_id
        self.sock = None
        self.running = False
        
        self.gui_event_queue = queue.Queue()
        self.gui_input_queue = queue.Queue()
        
        role_name = "Player 1 (Host)" if user_id == 1 else "Player 2"
        self.gui = MemoryGameCLI(
            role=role_name,
            username=f"Player{user_id}",
            event_queue=self.gui_event_queue,
            input_queue=self.gui_input_queue,
            on_exit=self.on_gui_exit
        )

    def start(self):
        try:
            if self.scan:
                self.connect_with_scan_retry()
            else:
                self.connect_direct(self.base_port)

            self.running = True
            send_json(self.sock, {"type": "HELLO", "user_id": self.user_id})

            threading.Thread(target=self.listen_network, daemon=True).start()
            threading.Thread(target=self.listen_input, daemon=True).start()
            
            self.gui.run_loop()
            
        except Exception as e:
            print(f"[Client] 連線失敗: {e}")
        finally:
            if self.sock: self.sock.close()
            self.running = False

    def connect_direct(self, port):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.connect((self.server_ip, port))
        print(f"[Client] 已連線至 {self.server_ip}:{port}")

    def connect_with_scan_retry(self, range_limit=20, timeout=60):
        start_time = time.time()
        print(f"[Client] 正在搜尋 Server ({self.server_ip} Ports {self.base_port}~)...")
        
        while time.time() - start_time < timeout:
            for p in range(self.base_port, self.base_port + range_limit):
                try:
                    temp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    temp_sock.settimeout(0.1)
                    temp_sock.connect((self.server_ip, p))
                    temp_sock.settimeout(None)
                    self.sock = temp_sock
                    print(f"[Client] 找到 Server 於 Port {p}")
                    return
                except (socket.timeout, ConnectionRefusedError, OSError):
                    temp_sock.close()
            time.sleep(1)
            print("[Client] 等待 Server 啟動中...", end="\r")
        raise ConnectionError("連線逾時，找不到 Server")

    def on_gui_exit(self):
        self.running = False
        if self.sock: self.sock.close()

    def listen_network(self):
        while self.running:
            try:
                data = recv_json(self.sock)
                if not data: break
                
                dtype = data.get("type")
                
                if dtype == "INIT":
                    self.gui.values = data["values"]
                    self.gui.states = ["revealed"] * len(self.gui.values)
                    self.update_gui_board(f"預覽時間！ ({data['preview_time']}秒)")
                    
                elif dtype == "HIDE_ALL":
                    self.gui.states = ["hidden"] * len(self.gui.values)
                    self.update_gui_board("遊戲開始")

                elif dtype == "REVEAL":
                    idx = data["index"]
                    val = data["value"]
                    self.gui.values[idx] = val 
                    self.gui.states[idx] = "revealed"
                    self.update_gui_board()

                elif dtype == "HIDE":
                    for idx in data["indices"]:
                        self.gui.states[idx] = "hidden"
                    self.update_gui_board()

                elif dtype == "REMOVE":
                    for idx in data["indices"]:
                        self.gui.states[idx] = "removed"
                    self.update_gui_board()

                elif dtype == "UPDATE_UI":
                    self.gui.scores = data["scores"]
                    self.gui.your_turn = (data["turn"] == self.user_id)
                    self.update_gui_board(data.get("message"))

                elif dtype == "TERMINATE":
                    self.gui_event_queue.put({"type": "terminate", "reason": data.get("reason")})
                elif dtype == "GAME_OVER":
                     self.gui_event_queue.put({"type": "game_over", "summary": {"winner": data["winner"]}})

            except Exception:
                break

    def listen_input(self):
        while self.running:
            try:
                char_input = self.gui_input_queue.get(timeout=0.1)
                if char_input == INTERRUPT_TOKEN:
                    self.running = False
                    break
                
                idx = ord(char_input) - ord('a')
                send_json(self.sock, {"type": "INPUT", "cmd": "CLICK", "index": idx})
            except queue.Empty:
                continue
            except Exception:
                break

    def update_gui_board(self, message=None):
        evt = {
            "type": "board",
            "values": self.gui.values,
            "states": self.gui.states,
            "scores": self.gui.scores,
            "your_turn": self.gui.your_turn,
            "message": message or self.gui.message
        }
        self.gui_event_queue.put(evt)

def main():
    parser = argparse.ArgumentParser(description="Memory Matching Game")
    parser.add_argument("role", choices=["a", "b"], help="Role: a=Host, b=Client", nargs="?")
    parser.add_argument("--public-host", default="127.0.0.1", help="Host IP")
    parser.add_argument("--peer-host", help="Target Host IP")
    parser.add_argument("--port", type=int, default=20001, help="Base Game Port")
    parser.add_argument("--user-id", type=int, default=0)

    args, _ = parser.parse_known_args()
    if not args.role: args.role = "b"

    if args.role == "a":
        print(f"[Launcher] 啟動 Host (Server + Player 1) Base Port {args.port}...")
        server = GameServer(args.port)
        threading.Thread(target=server.start, daemon=True).start()
        time.sleep(0.5)
        client = GameClient("127.0.0.1", server.port, user_id=1, scan=False)
        client.start()

    elif args.role == "b":
        target_ip = args.peer_host if args.peer_host else args.public_host
        print(f"[Launcher] 啟動 Guest (Player 2) 連線至 {target_ip} (Base {args.port})...")
        client = GameClient(target_ip, args.port, user_id=2, scan=True)
        client.start()

if __name__ == "__main__":
    main()