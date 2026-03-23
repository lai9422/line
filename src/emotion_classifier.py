import torch
from transformers import pipeline, AutoModelForSequenceClassification, AutoTokenizer

class EmotionClassifier:
    def __init__(self):
        print("🔄 正在載入專門情緒分析模型 (PyTorch)...")
        # 輕量且支援中文很好的模型
        model_name = "lxyuan/distilbert-base-multilingual-cased-sentiments-student"
        
        self.tokenizer = AutoTokenizer.from_pretrained(model_name)
        self.model = AutoModelForSequenceClassification.from_pretrained(model_name)
        
        # 使用 pipeline 更簡單快速
        self.classifier = pipeline(
            "text-classification",
            model=self.model,
            tokenizer=self.tokenizer,
            device=0 if torch.cuda.is_available() else -1,  # 使用 GPU
            top_k=None  # 返回所有情緒機率
        )
        print("✅ 情緒分類模型載入完成！")

    def analyze(self, text: str):
        """輸入對話紀錄，返回情緒分數與主要情緒"""
        if not text or len(text.strip()) < 10:
            return {"main_emotion": "中性", "score": 0.5, "details": {}}
        
        # 限制長度（模型輸入限制）
        if len(text) > 512:
            text = text[:512]
        
        results = self.classifier(text)[0]
        
        # 轉成字典方便使用
        emotion_dict = {r['label']: round(r['score'], 4) for r in results}
        
        # 找出主要情緒
        main_emotion = max(emotion_dict, key=emotion_dict.get)
        
        return {
            "main_emotion": main_emotion,
            "score": emotion_dict[main_emotion],   # 0~1 的信心分數
            "all_emotions": emotion_dict,
            "stress_level": emotion_dict.get("negative", 0) * 100  # 轉成百分比
        }