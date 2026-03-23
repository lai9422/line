import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    # ... 原有的設定 ...
    LINE_CHANNEL_ACCESS_TOKEN = os.environ.get('LINE_CHANNEL_ACCESS_TOKEN')
    LINE_CHANNEL_SECRET = os.environ.get('LINE_CHANNEL_SECRET')
    
    # 新增讀取 AI 設定
    LLM_BASE_URL = os.environ.get('LLM_BASE_URL', 'http://localhost:1234/v1')
    LLM_API_KEY = os.environ.get('LLM_API_KEY', 'lm-studio')
    LLM_MODEL_NAME = os.environ.get('LLM_MODEL_NAME', 'local-model')

    # 新增 ngrok token
    NGROK_AUTH_TOKEN = os.environ.get('NGROK_AUTH_TOKEN')