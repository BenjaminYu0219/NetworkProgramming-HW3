import socket
import sys
import argparse
import json
import struct
import threading
import time
import queue
import random
import dataclasses
from dataclasses import dataclass, field
from typing import List, Dict, Tuple, Optional

# 嘗試匯入 pygame
try:
    import pygame
except ImportError:
    pygame = None

# ==========================================
# [平台核心區] 通訊協定輔助函式
# ==========================================

def send_json(sock, data):
    """將字典資料轉換為 JSON 並發送 (Header + Body)"""
    try:
        json_data = json.dumps(data).encode('utf-8')
        header = struct.pack('>I', len(json_data))
        sock.sendall(header + json_data)
    except Exception as e:
        print(f"[系統錯誤] 發送失敗: {e}")

def recv_json(sock):
    """接收 JSON 資料 (Header + Body)"""
    try:
        header = _recv_all(sock, 4)
        if not header: return None
        length = struct.unpack('>I', header)[0]
        body = _recv_all(sock, length)
        if not body: return None
        return json.loads(body.decode('utf-8'))
    except Exception:
        return None

def _recv_all(sock, n):
    data = b''
    while len(data) < n:
        packet = sock.recv(n - len(data))
        if not packet: return None
        data += packet
    return data

# ==========================================
# [遊戲邏輯區] Tetris Core Logic
# ==========================================

BOARD_WIDTH = 10
BOARD_HEIGHT = 20
GRAVITY_MS = 700   # 下落速度
SNAPSHOT_MS = 100  # 狀態更新頻率
MATCH_DURATION = 30 # 遊戲時間 30 秒

TETROMINOES = {
    "I": [[(0, 1), (1, 1), (2, 1), (3, 1)], [(2, 0), (2, 1), (2, 2), (2, 3)], [(0, 2), (1, 2), (2, 2), (3, 2)], [(1, 0), (1, 1), (1, 2), (1, 3)]],
    "J": [[(0, 0), (0, 1), (1, 1), (2, 1)], [(1, 0), (2, 0), (1, 1), (1, 2)], [(0, 1), (1, 1), (2, 1), (2, 2)], [(1, 0), (1, 1), (0, 2), (1, 2)]],
    "L": [[(2, 0), (0, 1), (1, 1), (2, 1)], [(1, 0), (1, 1), (1, 2), (2, 2)], [(0, 1), (1, 1), (2, 1), (0, 2)], [(0, 0), (1, 0), (1, 1), (1, 2)]],
    "O": [[(1, 0), (2, 0), (1, 1), (2, 1)]] * 4,
    "S": [[(1, 0), (2, 0), (0, 1), (1, 1)], [(1, 0), (1, 1), (2, 1), (2, 2)], [(1, 1), (2, 1), (0, 2), (1, 2)], [(0, 0), (0, 1), (1, 1), (1, 2)]],
    "T": [[(1, 0), (0, 1), (1, 1), (2, 1)], [(1, 0), (1, 1), (2, 1), (1, 2)], [(0, 1), (1, 1), (2, 1), (1, 2)], [(1, 0), (0, 1), (1, 1), (1, 2)]],
    "Z": [[(0, 0), (1, 0), (1, 1), (2, 1)], [(2, 0), (1, 1), (2, 1), (1, 2)], [(0, 1), (1, 1), (1, 2), (2, 2)], [(1, 0), (0, 1), (1, 1), (0, 2)]],
}

SCORE_TABLE = {0: 0, 1: 100, 2: 300, 3: 500, 4: 800}
CELL_COLORS = {
    ".": (30, 30, 30), "I": (0, 255, 255), "J": (0, 0, 255), "L": (255, 165, 0),
    "O": (255, 255, 0), "S": (0, 255, 0), "T": (160, 32, 240), "Z": (255, 0, 0),
}

@dataclass
class PieceState:
    shape: str
    x: int
    y: int
    rotation: int = 0

@dataclass
class PlayerState:
    user_id: int
    seat: str
    board: List[List[str]] = field(default_factory=lambda: [["." for _ in range(BOARD_WIDTH)] for _ in range(BOARD_HEIGHT)])
    active: Optional[PieceState] = None
    next_queue: List[str] = field(default_factory=list)
    hold: Optional[str] = None
    hold_locked: bool = False
    score: int = 0
    lines: int = 0
    alive: bool = True

class BagGenerator:
    def __init__(self, seed: int):
        self.random = random.Random(seed)
        self._bag = []
    def next(self) -> str:
        if not self._bag:
            self._bag = list(TETROMINOES.keys())
            self.random.shuffle(self._bag)
        return self._bag.pop()

class GameState:
    def __init__(self, seed: int):
        self.generator = BagGenerator(seed)
        self.players = {
            1: PlayerState(user_id=1, seat="P1"),
            2: PlayerState(user_id=2, seat="P2")
        }
        for p in self.players.values():
            p.next_queue = [self.generator.next() for _ in range(5)]
        self.ticks = 0

    def step_gravity(self):
        for p in self.players.values():
            if not p.alive: continue
            if not p.active:
                self._spawn(p)
                continue
            if self._can_move(p, 0, 1):
                p.active.y += 1
            else:
                self._lock(p)
        self.ticks += 1

    def apply_action(self, user_id: int, action: str):
        p = self.players.get(user_id)
        if not p or not p.alive: return
        
        if action == "LEFT": self._move(p, -1, 0)
        elif action == "RIGHT": self._move(p, 1, 0)
        elif action == "SOFT_DROP": self._soft_drop(p)
        elif action == "HARD_DROP": self._hard_drop(p)
        elif action == "ROTATE_CW": self._rotate(p, 1)
        elif action == "ROTATE_CCW": self._rotate(p, -1)
        elif action == "HOLD": self._hold(p)

    def _spawn(self, p: PlayerState):
        p.active = PieceState(p.next_queue.pop(0), x=3, y=0)
        p.next_queue.append(self.generator.next())
        p.hold_locked = False
        if self._collides(p): 
            p.alive = False

    def _lock(self, p: PlayerState):
        if not p.active: return
        for x, y in self._abs_cells(p):
            if 0 <= y < BOARD_HEIGHT: p.board[y][x] = p.active.shape
        cleared = self._clear_lines(p)
        p.lines += cleared
        p.score += SCORE_TABLE.get(cleared, 0)
        p.active = None
        if p.alive: self._spawn(p)

    def _clear_lines(self, p: PlayerState) -> int:
        new_board = [row for row in p.board if "." in row]
        cleared = BOARD_HEIGHT - len(new_board)
        p.board = [["."]*BOARD_WIDTH for _ in range(cleared)] + new_board
        return cleared

    def _move(self, p, dx, dy):
        if p.active and self._can_move(p, dx, dy):
            p.active.x += dx; p.active.y += dy

    def _soft_drop(self, p):
        if self._can_move(p, 0, 1):
            p.active.y += 1; p.score += 1
        else: self._lock(p)

    def _hard_drop(self, p):
        if not p.active: return
        while self._can_move(p, 0, 1):
            p.active.y += 1; p.score += 2
        self._lock(p)

    def _rotate(self, p, d):
        if not p.active: return
        new_r = (p.active.rotation + d) % 4
        if self._can_move(p, 0, 0, new_r): p.active.rotation = new_r

    def _hold(self, p):
        if p.hold_locked or not p.active: return
        p.hold_locked = True
        shape = p.active.shape
        if not p.hold:
            p.hold = shape
            p.active = None
            self._spawn(p)
        else:
            p.active = PieceState(p.hold, 3, 0)
            p.hold = shape
    
    def _abs_cells(self, p, rot=None):
        if not p.active: return []
        r = rot if rot is not None else p.active.rotation
        return [(p.active.x + dx, p.active.y + dy) for dx, dy in TETROMINOES[p.active.shape][r]]

    def _can_move(self, p, dx, dy, rot=None):
        if not p.active: return False
        for x, y in self._abs_cells(p, rot):
            nx, ny = x+dx, y+dy
            if not (0 <= nx < BOARD_WIDTH and 0 <= ny < BOARD_HEIGHT): return False
            if p.board[ny][nx] != ".": return False
        return True

    def _collides(self, p):
        return not self._can_move(p, 0, 0)

    def to_snapshot(self):
        pl_data = []
        for p in self.players.values():
            act = None
            if p.active:
                act = {"shape": p.active.shape, "x": p.active.x, "y": p.active.y, "rot": p.active.rotation}
            pl_data.append({
                "user_id": p.user_id, "seat": p.seat,
                "board": ["".join(row) for row in p.board],
                "active": act, "next": p.next_queue[:5],
                "hold": p.hold, "score": p.score, "lines": p.lines, "alive": p.alive
            })
        return {"players": pl_data}

# ==========================================
# [伺服器端] GameServer
# ==========================================

class GameServer:
    def __init__(self, base_port, port_range=20):
        self.base_port = base_port
        self.port_range = port_range
        self.port = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.running = False
        
        self.state = GameState(int(time.time()))
        self.clients = {} 
        self.lock = threading.Lock() 

        self._bind_available_port()

    def _bind_available_port(self):
        """嘗試綁定範圍內的任意 Port"""
        for p in range(self.base_port, self.base_port + self.port_range):
            try:
                self.sock.bind(('0.0.0.0', p))
                self.port = p
                print(f"[Server] Successfully bound to port {self.port}")
                return
            except OSError:
                continue
        raise RuntimeError(f"[Server] Cannot find available port in range {self.base_port}-{self.base_port+self.port_range}")

    def start(self):
        try:
            self.sock.listen(5)
            print(f"[Server] Listening on {self.port}...")
            self.running = True

            threading.Thread(target=self.game_loop, daemon=True).start()

            while self.running:
                try:
                    client_sock, addr = self.sock.accept()
                    # [關鍵修正] 不再依照連線順序分配 ID，而是交給執行緒去進行 Handshake
                    threading.Thread(target=self.accept_client, args=(client_sock, addr), daemon=True).start()
                except OSError:
                    break
        except Exception as e:
            print(f"[Server] Error: {e}")
        finally:
            try:
                self.sock.close()
            except: pass

    def accept_client(self, sock, addr):
        """[關鍵修正] 先進行握手，確認 user_id 後再註冊"""
        try:
            # 1. 讀取第一個封包 (HELLO)
            data = recv_json(sock)
            if not data or data.get("type") != "HELLO":
                print(f"[Server] Invalid handshake from {addr}")
                sock.close()
                return

            user_id = data.get("user_id")
            print(f"[Server] Player {user_id} identified via Handshake from {addr}")

            # 2. 註冊到 clients 字典
            with self.lock:
                # 這裡簡單處理：如果有人佔用了該 ID，就踢掉舊的 (或拒絕新的)
                # 為了 Demo 順暢，我們覆蓋舊的
                if user_id in self.clients:
                    print(f"[Server] Warning: Player {user_id} reconnected, overwriting old connection.")
                    try:
                        self.clients[user_id].close()
                    except: pass
                
                self.clients[user_id] = sock

            # 3. 進入該玩家的輸入迴圈
            self.client_input_loop(sock, user_id)

        except Exception as e:
            print(f"[Server] Handshake error with {addr}: {e}")
            sock.close()

    def client_input_loop(self, sock, user_id):
        """處理單一玩家的輸入"""
        try:
            while self.running:
                data = recv_json(sock)
                if not data: break
                
                dtype = data.get("type")
                if dtype == "INPUT":
                    with self.lock:
                        # 確保輸入是套用在正確的 user_id 上
                        self.state.apply_action(user_id, data.get("action"))
        except Exception:
            pass
        finally:
            print(f"[Server] Player {user_id} disconnected")
            with self.lock:
                if self.clients.get(user_id) == sock:
                    del self.clients[user_id]
            sock.close()

    def game_loop(self):
        start_time = time.time()
        last_gravity = time.time()
        last_snap = time.time()
        
        while self.running:
            now = time.time()
            elapsed = int(now - start_time)
            remaining = max(0, MATCH_DURATION - elapsed)

            game_ended = False
            winner_id = 0 

            # A. 時間到
            if remaining == 0:
                game_ended = True
                s1 = self.state.players[1].score
                s2 = self.state.players[2].score
                if s1 > s2: winner_id = 1
                elif s2 > s1: winner_id = 2

            # B. 有人死亡
            if not game_ended:
                dead_ids = [uid for uid, p in self.state.players.items() if not p.alive]
                if dead_ids:
                    game_ended = True
                    if 1 in dead_ids and 2 in dead_ids:
                        s1 = self.state.players[1].score
                        s2 = self.state.players[2].score
                        if s1 > s2: winner_id = 1
                        elif s2 > s1: winner_id = 2
                    elif 1 in dead_ids:
                        winner_id = 2 
                    else:
                        winner_id = 1 

            if game_ended:
                print(f"[Server] Game Over! Winner: {winner_id}")
                self.broadcast({
                    "type": "GAME_OVER",
                    "winner": winner_id,
                    "scores": {1: self.state.players[1].score, 2: self.state.players[2].score}
                })
                
                print("[Server] Closing listener socket immediately.")
                try:
                    self.sock.close()
                except: pass

                time.sleep(6)
                self.running = False
                break

            # 重力
            if now - last_gravity > (GRAVITY_MS / 1000):
                with self.lock:
                    self.state.step_gravity()
                last_gravity = now
            
            # 廣播
            if now - last_snap > (SNAPSHOT_MS / 1000):
                with self.lock:
                    snapshot = self.state.to_snapshot()
                snapshot["type"] = "SNAPSHOT"
                snapshot["remaining"] = remaining
                self.broadcast(snapshot)
                last_snap = now
            
            time.sleep(0.05)

    def broadcast(self, data):
        # 需在 lock 外複製，避免 iterate 時被修改
        with self.lock:
            targets = list(self.clients.values())
            
        for sock in targets:
            try:
                send_json(sock, data)
            except:
                pass

# ==========================================
# [客戶端] GameClient (Pygame)
# ==========================================

class GameClient:
    def __init__(self, ip, port, user_id, scan=False):
        if not pygame:
            print("Error: pygame module not found. Please install it.")
            sys.exit(1)
            
        self.server_ip = ip
        self.base_port = port
        self.scan = scan 
        self.user_id = user_id
        self.sock = None
        self.running = False
        
        self.local_state = {}
        self.q = queue.Queue()
        self.game_over = False
        self.winner_id = None
        self.game_over_start_time = None

    def start(self):
        try:
            if self.scan:
                self.connect_with_scan_retry(timeout=60)
            else:
                self.connect_direct(self.base_port)

            self.running = True
            
            # 發送 Hello，告訴 Server 我是誰
            send_json(self.sock, {"type": "HELLO", "user_id": self.user_id})
            
            threading.Thread(target=self.network_loop, daemon=True).start()
            self.pygame_loop()
            
        except Exception as e:
            print(f"[Client] Connection failed: {e}")
        finally:
            if self.sock: self.sock.close()
            self.running = False

    def connect_direct(self, port):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.connect((self.server_ip, port))
        print(f"[Client] Connected to {self.server_ip}:{port}")

    def connect_with_scan_retry(self, range_limit=20, timeout=60):
        start_time = time.time()
        print(f"[Client] Searching for server on {self.server_ip} (Ports {self.base_port}-{self.base_port+range_limit})...")
        
        while time.time() - start_time < timeout:
            for p in range(self.base_port, self.base_port + range_limit):
                try:
                    temp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    temp_sock.settimeout(0.1) 
                    temp_sock.connect((self.server_ip, p))
                    temp_sock.settimeout(None)
                    self.sock = temp_sock
                    print(f"[Client] Found server at port {p}")
                    return
                except (socket.timeout, ConnectionRefusedError, OSError):
                    temp_sock.close()
                    continue
            
            time.sleep(1)
            print("[Client] Server not ready yet, retrying...", end="\r")

        raise ConnectionError("Timed out waiting for server.")

    def network_loop(self):
        while self.running:
            try:
                data = recv_json(self.sock)
                if not data: break
                
                if data.get("type") == "GAME_OVER":
                    self.game_over = True
                    self.winner_id = data.get("winner")
                    self.game_over_start_time = time.time()
                else:
                    self.q.put(data)
            except:
                break

    def pygame_loop(self):
        pygame.init()
        screen = pygame.display.set_mode((800, 600))
        pygame.display.set_caption(f"Tetris Battle P2P - Player {self.user_id}")
        clock = pygame.time.Clock()
        
        while self.running:
            if self.game_over and self.game_over_start_time:
                if time.time() - self.game_over_start_time > 5:
                    print("Game finished. Returning to terminal.")
                    self.running = False
                    break

            while not self.q.empty():
                msg = self.q.get()
                if msg["type"] == "SNAPSHOT":
                    self.local_state = msg
            
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self.running = False
                elif event.type == pygame.KEYDOWN and not self.game_over:
                    self.handle_input(event.key)
            
            self.render(screen)
            pygame.display.flip()
            clock.tick(60)
            
        pygame.quit()

    def handle_input(self, key):
        action = None
        if key == pygame.K_LEFT: action = "LEFT"
        elif key == pygame.K_RIGHT: action = "RIGHT"
        elif key == pygame.K_UP: action = "ROTATE_CW"
        elif key == pygame.K_z: action = "ROTATE_CCW"
        elif key == pygame.K_DOWN: action = "SOFT_DROP"
        elif key == pygame.K_SPACE: action = "HARD_DROP"
        elif key in (pygame.K_c, pygame.K_LSHIFT): action = "HOLD"
        
        if action:
            send_json(self.sock, {"type": "INPUT", "action": action})

    def render(self, screen):
        screen.fill((20, 20, 20))
        
        if not self.local_state:
            font = pygame.font.SysFont("Arial", 30)
            msg = "Waiting for server..." if not self.scan else "Connecting..."
            txt = font.render(msg, True, (255, 255, 255))
            screen.blit(txt, (250, 280))
            return

        remaining = self.local_state.get("remaining", 0)
        font_time = pygame.font.SysFont("Arial", 40, bold=True)
        time_color = (255, 255, 255) if remaining > 10 else (255, 50, 50)
        time_surf = font_time.render(f"Time: {remaining}", True, time_color)
        screen.blit(time_surf, (350, 10))

        if "players" in self.local_state:
            players = sorted(self.local_state["players"], key=lambda x: x["user_id"])
            for i, p in enumerate(players):
                offset_x = 50 + i * 400
                is_me = (p["user_id"] == self.user_id)
                self._draw_board(screen, offset_x, 50, p, is_me)

        if self.game_over:
            self._draw_game_over(screen)

    def _draw_board(self, screen, ox, oy, p, is_me):
        color = (200, 200, 255) if is_me else (100, 100, 100)
        pygame.draw.rect(screen, color, (ox-2, oy-2, 10*20+4, 20*20+4), 2)
        
        board = p["board"]
        for r, row_str in enumerate(board):
            for c, char in enumerate(row_str):
                if char != ".":
                    color = CELL_COLORS.get(char, (128, 128, 128))
                    pygame.draw.rect(screen, color, (ox + c*20, oy + r*20, 19, 19))
        
        active = p.get("active")
        if active:
            shape = active["shape"]
            rot = active["rot"]
            px, py = active["x"], active["y"]
            cells = TETROMINOES[shape][rot]
            for dx, dy in cells:
                ax, ay = px + dx, py + dy
                if 0 <= ay < BOARD_HEIGHT:
                    color = CELL_COLORS.get(shape, (255, 255, 255))
                    pygame.draw.rect(screen, color, (ox + ax*20, oy + ay*20, 19, 19))

        font = pygame.font.SysFont("Arial", 18)
        info_color = (255, 255, 255)
        screen.blit(font.render(f"P{p['user_id']} ({p['seat']})", True, info_color), (ox, oy - 25))
        screen.blit(font.render(f"Score: {p['score']}", True, info_color), (ox + 210, oy))
        screen.blit(font.render(f"Lines: {p['lines']}", True, info_color), (ox + 210, oy + 25))
        if p.get("hold"):
            screen.blit(font.render(f"Hold: {p['hold']}", True, info_color), (ox + 210, oy + 60))

    def _draw_game_over(self, screen):
        s = pygame.Surface((800, 600))
        s.set_alpha(180)
        s.fill((0, 0, 0))
        screen.blit(s, (0, 0))

        font_big = pygame.font.SysFont("Arial", 60, bold=True)
        font_small = pygame.font.SysFont("Arial", 30)
        
        if self.winner_id == 0:
            msg = "DRAW GAME!"
            color = (255, 255, 255)
        elif self.winner_id == self.user_id:
            msg = "YOU WIN!"
            color = (50, 255, 50)
        else:
            msg = "YOU LOSE..."
            color = (255, 50, 50)
            
        txt_surf = font_big.render(msg, True, color)
        screen.blit(txt_surf, (400 - txt_surf.get_width()//2, 200))

        if self.game_over_start_time:
            elapsed = time.time() - self.game_over_start_time
            left = max(0, 5 - int(elapsed))
            txt_cd = font_small.render(f"Exiting in {left}...", True, (200, 200, 200))
            screen.blit(txt_cd, (400 - txt_cd.get_width()//2, 300))

# ==========================================
# [平台入口區] 程式啟動點
# ==========================================

def main():
    parser = argparse.ArgumentParser(description="Tetris Battle P2P")
    parser.add_argument("role", choices=["a", "b"], help="Role: a=Host, b=Client", nargs="?")
    parser.add_argument("--public-host", default="127.0.0.1", help="Host IP")
    parser.add_argument("--peer-host", help="Target Host IP")
    parser.add_argument("--port", type=int, default=20002, help="Base Game Port")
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