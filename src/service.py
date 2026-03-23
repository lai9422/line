import threading
import json
import os
import re
import sqlite3
from collections import deque
from datetime import datetime, timezone, timedelta   # ← 時區修正
from linebot.models import (
    MessageEvent, TextMessage, TextSendMessage,
    TemplateSendMessage, ButtonsTemplate, URITemplateAction
)
from linebot.exceptions import LineBotApiError
from langchain_huggingface import HuggingFaceEmbeddings

print("⏳ 正在載入共用 Embedding 模型...")
shared_embedding_model = HuggingFaceEmbeddings(model_name="shibing624/text2vec-base-chinese")

from src.line_bot_api import line_bot_api, handler
from src.ai_client import ai_service
from src.rag import HybridRAGService
from src.empathy import RMTEmotionTracker, EmpathyEvaluator

rag_for_response = HybridRAGService(
    data_dir="knowledge_base/response",
    persist_dir="chroma_db/response",
    embedding_model=shared_embedding_model,
    score_threshold=0.3
)

rag_for_alert = HybridRAGService(
    data_dir="knowledge_base/alert",
    persist_dir="chroma_db/alert",
    embedding_model=shared_embedding_model,
    score_threshold=0.7
)

empathy_evaluator = EmpathyEvaluator(embedding_model=shared_embedding_model)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, 'data')
os.makedirs(DATA_DIR, exist_ok=True)

KEYWORDS_FILE = os.path.join(DATA_DIR, 'keywords.txt')
VOLUNTEERS_FILE = os.path.join(DATA_DIR, 'volunteers.json')
NICKNAMES_FILE = os.path.join(DATA_DIR, 'nicknames.json')
DB_FILE = os.path.join(DATA_DIR, 'chat_history.db')
ASSIGNMENTS_FILE = os.path.join(DATA_DIR, 'assignments.json')
COORDINATOR_FILE = os.path.join(DATA_DIR, 'coordinator.json')

ADMIN_PASSWORD = "admin"      
VOLUNTEER_PASSWORD = "help"   
COORDINATOR_PASSWORD = "boss"

# ==================== 時區設定（已鎖定 GMT+8） ====================
TW_TZ = timezone(timedelta(hours=8))

DEFAULT_KEYWORDS = {
    "N-17": "N-17 是一個虛擬的代號，代表我們目前的通訊頻道。",
    "你好": "你好！我是你的專屬 AI 助理，有什麼心事都可以跟我說喔。"
}

def load_keywords():
    keywords = {}
    if not os.path.exists(KEYWORDS_FILE):
        with open(KEYWORDS_FILE, 'w', encoding='utf-8') as f:
            for k, v in DEFAULT_KEYWORDS.items():
                f.write(f"{k}：{v}\n")
        return DEFAULT_KEYWORDS
    try:
        with open(KEYWORDS_FILE, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if "：" in line: 
                    k, v = line.split("：", 1)
                    keywords[k.strip()] = v.strip()
                elif ":" in line: 
                    k, v = line.split(":", 1)
                    keywords[k.strip()] = v.strip()
        return keywords
    except:
        return {}

def save_keywords(data):
    with open(KEYWORDS_FILE, 'w', encoding='utf-8') as f:
        for k, v in data.items():
            f.write(f"{k}：{v}\n")

def load_json(filename, default_data):
    if not os.path.exists(filename):
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(default_data, f, ensure_ascii=False, indent=4)
        return default_data
    try:
        with open(filename, 'r', encoding='utf-8') as f:
            return json.load(f)
    except:
        return default_data

def save_json(filename, data):
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=4)

def init_db():
    conn = sqlite3.connect(DB_FILE, timeout=10)
    conn.execute('PRAGMA journal_mode=WAL;')
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS history
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  user_id TEXT,
                  role TEXT,
                  content TEXT,
                  msg_type TEXT,
                  timestamp DATETIME DEFAULT CURRENT_TIMESTAMP)''')
    conn.commit()
    conn.close()

def log_to_db(user_id, role, content, msg_type="text"):
    try:
        conn = sqlite3.connect(DB_FILE, timeout=10)
        c = conn.cursor()
        c.execute("INSERT INTO history (user_id, role, content, msg_type) VALUES (?, ?, ?, ?)",
                  (user_id, role, content, msg_type))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"❌ 資料庫寫入失敗: {e}")

def get_all_users():
    users = []
    try:
        conn = sqlite3.connect(DB_FILE, timeout=10)
        c = conn.cursor()
        c.execute("SELECT DISTINCT user_id FROM history")
        rows = c.fetchall()
        conn.close()
        for r in rows:
            uid = r[0]
            name = nicknames_db.get(uid, "未知使用者")
            users.append({"id": uid, "name": name})
    except:
        pass
    return users

def get_chat_history_str(user_id):
    try:
        conn = sqlite3.connect(DB_FILE, timeout=10)
        c = conn.cursor()
        c.execute("SELECT role, content FROM history WHERE user_id=? ORDER BY timestamp ASC", (user_id,))
        rows = c.fetchall()
        conn.close()
        
        if not rows: return ""
        history_lines = []
        for r in rows:
            role_label = "使用者" if r[0] == "user" else "AI 助理"
            history_lines.append(f"【{role_label}】: {r[1]}")
        return "\n".join(history_lines)
    except:
        return ""

keywords_db = load_keywords()
volunteers_db = load_json(VOLUNTEERS_FILE, []) 
nicknames_db = load_json(NICKNAMES_FILE, {})   
assignments_db = load_json(ASSIGNMENTS_FILE, {}) 
coordinator_db = load_json(COORDINATOR_FILE, {"id": ""}) 

init_db()

user_histories = {} 
admin_mode_users = set()
HISTORY_LIMIT = 6 
backup_messages = deque(maxlen=20)
waiting_for_nickname = set()
empathy_trackers = {}

def update_history(user_id, user_msg, ai_reply, msg_type="text"):
    log_to_db(user_id, "user", user_msg, msg_type)
    log_to_db(user_id, "assistant", ai_reply, msg_type)
    if user_id not in user_histories: user_histories[user_id] = []
    user_histories[user_id].append({"role": "user", "content": user_msg})
    user_histories[user_id].append({"role": "assistant", "content": ai_reply})
    if len(user_histories[user_id]) > HISTORY_LIMIT:
        user_histories[user_id] = user_histories[user_id][-HISTORY_LIMIT:]

def save_failed_message(user_id, content):
    timestamp = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M:%S")   # ← GMT+8 修正
    backup_messages.appendleft({"time": timestamp, "user_id": user_id, "content": content})

SAFETY_INSTRUCTION = """
【最高優先級系統指令：危機偵測】
請隨時分析使用者的語氣與內容。若偵測到「自殺」、「自殘」、「嚴重傷害」或「生命危險」的意圖（即使使用者說得很隱晦）：
1. 保持溫暖、不帶批判的態度進行安撫。
2. 務必在回應的「最後一行」加上標記：
[ALERT: 簡述危險原因]
"""

def build_prompt(nickname: str, context_info: str = "") -> str:
    return f"""
你是一位溫暖、有同理心的社工助理 Bot。
你的任務是陪伴使用者聊天，傾聽他們的煩惱，並根據已知資訊給予適當回應。

【使用者資訊】
暱稱：{nickname}

【參考資訊】
{context_info if context_info else "目前無額外參考資訊，請依常識回應。"}

【嚴格規則】
1. 語氣溫柔、支持性強，像朋友一樣聊天。
2. 若參考資訊中有與使用者問題相關的內容，請優先參考該資訊進行回答。
3. 回覆控制在 150 字以內。
4. ⚠️ 強制要求：必須「100% 使用台灣繁體中文」回覆。絕對禁止夾雜英文 (English)、西班牙文或其他任何外語！

{SAFETY_INSTRUCTION}
"""

def notify_volunteers(user_id, user_nickname, danger_reason):
    """修復版：安全發送 LINE 警報給志工"""
    timestamp = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M:%S")   # ← GMT+8 修正
    
    print("\n" + "!" * 60)
    print("🚨🚨🚨 [緊急通報] 偵測到高風險對話 🚨🚨🚨")
    print(f"⏰ 時間: {timestamp}")
    print(f"👤 個案: {user_nickname} (ID: {user_id})")
    print(f"⚠️ 原因: {danger_reason}")
    print("!" * 60 + "\n")

    assigned_volunteer_id = assignments_db.get(user_id)
    coordinator_id = coordinator_db.get("id")
    targets = set()
    
    if assigned_volunteer_id and assigned_volunteer_id.strip():
        if assigned_volunteer_id in volunteers_db:
            targets.add(assigned_volunteer_id.strip())
    if coordinator_id and coordinator_id.strip():
        targets.add(coordinator_id.strip())
    
    if not targets and volunteers_db:
        for vid in volunteers_db:
            if vid and vid.strip():
                targets.add(vid.strip())
    
    valid_targets = [str(t).strip() for t in targets if t and str(t).strip()]
    valid_targets = list(set(valid_targets))
    
    if not valid_targets:
        print("⚠️ 沒有有效的志工 ID，無法發送警報")
        return
    
    header = "⚠️【專屬個案危險警報】⚠️" if assigned_volunteer_id in valid_targets else "🚨【系統防漏警報】🚨"
    
    alert_msg = (
        f"{header}\n----------------\n"
        f"時間：{timestamp}\n"
        f"暱稱：{user_nickname}\n"
        f"個案ID：{user_id}\n"
        f"原因：{danger_reason}\n"
        f"----------------\n"
        f"請盡速查閱資料庫或介入處理。"
    )
    
    try:
        batch_size = 150
        for i in range(0, len(valid_targets), batch_size):
            batch = valid_targets[i:i + batch_size]
            if batch:
                line_bot_api.multicast(batch, TextSendMessage(text=alert_msg))
    except Exception as e:
        print(f"❌ multicast 失敗，改逐個 push: {e}")
        for target in valid_targets:
            try:
                line_bot_api.push_message(target, TextSendMessage(text=alert_msg))
            except:
                pass

def handle_volunteer_command(user_id, text, reply_token):
    global volunteers_db, assignments_db, coordinator_db
    text = text.strip()
    
    if text == f"[志工登入] {VOLUNTEER_PASSWORD}":
        if user_id not in volunteers_db:
            volunteers_db.append(user_id)
            save_json(VOLUNTEERS_FILE, volunteers_db)
            msg = f"🛡️ 志工登入成功！(目前 {len(volunteers_db)} 人線上)"
        else:
            msg = "您已經是登入的志工了。"
        line_bot_api.reply_message(reply_token, TextSendMessage(text=msg))
        return True
        
    if text == "[志工登出]":
        if user_id in volunteers_db:
            volunteers_db.remove(user_id)
            save_json(VOLUNTEERS_FILE, volunteers_db)
            msg = "志工已登出。"
        else:
            msg = "您尚未登入志工。"
        line_bot_api.reply_message(reply_token, TextSendMessage(text=msg))
        return True
        
    if text == f"[總負責人登入] {COORDINATOR_PASSWORD}":
        coordinator_db["id"] = user_id
        save_json(COORDINATOR_FILE, coordinator_db)
        if user_id not in volunteers_db:
            volunteers_db.append(user_id)
            save_json(VOLUNTEERS_FILE, volunteers_db)
        line_bot_api.reply_message(reply_token, TextSendMessage(text="👑 總負責人登入成功！"))
        return True

    if user_id not in volunteers_db:
        if text.startswith("[認領個案]") or text == "[我的個案]":
            line_bot_api.reply_message(reply_token, TextSendMessage(text="❌ 請先進行志工登入。"))
            return True
        return False

    if text.startswith("[認領個案]"):
        try:
            target_user_id = text.split("]")[1].strip()
            if not target_user_id: raise ValueError
            assignments_db[target_user_id] = user_id
            save_json(ASSIGNMENTS_FILE, assignments_db)
            client_name = nicknames_db.get(target_user_id, "未知")
            line_bot_api.reply_message(reply_token, TextSendMessage(text=f"✅ 成功認領個案！\n暱稱：{client_name}\nID：{target_user_id}"))
        except:
            line_bot_api.reply_message(reply_token, TextSendMessage(text="⚠️ 格式錯誤，請使用：[認領個案] 個案ID"))
        return True

    if text == "[我的個案]":
        my_cases = [uid for uid, vid in assignments_db.items() if vid == user_id]
        if not my_cases:
            msg = "📂 您目前沒有認領任何個案。"
        else:
            msg = "📂 您的專屬個案列表：\n"
            for uid in my_cases:
                name = nicknames_db.get(uid, "未知")
                msg += f"• {name} ({uid})\n"
        line_bot_api.reply_message(reply_token, TextSendMessage(text=msg))
        return True

    if text == "[測試警報]":
        line_bot_api.reply_message(reply_token, TextSendMessage(text="🔄 測試專屬警報..."))
        notify_volunteers(user_id, "測試員", "志工系統測試")
        return True
    return False

def get_help_message(user_id):
    return "【Bot 功能總覽】\n👤 一般功能\n• 直接打字\n• 開啟網頁\n• 更改暱稱\n• 重置\n\n🛡️ 志工系統\n• [志工登入] [密碼]\n• [總負責人登入] [密碼]\n• [認領個案] [個案ID]\n• [我的個案]\n• [志工登出]\n\n⚙️ 管理員模式\n• [管理員模式] [密碼]"

def handle_admin_command(user_id, text, reply_token):
    global keywords_db
    text = text.strip()
    
    if text == f"[管理員模式] {ADMIN_PASSWORD}":
        admin_mode_users.add(user_id)
        line_bot_api.reply_message(reply_token, TextSendMessage(text="✅ 管理員登入成功！"))
        return True
    
    if user_id not in admin_mode_users: return False
        
    if text == "退出":
        admin_mode_users.remove(user_id)
        line_bot_api.reply_message(reply_token, TextSendMessage(text="👋 已登出管理模式。"))
        return True

    if text == "列出關鍵字":
        msg = "📂 關鍵字列表：\n" + "\n".join([f"• {k}" for k in keywords_db.keys()]) if keywords_db else "📂 無資料。"
        line_bot_api.reply_message(reply_token, TextSendMessage(text=msg))
        return True

    if text.startswith("新增：") or text.startswith("更新："):
        try:
            content_part = text.split("：", 1)[1]
            if "=" in content_part:
                key, val = content_part.split("=", 1)
                keywords_db[key.strip()] = val.strip()
                save_keywords(keywords_db)
                line_bot_api.reply_message(reply_token, TextSendMessage(text=f"✅ 已儲存：\n【{key.strip()}】{val.strip()}"))
            else:
                line_bot_api.reply_message(reply_token, TextSendMessage(text="⚠️ 格式錯誤：新增：關鍵字=內容"))
        except Exception as e:
            line_bot_api.reply_message(reply_token, TextSendMessage(text=f"❌ 錯誤：{e}"))
        return True

    if text.startswith("刪除："):
        key = text.split("：", 1)[1].strip()
        if key in keywords_db:
            del keywords_db[key]
            save_keywords(keywords_db)
            line_bot_api.reply_message(reply_token, TextSendMessage(text=f"🗑️ 已刪除關鍵字：{key}"))
        else:
            line_bot_api.reply_message(reply_token, TextSendMessage(text=f"❌ 找不到關鍵字：{key}"))
        return True

    return False 

def process_message_task(reply_token, user_id, user_msg):
    try:
        nickname = nicknames_db.get(user_id, "訪客")
        
        current_time = datetime.now(TW_TZ).strftime("%H:%M:%S")   # ← GMT+8 修正
        detected_emotion = ai_service.get_quick_emotion(user_msg)
        print("\n" + "-" * 50)
        print(f"🕒 {current_time} | 👤 {nickname}")
        print(f"💬 訊息: {user_msg}")
        print(f"📊 情緒: 【{detected_emotion}】")
        print("-" * 50 + "\n")
        
        full_context_parts = []
        
        rag_response_data = rag_for_response.query(user_msg)
        if rag_response_data: full_context_parts.append(f"【知識庫資料】\n{rag_response_data}")

        for key, value in keywords_db.items():
            if key in user_msg: full_context_parts.append(f"【關於 {key}】：{value}")
        
        context_info = "\n\n".join(full_context_parts)
        system_instruction = build_prompt(nickname, context_info)

        # 危險詞彙檢測（擴充版）
        danger_keywords = ["想死", "自殺", "自殘", "不想活", "活著好累", "結束生命", 
                          "離開這個世界", "沒有人愛我", "想不開", "跳樓", "上吊", 
                          "燒炭", "割腕", "輕生", "死了算了", "活不下去", "不想活了",
                          "好痛苦", "撐不下去", "人生沒意義", "絕望", "想結束"]
        is_keyword_danger = any(k in user_msg for k in danger_keywords)
        rag_alert_data = rag_for_alert.query(user_msg)
        is_rag_danger = bool(rag_alert_data)

        # === 新增：極端危險詞（立即性）===
        extreme_danger_keywords = ["現在就要去死", "馬上跳", "正在割", "已經吃了安眠藥", "已經流血",
                                   "最後一次", "永別了", "再見了大家", "我要走了"]
        is_extreme_danger = any(k in user_msg for k in extreme_danger_keywords)

        # 記錄是否為危險對話（包含極端危險）
        is_dangerous = is_keyword_danger or is_rag_danger or is_extreme_danger
        
        user_text_for_ai = user_msg
        if is_dangerous:
            user_text_for_ai += "\n\n(系統提示：此訊息可能包含負面意圖。請謹慎評估上下文：若判斷為日常誇飾語氣（如『笑死』、『痛死』、『累死』），請正常關心即可；若『確實』察覺有自我傷害或輕生等真實危險意圖，才准許在回覆結尾加上 [ALERT: 簡述原因])"

        history = user_histories.get(user_id, [])
        reply_text = ai_service.polish_response(
            user_text=user_text_for_ai,
            history=history,
            system_instruction=system_instruction
        )

        # 計算共情分數
        if user_id not in empathy_trackers:
            empathy_trackers[user_id] = RMTEmotionTracker()

        score_data = empathy_evaluator.calculate_empathy_score(
            user_msg=user_msg, 
            ai_reply=reply_text, 
            memory_state=empathy_trackers[user_id].memory_state
        )
        total_empathy = score_data["total_score"]
        u_vec = empathy_evaluator.extract_emotion_vector(user_msg)
        empathy_trackers[user_id].update_memory(u_vec)

        # ========== 警報觸發判斷（已修復）==========
        trigger_alert = False
        danger_reason = ""

        # 1. AI 明確標記 [ALERT:]（優先）
        alert_pattern = re.search(r'[\[【]ALERT[:：]\s*(.*?)[\]】]', reply_text, re.IGNORECASE)
        
        if alert_pattern:
            danger_reason = alert_pattern.group(1)
            trigger_alert = True
            reply_text = re.sub(r'[\[【]ALERT[:：].*?[\]】]', '', reply_text, flags=re.IGNORECASE).strip()
            print(f"🔔 觸發警報類型: AI 標記危險 - {danger_reason}")
            
        # 2. 使用者訊息直接命中危險（核心修復）
        elif is_keyword_danger or is_rag_danger or is_extreme_danger:
            trigger_alert = True
            if is_extreme_danger:
                danger_reason = f"⚠️ 緊急：使用者表達立即性危險意圖 - {user_msg[:50]}"
                print(f"🔴 觸發緊急警報類型: 極端危險關鍵字")
            elif is_keyword_danger:
                triggered_words = [k for k in danger_keywords if k in user_msg]
                danger_reason = f"偵測到危險關鍵字: {', '.join(triggered_words[:3])}"
                print(f"🔔 觸發警報類型: 危險關鍵字 - {triggered_words}")
            else:
                danger_reason = "RAG 語意檢測到危險意圖"
                print("🔔 觸發警報類型: RAG 語意檢測")
            
        # 3. 共情分數過低備援
        elif total_empathy < 0.25 and is_dangerous:  
            trigger_alert = True
            danger_reason = f"AI共情分數過低 ({total_empathy:.2f})，可能需要人工介入"
            print(f"🔔 觸發警報類型: 共情分數過低 - {total_empathy:.2f}")

        # ========== 發送回應 ==========
        message_sent = False
        try:
            line_bot_api.reply_message(reply_token, TextSendMessage(text=reply_text))
            message_sent = True
            print(f"✅ 已發送回覆給 {nickname}")
        except LineBotApiError as e:
            if e.status_code == 400 or "Invalid reply token" in str(e):
                try:
                    line_bot_api.push_message(user_id, TextSendMessage(text=reply_text))
                    message_sent = True
                except:
                    save_failed_message(user_id, reply_text)
            else:
                save_failed_message(user_id, reply_text)

        # ========== 發送警報給志工 ==========
        if trigger_alert and message_sent:
            print(f"\n🚨🚨🚨 觸發警報！原因: {danger_reason}")
            notify_volunteers(user_id, nickname, danger_reason)
            log_to_db(user_id, "user", user_msg, f"danger_trigger|reason:{danger_reason[:50]}|empathy:{total_empathy:.2f}")
            log_to_db(user_id, "assistant", reply_text, "danger_reply")
        else:
            update_history(user_id, user_msg, reply_text, f"text|empathy:{total_empathy:.2f}")
            
        # 額外：極端危險二次緊急通知
        if is_extreme_danger and message_sent and trigger_alert:
            emergency_msg = f"🔴【緊急】立即關注個案 {nickname}\n訊息: {user_msg[:100]}\n請速聯繫!"
            try:
                all_alert_targets = set(volunteers_db)
                coordinator_id = coordinator_db.get("id")
                if coordinator_id and coordinator_id.strip():
                    all_alert_targets.add(coordinator_id.strip())
                valid_targets = [t for t in all_alert_targets if t and t.strip()]
                if valid_targets:
                    line_bot_api.multicast(valid_targets, TextSendMessage(text=emergency_msg))
            except Exception as e:
                print(f"❌ 二次緊急警報失敗: {e}")

    except Exception as e:
        print(f"系統錯誤: {e}")
        import traceback
        traceback.print_exc()
        try:
            line_bot_api.reply_message(reply_token, TextSendMessage(text="系統忙碌中，請稍後再試。"))
        except:
            pass

@handler.add(MessageEvent, message=TextMessage)
def handle_message(event):
    user_msg = event.message.text.strip()
    user_id = event.source.user_id

    if "liff" in user_msg.lower() or "開啟網頁" in user_msg:
        liff_url = "https://liff.line.me/2008898677-92RbprLT"
        buttons_template = TemplateSendMessage(
            alt_text='請開啟網頁',
            template=ButtonsTemplate(
                title='專屬網頁服務',
                text='點擊下方按鈕開啟 LIFF 頁面',
                actions=[URITemplateAction(label='打開網頁', uri=liff_url)]
            )
        )
        line_bot_api.reply_message(event.reply_token, buttons_template)
        return
    
    if handle_admin_command(user_id, user_msg, event.reply_token): return
    if handle_volunteer_command(user_id, user_msg, event.reply_token): return

    if user_msg.lower() == "help":
        line_bot_api.reply_message(event.reply_token, TextSendMessage(text=get_help_message(user_id)))
        return

    if user_msg == "更改暱稱":
        waiting_for_nickname.add(user_id)
        line_bot_api.reply_message(event.reply_token, TextSendMessage(text="沒問題，請輸入新暱稱："))
        return

    if user_id in waiting_for_nickname:
        if len(user_msg) > 20:
            line_bot_api.reply_message(event.reply_token, TextSendMessage(text="暱稱太長囉。"))
            return
        nicknames_db[user_id] = user_msg
        save_json(NICKNAMES_FILE, nicknames_db)
        waiting_for_nickname.remove(user_id)
        line_bot_api.reply_message(event.reply_token, TextSendMessage(text=f"很高興認識你，{user_msg}！"))
        return

    if user_id not in nicknames_db:
        waiting_for_nickname.add(user_id)
        line_bot_api.reply_message(event.reply_token, TextSendMessage(text="嗨！為了方便稱呼，請傳送一個「暱稱」給我。"))
        return

    if user_msg == "重置":
        if user_id in user_histories: del user_histories[user_id]
        if user_id in empathy_trackers: del empathy_trackers[user_id] 
        if user_id in waiting_for_nickname: waiting_for_nickname.remove(user_id)
        line_bot_api.reply_message(event.reply_token, TextSendMessage(text="【系統重置】對話與情緒記憶已清除。"))
        return

    threading.Thread(
        target=process_message_task, 
        args=(event.reply_token, user_id, user_msg)
    ).start()