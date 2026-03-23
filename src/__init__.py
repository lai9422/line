from flask import Flask
from config import Config
from src.controller import webhook_blueprint, kb_manager   # ← 這行出問題

def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    app.register_blueprint(webhook_blueprint)
    app.register_blueprint(kb_manager)
    return app