import os
import shutil
import json

def ask_input(prompt, default_value=None):
    """處理輸入的小工具"""
    if default_value:
        user_input = input(f"{prompt} [{default_value}]: ").strip()
        return user_input if user_input else default_value
    else:
        while True:
            user_input = input(f"{prompt}: ").strip()
            if user_input: return user_input
            print("此欄位為必填！")

def create_game_template():
    print("=== 建立新遊戲專案 ===")
    
    game_dir_name = ask_input("請輸入專案資料夾名稱 (ID, 例如 tetris)")
    
    # 確保模板來源存在
    source_dir = './template'
    if not os.path.exists(source_dir):
        print(f"錯誤: 找不到模板資料夾 '{source_dir}'，請先建立它並放入 main.py")
        return

    target_dir = os.path.join('./games', game_dir_name)
    if os.path.exists(target_dir):
        print(f"錯誤: 資料夾 '{target_dir}' 已存在！")
        return

    print("\n--- 遊戲詳細資訊 (metadata.json) ---")
    game_name = ask_input("遊戲顯示名稱", default_value=game_dir_name)
    version = ask_input("初始版本號", default_value="1.0.0")
    author = ask_input("作者名稱", default_value="Unknown")
    description = ask_input("遊戲簡介", default_value="新遊戲專案")
    game_type = ask_input("遊戲類型 (CLI/GUI)", default_value="CLI")
    min_players = int(ask_input("最少人數", default_value="2"))
    max_players = int(ask_input("最多人數", default_value="2"))

    try:
        # 1. 複製模板 (main.py 等)
        shutil.copytree(source_dir, target_dir)
        
        # 2. 產生 metadata.json
        new_metadata = {
            "game_name": game_name,
            "game_id": game_dir_name,
            "version": version,
            "author": author,
            "description": description,
            "game_type": game_type,
            "min_players": min_players,
            "max_players": max_players,
            "entry_point": "main.py"  # 固定入口點
        }
        
        with open(os.path.join(target_dir, 'metadata.json'), 'w', encoding='utf-8') as f:
            json.dump(new_metadata, f, ensure_ascii=False, indent=4)
            
        print(f"\n[成功] 遊戲已建立於: {target_dir}")
        print("請開啟該目錄下的 main.py 並填入您的遊戲邏輯。")

    except Exception as e:
        print(f"\n[失敗] {e}")
        if os.path.exists(target_dir):
            shutil.rmtree(target_dir)

if __name__ == '__main__':
    if not os.path.exists('./games'): os.makedirs('./games')
    create_game_template()