import numpy as np
from sklearn.metrics.pairwise import cosine_similarity

class RMTEmotionTracker:
    def __init__(self, memory_dim: int = 768):
        self.memory_dim = memory_dim
        self.memory_state = np.zeros((1, memory_dim))
        self.alpha = 0.7 

    def update_memory(self, current_emotion_vector: np.ndarray) -> np.ndarray:
        self.memory_state = self.alpha * self.memory_state + (1 - self.alpha) * current_emotion_vector
        norm = np.linalg.norm(self.memory_state)
        if norm > 0:
            self.memory_state = self.memory_state / norm
        return self.memory_state

class EmpathyEvaluator:
    def __init__(self, embedding_model):
        self.embedding_model = embedding_model

    def extract_emotion_vector(self, text: str) -> np.ndarray:
        vec = self.embedding_model.embed_query(text)
        vec_np = np.array(vec).reshape(1, -1)
        norm = np.linalg.norm(vec_np)
        if norm > 0:
            return vec_np / norm
        return vec_np

    def calculate_empathy_score(self, user_msg: str, ai_reply: str, memory_state: np.ndarray) -> dict:
        u_vec = self.extract_emotion_vector(user_msg)
        r_vec = self.extract_emotion_vector(ai_reply)

        cognitive_score = cosine_similarity(u_vec, r_vec)[0][0]

        if np.linalg.norm(memory_state) == 0:
            affective_score = cognitive_score
        else:
            affective_score = cosine_similarity(r_vec, memory_state)[0][0]

        cog_normalized = (cognitive_score + 1) / 2
        aff_normalized = (affective_score + 1) / 2
        
        total_score = 0.6 * cog_normalized + 0.4 * aff_normalized

        return {
            "cognitive_empathy": round(cog_normalized, 4),
            "affective_empathy": round(aff_normalized, 4),
            "total_score": round(total_score, 4)
        }