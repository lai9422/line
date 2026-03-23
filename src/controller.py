import os
import sqlite3
import time
from datetime import date, timedelta, datetime, timezone
from collections import defaultdict
from flask import Blueprint, request, abort, render_template_string, redirect, url_for, jsonify
from linebot.exceptions import InvalidSignatureError
from src.line_bot_api import handler
import src.service as service 
from src.ai_client import ai_service  
from src.kg_builder import kg_pipeline_service

# ==================== 時區設定（已鎖定 GMT+8） ====================
TW_TZ = timezone(timedelta(hours=8))

def get_today_tw():
    return datetime.now(TW_TZ).date()

# 建立藍圖
webhook_blueprint = Blueprint('webhook', __name__)
kb_manager = Blueprint('kb_manager', __name__, url_prefix='/kb')

# 路徑設定
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KB_DIR = os.path.join(BASE_DIR, 'knowledge_base')

@webhook_blueprint.route("/", methods=['GET', 'POST'])
def callback():
    if request.method == 'GET':
        return '''
        伺服器運作中！<br>
        <a href="/kb">進入整合系統管理後台 (知識庫 + 志工系統)</a>
        '''

    if request.method == 'POST':
        signature = request.headers.get('X-Line-Signature')
        body = request.get_data(as_text=True)
        try:
            handler.handle(body, signature)
        except InvalidSignatureError:
            abort(400)
        except Exception as e:
            print(f"Webhook 錯誤: {e}")
        
        abort(500)
        return 'OK'

# API 端點
@kb_manager.route("/api/get_history", methods=['GET'])
def api_get_history():
    user_id = request.args.get('user_id')
    if not user_id:
        return jsonify({"history": ""})
    history_str = service.get_chat_history_str(user_id)
    return jsonify({"history": history_str})

@kb_manager.route("/api/kg_status", methods=['GET'])
def api_kg_status():
    user_id = request.args.get('user_id')
    plot_url = ""
    if user_id and user_id in kg_pipeline_service.plot_paths:
        path = kg_pipeline_service.plot_paths[user_id]
        if os.path.exists(path):
            filename = os.path.basename(path)
            plot_url = f"/static/{filename}?t={int(time.time())}"
    return jsonify({
        "is_running": kg_pipeline_service.is_running,
        "status_msg": kg_pipeline_service.status_msg,
        "progress": kg_pipeline_service.progress,
        "plot_url": plot_url
    })

@kb_manager.route("/api/start_kg", methods=['POST'])
def api_start_kg():
    user_id = request.form.get('user_id')
    if not user_id:
        return jsonify({"success": False, "msg": "缺少 user_id"})
    if kg_pipeline_service.start(target_user_id=user_id):
        return jsonify({"success": True, "msg": "✅ 知識圖譜生成任務已啟動"})
    return jsonify({"success": False, "msg": "❌ 任務已在執行中"})

@kb_manager.route("/api/time_analysis", methods=['GET'])
def api_time_analysis():
    user_id = request.args.get('user_id')
    today_tw = get_today_tw()
    start_date = request.args.get('start') or (today_tw - timedelta(days=30)).strftime('%Y-%m-%d')
    end_date = request.args.get('end') or today_tw.strftime('%Y-%m-%d')
    
    if not user_id:
        return jsonify({"error": "缺少 user_id"})
    
    conn = sqlite3.connect(service.DB_FILE, timeout=30)
    c = conn.cursor()
    # === 關鍵修復：使用 substr 取前 10 碼（YYYY-MM-DD），不再依賴 unixepoch ===
    c.execute('''
        SELECT substr(timestamp, 1, 10) as day, 
        role, content 
        FROM history 
        WHERE user_id=?
        AND substr(timestamp, 1, 10) BETWEEN ? AND ?
    ''', (user_id, start_date, end_date))
    rows = c.fetchall()
    conn.close()
    
    daily_data = defaultdict(lambda: {"msg": 0, "stress": 0, "alert": 0})
    stress_words = ["焦慮","壓力","煩","死","累","討厭","難過","憂鬱","痛苦","失眠","無助","害怕"]
    
    for day, role, content in rows:
        daily_data[day]["msg"] += 1
        if role == "user":
            if any(w in content for w in stress_words):
                daily_data[day]["stress"] += 1
            if any(k in content.upper() for k in ["ALERT","自殺","自殘","危險"]):
                daily_data[day]["alert"] += 1
    
    dates = sorted(daily_data.keys())
    return jsonify({
        "dates": dates,
        "msg_data": [daily_data[d]["msg"] for d in dates],
        "stress_data": [min(daily_data[d]["stress"]*20, 100) for d in dates],
        "alert_data": [daily_data[d]["alert"] for d in dates]
    })

# 主頁面
@kb_manager.route("/", methods=['GET', 'POST'])
def index():
    message = request.args.get('message')
    filepath = request.args.get('filepath')
    active_tab = request.args.get('tab', 'kb') 
    
    clients = service.nicknames_db
    assignments = service.assignments_db
    volunteers = service.volunteers_db

    selected_user = request.args.get('selected_user') or request.form.get('user_id')
    history_str = ""
    analysis_result = ""
    
    stress_score = 0
    engagement_score = 0
    msg_count = 0
    word_count = 0

    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'analyze':
            active_tab = 'analysis'
            if selected_user:
                history_str = service.get_chat_history_str(selected_user)
                if history_str:
                    analysis_result = ai_service.analyze_emotion(history_str)
                    message = "✅ AI 分析與數據圖表產生完成！"
                    
                    lines = history_str.strip().split('\n')
                    user_lines = [l for l in lines if '【使用者】' in l]
                    msg_count = len(user_lines)
                    word_count = sum(len(l.replace('【使用者】: ', '')) for l in user_lines)
                    
                    engagement_score = min(msg_count * 15, 100) if msg_count > 0 else 0
                    
                    stress_words = ["焦慮", "壓力", "煩", "死", "累", "討厭", "難過", "憂鬱", "不開心", "痛苦", "失眠", "哭", "痛", "無助", "害怕"]
                    stress_count = sum(1 for w in stress_words if w in history_str)
                    
                    if msg_count > 0:
                        base_stress = 15
                        calculated_stress = base_stress + (stress_count * 25)
                        stress_score = min(calculated_stress, 100)

    if request.method == 'GET' and selected_user and active_tab == 'analysis':
        history_str = service.get_chat_history_str(selected_user)

    content = ""
    os.makedirs(os.path.join(KB_DIR, 'response'), exist_ok=True)
    os.makedirs(os.path.join(KB_DIR, 'alert'), exist_ok=True)
    
    files = []
    for root, dirs, filenames in os.walk(KB_DIR):
        for filename in filenames:
            if filename.endswith(".txt"):
                full_path = os.path.join(root, filename)
                rel_path = os.path.relpath(full_path, KB_DIR).replace("\\", "/")
                files.append(rel_path)
    
    if filepath:
        safe_path = os.path.abspath(os.path.join(KB_DIR, filepath))
        if safe_path.startswith(KB_DIR) and os.path.exists(safe_path):
            with open(safe_path, 'r', encoding='utf-8') as f:
                content = f.read()

    today = get_today_tw()                    # ← 使用 GMT+8
    thirty_days_ago = today - timedelta(days=30)

    html = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>整合系統管理後台</title>
        <meta charset="utf-8">
        <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate" />
        <meta http-equiv="Pragma" content="no-cache" />
        <meta http-equiv="Expires" content="0" />
        <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.1.3/dist/css/bootstrap.min.css" rel="stylesheet">
        <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.8.1/font/bootstrap-icons.css">
        <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.1.3/dist/js/bootstrap.bundle.min.js"></script>
        <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
        <style>
            body { background-color: #f8f9fa; padding: 20px; }
            .container-fluid { background: white; padding: 20px; border-radius: 5px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); }
            .sidebar, .editor-area { height: 75vh; overflow-y: auto; }
            textarea { width: 100%; height: 50vh; font-family: monospace; resize: none;}
            .nav-tabs { margin-bottom: 20px; }
            .nav-link { font-weight: bold; font-size: 1.1em; }
            .stat-box { background-color: #f1f8ff; border-radius: 8px; padding: 15px; text-align: center; }
        </style>
    </head>
    <body>
        <div class="container-fluid">
            <h2 class="mb-4">🌟 雙系統整合版後台</h2>
            
            {% if message %}
            <div class="alert alert-info alert-dismissible fade show shadow-sm" role="alert">
                {{ message }}
                <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>
            </div>
            {% endif %}

            <ul class="nav nav-tabs" id="myTab" role="tablist">
                <li class="nav-item" role="presentation">
                    <button class="nav-link {% if active_tab == 'kb' %}active{% endif %}" id="kb-tab" data-bs-toggle="tab" data-bs-target="#kb-panel" type="button" role="tab" aria-controls="kb-panel" aria-selected="{% if active_tab == 'kb' %}true{% else %}false{% endif %}">📚 知識庫管理</button>
                </li>
                <li class="nav-item" role="presentation">
                    <button class="nav-link {% if active_tab == 'volunteer' %}active{% endif %}" id="volunteer-tab" data-bs-toggle="tab" data-bs-target="#volunteer-panel" type="button" role="tab" aria-controls="volunteer-panel" aria-selected="{% if active_tab == 'volunteer' %}true{% else %}false{% endif %}">🤝 志工與個案管理</button>
                </li>
                <li class="nav-item" role="presentation">
                    <button class="nav-link {% if active_tab == 'analysis' %}active{% endif %}" id="analysis-tab" data-bs-toggle="tab" data-bs-target="#analysis-panel" type="button" role="tab" aria-controls="analysis-panel" aria-selected="{% if active_tab == 'analysis' %}true{% else %}false{% endif %}">📊 情緒與對話分析</button>
                </li>
            </ul>

            <div class="tab-content" id="myTabContent">
                
                <div class="tab-pane fade {% if active_tab == 'kb' %}show active{% endif %}" id="kb-panel" role="tabpanel" aria-labelledby="kb-tab">
                    <div class="row pt-3">
                        <div class="col-md-3 sidebar border-end">
                            <h5>📁 檔案列表</h5>
                            <a href="{{ url_for('kb_manager.index', tab='kb') }}" class="btn btn-sm btn-success w-100 mb-3">+ 新增檔案</a>
                            
                            <ul class="list-group mb-3">
                                {% for file in files %}
                                <li class="list-group-item d-flex justify-content-between align-items-center">
                                    <a href="{{ url_for('kb_manager.index', filepath=file, tab='kb') }}" style="text-decoration: none; word-break: break-all;">
                                        {{ file }}
                                    </a>
                                    <form action="{{ url_for('kb_manager.delete_file') }}" method="POST" style="display:inline;" onsubmit="return confirm('確定要刪除 {{ file }} 嗎？');">
                                        <input type="hidden" name="filepath" value="{{ file }}">
                                        <button type="submit" class="btn btn-sm btn-danger">X</button>
                                    </form>
                                </li>
                                {% endfor %}
                            </ul>

                            <hr>
                            <form action="{{ url_for('kb_manager.rebuild_db') }}" method="POST" onsubmit="return confirm('重建向量庫會重新分析所有 txt 檔案，確定執行？');">
                                <button type="submit" class="btn btn-warning w-100">🔄 重建向量資料庫</button>
                                <small class="text-muted mt-1 d-block">修改資料後請務必點擊此按鈕，RAG 才會讀到新資料。</small>
                            </form>
                        </div>

                        <div class="col-md-9 editor-area">
                            <h5>📝 {% if current_file %}編輯: {{ current_file }}{% else %}新增檔案{% endif %}</h5>
                            <form action="{{ url_for('kb_manager.save_file') }}" method="POST">
                                <div class="mb-3">
                                    <label>檔案相對路徑 (例如: response/sample.txt)</label>
                                    <input type="text" class="form-control" name="filepath" value="{{ current_file or '' }}" {% if current_file %}readonly{% endif %} required>
                                </div>
                                <div class="mb-3">
                                    <label>檔案內容</label>
                                    <textarea class="form-control" name="content" required>{{ content }}</textarea>
                                </div>
                                <button type="submit" class="btn btn-primary w-100">💾 儲存檔案</button>
                            </form>
                        </div>
                    </div>
                </div>

                <div class="tab-pane fade {% if active_tab == 'volunteer' %}show active{% endif %}" id="volunteer-panel" role="tabpanel" aria-labelledby="volunteer-tab">
                    <table class="table table-bordered table-hover align-middle mt-3 shadow-sm">
                        <thead class="table-dark">
                            <tr>
                                <th>使用者暱稱</th>
                                <th>LINE ID</th>
                                <th>身分狀態</th>
                                <th>目前被指派之志工</th>
                                <th>操作</th>
                            </tr>
                        </thead>
                        <tbody>
                            {% for uid, nickname in clients.items() %}
                            <tr>
                                <td><strong>{{ nickname }}</strong></td>
                                <td><small class="text-muted">{{ uid }}</small></td>
                                <td>
                                    {% if uid in volunteers %}
                                    <span class="badge bg-success">志工</span>
                                    {% else %}
                                    <span class="badge bg-secondary">一般使用者</span>
                                    {% endif %}
                                </td>
                                <td>
                                    {% if uid in assignments %}
                                        <span class="badge bg-info text-dark">{{ clients.get(assignments[uid], assignments[uid]) }}</span>
                                    {% else %}
                                        <span class="text-danger fw-bold">尚未認領</span>
                                    {% endif %}
                                </td>
                                <td>
                                    <div class="d-flex gap-2">
                                        {% if uid not in volunteers %}
                                        <form action="{{ url_for('kb_manager.set_volunteer') }}" method="POST">
                                            <input type="hidden" name="user_id" value="{{ uid }}">
                                            <button type="submit" class="btn btn-sm btn-outline-success">設為志工</button>
                                        </form>
                                        {% endif %}
                                        
                                        <form action="{{ url_for('kb_manager.assign_case') }}" method="POST" class="d-flex">
                                            <input type="hidden" name="client_id" value="{{ uid }}">
                                            <select name="volunteer_id" class="form-select form-select-sm me-2" required>
                                                <option value="" disabled selected>指派給志工...</option>
                                                {% for vid in volunteers %}
                                                <option value="{{ vid }}">{{ clients.get(vid, vid) }}</option>
                                                {% endfor %}
                                            </select>
                                            <button type="submit" class="btn btn-sm btn-primary text-nowrap">認領個案</button>
                                        </form>
                                    </div>
                                </td>
                            </tr>
                            {% else %}
                            <tr><td colspan="5" class="text-center">目前資料庫中沒有使用者。請讓使用者傳送訊息給機器人以記錄暱稱。</td></tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>

                <div class="tab-pane fade {% if active_tab == 'analysis' %}show active{% endif %}" id="analysis-panel" role="tabpanel" aria-labelledby="analysis-tab">
                    <div class="row pt-3">
                        <div class="col-md-3 border-end">
                            <h5 class="fw-bold"><i class="bi bi-person-lines-fill"></i> 選擇使用者</h5>
                            <form action="{{ url_for('kb_manager.index') }}" method="GET">
                                <input type="hidden" name="tab" value="analysis">
                                <div class="mb-3">
                                    <select name="selected_user" class="form-select border-primary" onchange="this.form.submit()">
                                        <option value="" disabled {% if not selected_user %}selected{% endif %}>請選擇要分析的使用者...</option>
                                        {% for uid, nickname in clients.items() %}
                                        <option value="{{ uid }}" {% if selected_user == uid %}selected{% endif %}>{{ nickname }}</option>
                                        {% endfor %}
                                    </select>
                                </div>
                            </form>
                            
                            {% if selected_user %}
                            <form action="{{ url_for('kb_manager.index') }}" method="POST" class="mt-4">
                                <input type="hidden" name="tab" value="analysis">
                                <input type="hidden" name="action" value="analyze">
                                <input type="hidden" name="user_id" value="{{ selected_user }}">
                                <button type="submit" class="btn btn-primary w-100 fw-bold shadow-sm" onclick="this.innerHTML='<span class=\'spinner-border spinner-border-sm\'></span> AI 分析中...'; this.classList.add('disabled');">
                                    <i class="bi bi-cpu-fill"></i> 執行綜合圖文分析
                                </button>
                                <small class="text-muted mt-2 d-block">將自動統整歷史紀錄並生成視覺化圖表與文字報告。</small>
                            </form>
                            {% endif %}
                        </div>
                        
                        <div class="col-md-9">
                            {% if analysis_result %}
                            <div class="row mb-4">
                                <div class="col-md-6">
                                    <div class="card shadow-sm border-info h-100">
                                        <div class="card-header bg-info text-white fw-bold">
                                            <i class="bi bi-bar-chart-line-fill"></i> 數據化情緒指標
                                        </div>
                                        <div class="card-body">
                                            <h6 class="fw-bold">⚠️ 潛在壓力指數</h6>
                                            <div class="progress mb-3" style="height: 25px;">
                                                <div class="progress-bar {% if stress_score > 70 %}bg-danger{% elif stress_score > 35 %}bg-warning text-dark{% else %}bg-success{% endif %} progress-bar-striped progress-bar-animated" role="progressbar" style="width: {{ stress_score }}%;" aria-valuenow="{{ stress_score }}" aria-valuemin="0" aria-valuemax="100">
                                                    {{ stress_score }}%
                                                </div>
                                            </div>
                                            
                                            <h6 class="fw-bold">💬 互動活躍度 (基於對話頻率)</h6>
                                            <div class="progress mb-4" style="height: 25px;">
                                                <div class="progress-bar bg-primary progress-bar-striped progress-bar-animated" role="progressbar" style="width: {{ engagement_score }}%;" aria-valuenow="{{ engagement_score }}" aria-valuemin="0" aria-valuemax="100">
                                                    {{ engagement_score }}%
                                                </div>
                                            </div>
                                            
                                            <div class="row mt-2">
                                                <div class="col-4">
                                                    <div class="stat-box shadow-sm">
                                                        <h3 class="text-secondary mb-0">{{ msg_count }}</h3>
                                                        <small class="text-muted">總訊息數</small>
                                                    </div>
                                                </div>
                                                <div class="col-4">
                                                    <div class="stat-box shadow-sm">
                                                        <h3 class="text-secondary mb-0">{{ word_count }}</h3>
                                                        <small class="text-muted">發言字數</small>
                                                    </div>
                                                </div>
                                                <div class="col-4">
                                                    <div class="stat-box shadow-sm border {% if stress_score > 70 %}border-danger{% elif stress_score > 35 %}border-warning{% else %}border-success{% endif %}">
                                                        <h3 class="mb-0 {% if stress_score > 70 %}text-danger{% elif stress_score > 35 %}text-warning{% else %}text-success{% endif %}">
                                                            {% if stress_score > 70 %}高{% elif stress_score > 35 %}中{% else %}低{% endif %}
                                                        </h3>
                                                        <small class="text-muted">綜合風險</small>
                                                    </div>
                                                </div>
                                            </div>
                                        </div>
                                    </div>
                                </div>

                                <div class="col-md-6">
                                    <div class="card shadow-sm border-primary h-100">
                                        <div class="card-header bg-primary text-white fw-bold">
                                            <i class="bi bi-robot"></i> AI 質性分析報告
                                        </div>
                                        <div class="card-body overflow-auto" style="max-height: 280px;">
                                            <pre style="white-space: pre-wrap; font-family: inherit; margin: 0; font-size: 0.95em; line-height: 1.6;">{{ analysis_result }}</pre>
                                        </div>
                                    </div>
                                </div>
                            </div>
                            {% endif %}

                            <h5 class="fw-bold mt-4">
                                <i class="bi bi-diagram-3-fill"></i> 知識圖譜視覺化
                            </h5>
                            <div class="card shadow-sm border-success mb-4">
                                <div class="card-body">
                                    {% if selected_user %}
                                    <button id="start-kg-btn" class="btn btn-success w-100 mb-3 fw-bold" onclick="startKG()">
                                        🔄 生成/更新 知識圖譜
                                    </button>
                                    <div id="kg-progress" class="mb-3"></div>
                                    <div id="kg-plot-container" class="text-center border rounded p-2 bg-light" style="min-height: 420px; display: none;">
                                        <img id="kg-image" src="" class="img-fluid shadow" style="max-width: 100%; cursor: zoom-in;" onclick="this.requestFullscreen?.() || this.webkitRequestFullscreen?.()">
                                        <small class="text-muted d-block mt-2">點擊圖片可全螢幕放大觀看</small>
                                    </div>
                                    {% else %}
                                    <div class="text-center text-muted py-5">
                                        <i class="bi bi-person-lines-fill fs-1"></i>
                                        <p>請先從左側選擇使用者</p>
                                    </div>
                                    {% endif %}
                                </div>
                            </div>

                            <h5 class="fw-bold mt-4">
                                <i class="bi bi-graph-up-arrow"></i> 介入成效時間趨勢圖 
                                <small class="text-muted">(紅線下降 = 介入有效！)</small>
                            </h5>
                            <div class="card shadow-sm border-primary">
                                <div class="card-body">
                                    {% if selected_user %}
                                    <div class="row mb-3">
                                        <div class="col-md-4">
                                            <label>開始日期</label>
                                            <input type="date" id="start-date" class="form-control" value="{{ thirty_days_ago.strftime('%Y-%m-%d') }}">
                                        </div>
                                        <div class="col-md-4">
                                            <label>結束日期</label>
                                            <input type="date" id="end-date" class="form-control" value="{{ today.strftime('%Y-%m-%d') }}">
                                        </div>
                                        <div class="col-md-4 d-flex align-items-end">
                                            <button onclick="loadTimeChart()" class="btn btn-primary w-100">
                                                📈 重新繪製趨勢圖
                                            </button>
                                        </div>
                                    </div>
                                    
                                    <div style="height: 380px;">
                                        <canvas id="timeChart"></canvas>
                                    </div>
                                    {% else %}
                                    <div class="text-center text-muted py-5">
                                        請先從左側選擇使用者
                                    </div>
                                    {% endif %}
                                </div>
                            </div>

                            <h5 class="fw-bold mt-4">
                                <i class="bi bi-chat-text"></i> 
                                即時對話紀錄 
                                {% if selected_user %}({{ clients.get(selected_user, selected_user) }}) <span class="badge bg-success ms-2"><i class="bi bi-broadcast"></i> 即時連線中</span>{% endif %}
                            </h5>
                            <div id="chat-history-container" class="p-3 bg-light border border-2 rounded shadow-sm" style="height: {% if analysis_result %}40vh{% else %}65vh{% endif %}; overflow-y: auto; scroll-behavior: smooth;">
                                {% if history_str %}
                                    <pre id="chat-history-content" style="white-space: pre-wrap; font-family: monospace; margin: 0; font-size: 1.05em; line-height: 1.8;">{{ history_str }}</pre>
                                {% else %}
                                    <div id="empty-state" class="text-center text-muted mt-5">
                                        <i class="bi bi-inbox fs-1"></i>
                                        <p class="mt-2">尚無對話紀錄，或請先從左側選擇使用者。</p>
                                    </div>
                                    <pre id="chat-history-content" style="white-space: pre-wrap; font-family: monospace; margin: 0; font-size: 1.05em; line-height: 1.8; display: none;"></pre>
                                {% endif %}
                            </div>
                        </div>
                    </div>
                </div>

            </div>
        </div>

        {% if selected_user %}
        <script>
            // 即時對話更新
            function fetchLatestHistory() {
                fetch('{{ url_for("kb_manager.api_get_history") }}?user_id={{ selected_user }}')
                    .then(response => response.json())
                    .then(data => {
                        const historyEl = document.getElementById('chat-history-content');
                        const emptyStateEl = document.getElementById('empty-state');
                        const container = document.getElementById('chat-history-container');
                        
                        if (data.history) {
                            if (emptyStateEl) emptyStateEl.style.display = 'none';
                            historyEl.style.display = 'block';
                            if (historyEl.innerHTML !== data.history) {
                                historyEl.innerHTML = data.history;
                                container.scrollTop = container.scrollHeight;
                            }
                        }
                    })
                    .catch(err => console.error("抓取即時歷史紀錄失敗:", err));
            }

            window.addEventListener('load', () => {
                const container = document.getElementById('chat-history-container');
                if(container) container.scrollTop = container.scrollHeight;
            });
            setInterval(fetchLatestHistory, 3000);

            // 知識圖譜
            function startKG() {
                const btn = document.getElementById('start-kg-btn');
                btn.disabled = true;
                btn.innerHTML = '<span class="spinner-border spinner-border-sm"></span> 生成中...';

                fetch('{{ url_for("kb_manager.api_start_kg") }}', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
                    body: new URLSearchParams({ user_id: '{{ selected_user }}' })
                })
                .then(() => pollKGStatus());
            }

            function pollKGStatus() {
                fetch('{{ url_for("kb_manager.api_kg_status") }}?user_id={{ selected_user }}')
                    .then(r => r.json())
                    .then(data => {
                        let progressHTML = `<p class="text-info">${data.status_msg}</p>`;
                        if (data.progress.total > 0) {
                            const percent = Math.round((data.progress.current / data.progress.total) * 100);
                            progressHTML += `
                                <div class="progress" style="height: 10px;">
                                    <div class="progress-bar progress-bar-striped progress-bar-animated" 
                                        style="width: ${percent}%"></div>
                                </div>`;
                        }
                        document.getElementById('kg-progress').innerHTML = progressHTML;

                        if (data.plot_url) {
                            const container = document.getElementById('kg-plot-container');
                            const img = document.getElementById('kg-image');
                            img.src = data.plot_url;
                            container.style.display = 'block';
                            document.getElementById('start-kg-btn').disabled = false;
                            document.getElementById('start-kg-btn').innerHTML = '🔄 重新生成知識圖譜';
                        } 
                        else if (data.is_running) {
                            setTimeout(pollKGStatus, 2500);
                        } else {
                            document.getElementById('start-kg-btn').disabled = false;
                            document.getElementById('start-kg-btn').innerHTML = '🔄 生成/更新 知識圖譜';
                        }
                    })
                    .catch(err => console.error("KG 狀態錯誤:", err));
            }

            // 時間趨勢圖
            let timeChartInstance = null;
            function loadTimeChart() {
                const start = document.getElementById('start-date').value;
                const end = document.getElementById('end-date').value;
                
                fetch(`/kb/api/time_analysis?user_id={{ selected_user }}&start=${start}&end=${end}`)
                    .then(r => r.json())
                    .then(data => {
                        if (timeChartInstance) timeChartInstance.destroy();
                        
                        timeChartInstance = new Chart(document.getElementById('timeChart'), {
                            type: 'line',
                            data: {
                                labels: data.dates,
                                datasets: [
                                    { label: '每日訊息數', data: data.msg_data, borderColor: '#0d6efd', tension: 0.3 },
                                    { label: '壓力指數', data: data.stress_data, borderColor: '#fd7e14', tension: 0.3 },
                                    { label: '警報次數', data: data.alert_data, borderColor: '#dc3545', tension: 0.3, borderWidth: 3 }
                                ]
                            },
                            options: {
                                responsive: true,
                                maintainAspectRatio: false,
                                plugins: { legend: { position: 'top' } },
                                scales: { y: { beginAtZero: true } }
                            }
                        });
                    });
            }

            window.addEventListener('load', () => {
                if ('{{ selected_user }}') {
                    pollKGStatus();
                    loadTimeChart();
                }
            });
        </script>
        {% endif %}
    </body>
    </html>
    """

    return render_template_string(
        html, 
        files=files, 
        current_file=filepath, 
        content=content, 
        message=message,
        active_tab=active_tab,
        clients=clients, 
        assignments=assignments, 
        volunteers=volunteers,
        selected_user=selected_user,
        history_str=history_str,
        analysis_result=analysis_result,
        stress_score=stress_score,
        engagement_score=engagement_score,
        msg_count=msg_count,
        word_count=word_count,
        today=today,
        thirty_days_ago=thirty_days_ago
    )

# 表單路由
@kb_manager.route("/save", methods=['POST'])
def save_file():
    filepath = request.form.get('filepath')
    content = request.form.get('content')
    if filepath and content:
        safe_path = os.path.abspath(os.path.join(KB_DIR, filepath))
        if safe_path.startswith(KB_DIR):
            os.makedirs(os.path.dirname(safe_path), exist_ok=True)
            with open(safe_path, 'w', encoding='utf-8') as f:
                f.write(content)
            return redirect(url_for('kb_manager.index', filepath=filepath, tab='kb', message="✅ 檔案儲存成功！(記得點擊「重建向量資料庫」)"))
    return redirect(url_for('kb_manager.index', tab='kb', message="❌ 儲存失敗：檔名或內容無效。"))

@kb_manager.route("/delete", methods=['POST'])
def delete_file():
    filepath = request.form.get('filepath')
    if filepath:
        safe_path = os.path.abspath(os.path.join(KB_DIR, filepath))
        if safe_path.startswith(KB_DIR) and os.path.exists(safe_path):
            os.remove(safe_path)
            return redirect(url_for('kb_manager.index', tab='kb', message=f"🗑️ 已刪除檔案：{filepath} (記得點擊「重建向量資料庫」)"))
    return redirect(url_for('kb_manager.index', tab='kb', message="❌ 刪除失敗：檔案不存在或路徑錯誤。"))

@kb_manager.route("/rebuild", methods=['POST'])
def rebuild_db():
    try:
        if service.rag_for_response.vector_store:
            try:
                service.rag_for_response.vector_store.delete_collection()
            except Exception:
                pass
        service.rag_for_response._initialize_service()
        
        if service.rag_for_alert.vector_store:
            try:
                service.rag_for_alert.vector_store.delete_collection()
            except Exception:
                pass
        service.rag_for_alert._initialize_service()
        message = "✅ 向量資料庫重建完成！系統已載入最新文件。"
    except Exception as e:
        message = f"❌ 重建失敗: {e}"
    return redirect(url_for('kb_manager.index', tab='kb', message=message))

@kb_manager.route("/set_volunteer", methods=['POST'])
def set_volunteer():
    user_id = request.form.get('user_id')
    if user_id and user_id not in service.volunteers_db:
        service.volunteers_db.append(user_id)
        service.save_json(service.VOLUNTEERS_FILE, service.volunteers_db)
        name = service.nicknames_db.get(user_id, "未知")
        return redirect(url_for('kb_manager.index', tab='volunteer', message=f"✅ 已成功將【{name}】設為志工！"))
    return redirect(url_for('kb_manager.index', tab='volunteer', message="❌ 設定失敗：可能已是志工或資料異常。"))

@kb_manager.route("/assign", methods=['POST'])
def assign_case():
    client_id = request.form.get('client_id')
    volunteer_id = request.form.get('volunteer_id')
    if client_id and volunteer_id:
        service.assignments_db[client_id] = volunteer_id
        service.save_json(service.ASSIGNMENTS_FILE, service.assignments_db)
        client_name = service.nicknames_db.get(client_id, "未知")
        vol_name = service.nicknames_db.get(volunteer_id, volunteer_id)
        return redirect(url_for('kb_manager.index', tab='volunteer', message=f"✅ 成功將個案【{client_name}】指派給志工【{vol_name}】！"))
    return redirect(url_for('kb_manager.index', tab='volunteer', message="❌ 指派失敗：尚未選擇志工。"))