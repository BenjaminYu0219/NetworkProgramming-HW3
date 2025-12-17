import os
import queue
import threading
import sys
from common import INTERRUPT_TOKEN
from memory_game import format_board

class MemoryGameCLI:
    def __init__(
        self,
        role: str,
        username: str,
        event_queue: "queue.Queue",
        input_queue: "queue.Queue",
        interrupt_token: str = INTERRUPT_TOKEN,
        on_exit = None,
    ) -> None:
        self.role = role
        self.username = username
        self.event_queue = event_queue
        self.input_queue = input_queue
        self.interrupt_token = interrupt_token
        self.on_exit_callback = on_exit
        
        self.running = True
        self.values = []
        self.states = []
        self.scores = {}
        self.message = "等待遊戲開始..."
        self.your_turn = False
        self.temp_error = ""

    def clear_screen(self):
        os.system('cls' if os.name == 'nt' else 'clear')

    def render(self):
        self.clear_screen()
        print(f"=== Memory Matching Game - {self.username} ({self.role}) ===")
        
        if self.scores:
            s1 = self.scores.get("A", {})
            s2 = self.scores.get("B", {})
            p1_score = s1.get('score', 0)
            p2_score = s2.get('score', 0)
            print(f"[分數] Player 1: {p1_score} | Player 2: {p2_score}")
        
        print(f"\n[狀態] {self.message}")
        if self.temp_error:
            print(f"!!! {self.temp_error} !!!")
            self.temp_error = "" 

        print("-" * 40)
        
        if self.values:
            print(format_board(self.values, self.states))
        else:
            print("(等待遊戲數據...)")
        
        print("-" * 40)

        if self.your_turn:
            print("\n>> 輪到你了! 請輸入牌的代號 (a-t) [輸入 z 退出]: ", end="", flush=True)
        else:
            print("\n>> 等待對手行動...", end="", flush=True)

    def _trigger_exit(self):
        self.running = False
        try: self.input_queue.put(self.interrupt_token)
        except: pass
        if self.on_exit_callback: self.on_exit_callback()

    def input_loop(self):
        while self.running:
            try:
                user_input = input()
                if not self.running: break

                cmd = user_input.strip().lower()
                
                if cmd == 'z':
                    self._trigger_exit()
                    break
                
                if len(cmd) == 1 and 'a' <= cmd <= 't':
                    idx = ord(cmd) - ord('a')
                    if idx >= len(self.states):
                        self.temp_error = "系統錯誤：索引超出範圍"
                        self.render()
                        continue

                    state = self.states[idx]
                    if state == 'hidden':
                        self.input_queue.put(cmd)
                    elif state == 'revealed':
                        self.temp_error = f"無效選擇: '{cmd}' 已經被翻開了"
                        self.render()
                    elif state == 'removed':
                        self.temp_error = f"無效選擇: '{cmd}' 已經消除 (是空的)"
                        self.render()
                else:
                    self.temp_error = "格式錯誤: 請輸入 a 到 t 之間的單一字母"
                    self.render()
                    
            except EOFError:
                self._trigger_exit()
                break
            except Exception:
                pass

    def run_loop(self):
        input_thread = threading.Thread(target=self.input_loop, daemon=True)
        input_thread.start()

        try:
            while self.running:
                try:
                    event = self.event_queue.get(timeout=0.1)
                    
                    etype = event.get("type")
                    if etype == "board":
                        self.values = event.get("values", [])
                        self.states = event.get("states", [])
                        self.scores = event.get("scores", {})
                        self.message = event.get("message", "")
                        self.your_turn = event.get("your_turn", False)
                        self.render()
                        
                    elif etype == "game_over":
                        summary = event.get("summary", {})
                        winner = summary.get("winner")
                        print(f"\n\n=== 遊戲結束! 贏家: {winner} ===")
                        self.running = False
                        print("按 Enter 離開...")
                        
                    elif etype == "terminate":
                        reason = event.get("reason", "未知原因")
                        print(f"\n\n[系統] 遊戲終止: {reason}")
                        self.running = False
                        
                    elif etype == "info":
                        self.message = event.get("message", "")
                        self.render()

                except queue.Empty:
                    continue
                    
        except KeyboardInterrupt:
            self._trigger_exit()
        finally:
            self.running = False