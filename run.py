import sys
from src import create_app
from config import Config
from pyngrok import ngrok, conf

app = create_app()

def start_ngrok():
    # 讀取設定檔中的 token
    ngrok_token = Config.NGROK_AUTH_TOKEN
    
    if ngrok_token:
        # 設定 ngrok 認證
        conf.get_default().auth_token = ngrok_token
    else:
        print("⚠️ 警告: 未在 .env 找到 NGROK_AUTH_TOKEN，可能會遇到連線時間限制。")

    try:
        # 開啟 ngrok 通道，對應 Flask 運行的 port 5001
        # bind_tls=True 強制使用 https
        public_url = ngrok.connect(5001, bind_tls=True).public_url
        print("=" * 60)
        print("🚀 ngrok 已經成功啟動！")
        print(f"👉 請將以下網址填入 LINE Developer Console 的 Webhook URL:")
        print(f"🔗 {public_url}/")
        print("=" * 60)
    except Exception as e:
        print(f"❌ ngrok 啟動失敗: {e}")
        sys.exit(1)

if __name__ == "__main__":
    # 在啟動 Flask 之前先啟動 ngrok
    start_ngrok()
    
    # 啟動 Flask 伺服器
    # 注意: use_reloader=False 是必須的，否則 ngrok 會在重新載入時被啟動兩次產生錯誤
    app.run(port=5001, debug=False, use_reloader=False)

# pip install opencc-python-reimplemented
# pip install flask line-bot-sdk python-dotenv openai
# LM studio搜尋mistral-nemo-12b-instruct-2407
# pip install pyngrok
# pip install langchain langchain-community langchain-huggingface chromadb sentence-transformers
# pip install langchain_chroma
# pip install rank_bm25