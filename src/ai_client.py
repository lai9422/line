import time
from opencc import OpenCC
from llama_cpp import Llama
from huggingface_hub import hf_hub_download
from config import Config
import threading

# ==================== 全域鎖（關鍵修復） ====================
llm_lock = threading.Lock()

class TraumaAIService:
    def __init__(self):
        self.cc = OpenCC('s2t')
        repo_id = "bartowski/Mistral-Nemo-Instruct-2407-GGUF"
        filename = "Mistral-Nemo-Instruct-2407-Q4_K_S.gguf"
        
        print("🔍 正在定位或下載模型檔案...")
        try:
            model_path = hf_hub_download(repo_id=repo_id, filename=filename)
        except Exception as e:
            raise e

        print("\n🚀 正在載入模型至 GPU...")
        start_load = time.time()
        self.llm = Llama(
            model_path=model_path,
            n_gpu_layers=-1, 
            n_ctx=4096,      
            verbose=False    
        )
        end_load = time.time()
        print(f"⌛ 模型載入耗時: {end_load - start_load:.2f} 秒")
        
        from src.emotion_classifier import EmotionClassifier
        self.emotion_classifier = EmotionClassifier()
        
        # 新增：讓所有呼叫都走同一把鎖
        self.llm_lock = llm_lock

    def _safe_chat_completion(self, **kwargs):
        """內部安全呼叫（未來可擴充）"""
        with self.llm_lock:
            return self.llm.create_chat_completion(**kwargs)

    def polish_response(self, user_text, history=None, system_instruction=None):
        if history is None: history = []
        if system_instruction is None:
            system_instruction = "你是一個專業的助手。"
        
        messages = [{"role": "system", "content": system_instruction}]
        if history: messages.extend(history)
        messages.append({"role": "user", "content": user_text})

        start_time = time.time()
        collected_messages = []
        try:
            # ==================== 關鍵：加鎖保護整個 LLM 呼叫 ====================
            with self.llm_lock:
                stream = self.llm.create_chat_completion(
                    messages=messages, temperature=0.5, max_tokens=300,
                    stop=["</s>", "[/INST]"], stream=True
                )
                for chunk in stream:
                    if "choices" in chunk and chunk["choices"]:
                        delta = chunk["choices"][0].get("delta", {})
                        if "content" in delta and delta["content"]:
                            collected_messages.append(delta["content"])
                    if time.time() - start_time > 45: break
            
            full_reply = "".join(collected_messages).strip() or "..."
            return self.cc.convert(full_reply).replace("视频", "影片").replace("信息", "訊息")
        except Exception as e:
            print(f"❌ AI 錯誤: {e}")
            return "（訊號干擾...）"

    def analyze_emotion(self, history_text):
        if not history_text: return "無對話紀錄可供分析。"
        result = self.emotion_classifier.analyze(history_text)
        qualitative = self._generate_qualitative_report(history_text, result)
        report = f"""=== 情緒量化分析（PyTorch 模型）===
主要情緒：{result['main_emotion']}（信心 {result['score']:.1%}）
壓力指數：{result['stress_level']:.0f}%

=== AI 質性分析報告 ===
{qualitative}
"""
        return report

    def _generate_qualitative_report(self, history_text, emotion_result):
        prompt = f"請用溫和專業的語氣，根據以下對話紀錄和情緒分析結果，寫一段簡短的心理分析報告（控制在150字內）：\n\n情緒結果：主要為 {emotion_result['main_emotion']}\n\n對話紀錄：\n{history_text[:800]}"
        return self.polish_response(user_text=prompt, system_instruction="你是一位專業心理社工，請用繁體中文回應。")

    def get_quick_emotion(self, text):
        """🔥 完整情緒辨識引擎（已針對日常情境大幅強化）"""
        if not text:
            return "平靜"

        danger_keywords = ["想死","自殺","自殘","不想活","活著好累","結束生命","跳樓","上吊","割腕","輕生","永別了","我要走了","現在就要去死"]
        if any(k in text for k in danger_keywords):
            return "痛苦"

        positive_keywords = ["第一名","冠軍","贏了","成功","開心","高興","太棒了","好消息","慶祝","我贏了","拿到第一","破紀錄"]
        if any(k in text for k in positive_keywords):
            return "快樂"

        pain_keywords = ["撞到","好痛","腳痛","疼","受傷","絆到","跌倒","扭到","撞傷","好疼","痛死","腳好痛","撞腳","踩到","踢到桌子"]
        if any(k in text for k in pain_keywords):
            return "痛苦"

        anger_keywords = ["氣死","生氣","討厭","可惡","幹","混蛋","火大"]
        if any(k in text for k in anger_keywords):
            return "憤怒"

        anxiety_keywords = ["好緊張","焦慮","擔心","害怕","慌","壓力好大","睡不著"]
        if any(k in text for k in anxiety_keywords):
            return "焦慮"

        helpless_keywords = ["怎麼辦","無奈","不知道該怎麼","好煩","好累","撐不住","沒辦法"]
        if any(k in text for k in helpless_keywords):
            return "無奈"

        result = self.emotion_classifier.analyze(text)
        emotion = result['main_emotion']
        
        valid_emotions = ["快樂", "悲傷", "憤怒", "焦慮", "平靜", "恐懼", "期待", "驚訝", "無奈", "痛苦"]
        
        if emotion == "positive": return "快樂"
        elif emotion == "negative": return "悲傷"
        elif emotion == "neutral": return "平靜"
        elif emotion in valid_emotions:
            return emotion
        else:
            return self.cc.convert(emotion) if emotion else "平靜"


ai_service = TraumaAIService()