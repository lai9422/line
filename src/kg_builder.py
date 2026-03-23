import os
import json
import re
import urllib.request
import threading
import networkx as nx
import matplotlib
matplotlib.use('Agg') 
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
from neo4j import GraphDatabase
import sqlite3

from src.ai_client import ai_service 

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, 'data')
STATIC_DIR = os.path.join(BASE_DIR, 'src', 'static')
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(STATIC_DIR, exist_ok=True)

class KnowledgeGraphPipeline:
    def __init__(self):
        self.URI = "neo4j+s://40b06dd4.databases.neo4j.io"
        self.AUTH = ("40b06dd4", "ZbH2pqiaYMVH4v0uTf4RkRl7deDCUNEwCA7u8mIPeag")
        
        self.DB_FILE = os.path.join(DATA_DIR, "chat_history.db")
        self.NICKNAMES_FILE = os.path.join(DATA_DIR, "nicknames.json")
        self.CHECKPOINT_FILE = os.path.join(DATA_DIR, "triplets_checkpoint.json")
        self.PLOT_OUTPUT = os.path.join(STATIC_DIR, "kg_plot.png")
        
        self.CHUNK_SIZE = 400
        self.MAX_TEST_CHUNKS = None
        
        self.is_running = False
        self.status_msg = "系統待命中"
        self.progress = {"current": 0, "total": 0}
        
        # ==================== 【關鍵新增】讓前端能顯示圖片 ====================
        self.plot_paths = {}          # user_id → 圖片路徑
        self.llm_lock = ai_service.llm_lock

    def fetch_chat_histories(self, chunk_size=400, target_user_id=None):
        # （完全不變，保持原樣）
        try:
            with open(self.NICKNAMES_FILE, 'r', encoding='utf-8') as f:
                nicknames = json.load(f)
        except:
            nicknames = {}

        try:
            conn = sqlite3.connect(self.DB_FILE, timeout=10)
            c = conn.cursor()
            if target_user_id:
                c.execute("SELECT user_id, role, content FROM history WHERE user_id=? ORDER BY timestamp ASC", (target_user_id,))
            else:
                c.execute("SELECT user_id, role, content FROM history ORDER BY user_id, timestamp ASC")
            rows = c.fetchall()
            conn.close()
        except Exception as e:
            self.status_msg = f"資料庫讀取失敗: {e}"
            return []

        user_chats = {}
        for uid, role, content in rows:
            if uid not in user_chats:
                user_chats[uid] = []
            role_label = "使用者" if role == "user" else "AI"
            user_chats[uid].append(f"{role_label}: {content}")

        chunks = []
        for uid, msgs in user_chats.items():
            name = nicknames.get(uid, "未知使用者")
            current_chunk = f"【個案暱稱：{name}】\n"
            for msg in msgs:
                if len(current_chunk) + len(msg) < chunk_size:
                    current_chunk += msg + "\n"
                else:
                    chunks.append(current_chunk.strip())
                    current_chunk = f"【個案暱稱：{name}】\n" + msg + "\n"
            if len(current_chunk) > len(f"【個案暱稱：{name}】\n"):
                chunks.append(current_chunk.strip())
        return chunks

    def extract_triplets_with_checkpoint(self, chunks):
        # （完全不變，已有鎖保護）
        llm = ai_service.llm
        if not llm:
            self.status_msg = "❌ AI 模型尚未就緒"
            return []

        all_valid_triplets = []
        self.progress["total"] = len(chunks)

        for i in range(len(chunks)):
            if not self.is_running: break
            self.progress["current"] = i + 1
            self.status_msg = f"💬 正在分析對話紀錄 (區塊 {i+1}/{len(chunks)})"
            chunk = chunks[i]

            manual_prompt = f"""[INST] 你是一個專業的心理輔導與社工分析系統。請閱讀以下個案（使用者）與 AI 助理的對話紀錄，提取出與該個案相關的重要背景、情緒與關係，並轉換為三元組（主語, 關係, 賓語）。

【特別關注指標】：
1. 人際關係、情緒狀態、生活事件。
2. 主語盡量使用暱稱。
3. 嚴格輸出 JSON 二維陣列，無任何其他文字！

【完美範例】：
[["小明", "感到", "非常焦慮"], ["小明", "壓力來源是", "工作"]]

文本內容：
{chunk} [/INST]"""

            try:
                with self.llm_lock:
                    response = llm.create_completion(
                        prompt=manual_prompt, max_tokens=1024, temperature=0.1, stop=["[/INST]"]
                    )
                output_str = response['choices'][0]['text']
                match = re.search(r'\[.*\]', output_str, re.DOTALL)
                if match:
                    triplets = json.loads(match.group(0))
                    valid = [tuple(t) for t in triplets if isinstance(t, list) and len(t) == 3]
                    all_valid_triplets.extend(valid)
            except Exception as e:
                print(f"解析錯誤: {e}")

            with open(self.CHECKPOINT_FILE, "w", encoding="utf-8") as f:
                json.dump({"last_processed_index": i, "triplets": [list(t) for t in set(all_valid_triplets)]}, f, ensure_ascii=False, indent=4)

        return list(set(all_valid_triplets))

    def visualize_knowledge_graph(self, triplets):
        # （完全不變）
        if not triplets: return
        self.status_msg = "🎨 正在產生知識圖譜視覺化圖表..."
        # ...（字型下載、繪圖程式碼完全不變）...
        font_url = "https://github.com/googlefonts/noto-cjk/raw/main/Sans/OTF/TraditionalChinese/NotoSansCJKtc-Regular.otf"
        font_path = os.path.join(DATA_DIR, "NotoSansCJKtc-Regular.otf")
        if not os.path.exists(font_path):
            urllib.request.urlretrieve(font_url, font_path)
        fm.fontManager.addfont(font_path)
        font_prop = fm.FontProperties(fname=font_path)
        plt.rcParams['font.family'] = font_prop.get_name()
        plt.rcParams['axes.unicode_minus'] = False

        G = nx.DiGraph()
        for subj, verb, obj in triplets[:100]:
            G.add_edge(subj, obj, label=verb)

        plt.figure(figsize=(12, 8))
        pos = nx.spring_layout(G, seed=42, k=1.5)
        nx.draw(G, pos, with_labels=True, node_color='#99ccff', node_size=3800, font_size=10, font_weight='bold', edge_color='gray', arrows=True, arrowsize=20, font_family=font_prop.get_name())
        edge_labels = nx.get_edge_attributes(G, 'label')
        nx.draw_networkx_edge_labels(G, pos, edge_labels=edge_labels, font_color='red', font_size=9, font_family=font_prop.get_name())
        plt.title("使用者對話分析知識圖譜 (最多顯示前100筆關聯)", fontsize=18, fontweight='bold', fontproperties=font_prop)
        plt.savefig(self.PLOT_OUTPUT)
        plt.close()

    def build_knowledge_graph(self, tx, triplets):
        # （完全不變）
        for subj, verb, obj in triplets:
            query = "MERGE (s:Entity {name: $subj}) MERGE (o:Entity {name: $obj}) MERGE (s)-[r:`{verb}`]->(o)".format(verb=verb)
            tx.run(query, subj=subj, obj=obj)

    def run_pipeline(self, target_user_id=None):
        self.is_running = True
        try:
            self.status_msg = "讀取資料庫準備中..."
            text_chunks = self.fetch_chat_histories(self.CHUNK_SIZE, target_user_id)
            if not text_chunks:
                self.status_msg = "⚠️ 資料庫為空"
                return

            chat_triplets = self.extract_triplets_with_checkpoint(text_chunks)
            if not self.is_running: return

            self.visualize_knowledge_graph(chat_triplets)

            # ==================== 【關鍵】設定圖片路徑給前端 ====================
            if target_user_id:
                self.plot_paths[target_user_id] = self.PLOT_OUTPUT

            if not chat_triplets:
                self.status_msg = "⚠️ 未抽取到關聯"
                return

            with GraphDatabase.driver(self.URI, auth=self.AUTH) as driver:
                with driver.session() as session:
                    session.execute_write(self.build_knowledge_graph, chat_triplets)

            self.status_msg = f"✅ 成功生成 {len(chat_triplets)} 筆關聯！圖譜已更新"

        except Exception as e:
            self.status_msg = f"❌ 錯誤: {e}"
        finally:
            self.is_running = False

    def start(self, target_user_id=None):
        if not self.is_running:
            threading.Thread(target=self.run_pipeline, args=(target_user_id,)).start()
            return True
        return False

    def stop(self):
        self.is_running = False

kg_pipeline_service = KnowledgeGraphPipeline()