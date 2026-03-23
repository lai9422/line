import os
import jieba 
from langchain_chroma import Chroma
from langchain_community.document_loaders import TextLoader, DirectoryLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.retrievers import BM25Retriever

def jieba_preprocess(text):
    return jieba.lcut(text)

class HybridRAGService:
    def __init__(self, data_dir, persist_dir, embedding_model, score_threshold=None):
        self.data_dir = data_dir            
        self.persist_dir = persist_dir      
        self.score_threshold = score_threshold
        self.vector_store = None
        self.bm25_retriever = None
        self.vector_retriever = None
        
        self.embedding_model = embedding_model
        self._initialize_service()

    def _initialize_service(self):
        if not os.path.exists(self.data_dir):
            self._create_sample_data()

        splits = self._load_and_split_documents()
        
        if not splits:
            print(f"⚠️ [{self.data_dir}] 知識庫為空，無法建立檢索器。")
            return

        self.vector_store = Chroma(
            persist_directory=self.persist_dir,
            embedding_function=self.embedding_model,
            collection_metadata={"hnsw:space": "cosine"}
        )
        
        if self.vector_store._collection.count() == 0:
            self.vector_store.add_documents(documents=splits)

        self.bm25_retriever = BM25Retriever.from_documents(splits, preprocess_func=jieba_preprocess)
        self.bm25_retriever.k = 3 

        search_type = "similarity"
        search_kwargs = {"k": 3}
        if self.score_threshold is not None:
            search_type = "similarity_score_threshold"
            search_kwargs["score_threshold"] = self.score_threshold

        self.vector_retriever = self.vector_store.as_retriever(
            search_type=search_type,
            search_kwargs=search_kwargs
        )

    def _create_sample_data(self):
        os.makedirs(self.data_dir, exist_ok=True)
        if "alert" in self.data_dir:
            filename = "danger_samples.txt"
            content = "我想自殺\n活著好痛苦\n流了很多血\n我想結束生命\n自殘\n沒有人愛我"
        else:
            filename = "sample.txt"
            content = "這是 N-17 系統的基礎知識庫範例文件。\n當玩家感到焦慮時，建議引導他們進行深呼吸。"
        
        with open(os.path.join(self.data_dir, filename), "w", encoding="utf-8") as f:
            f.write(content)

    def _load_and_split_documents(self):
        loader = DirectoryLoader(self.data_dir, glob="*.txt", loader_cls=TextLoader, loader_kwargs={"encoding": "utf-8"})
        documents = loader.load()
        if not documents:
            return []
        
        text_splitter = RecursiveCharacterTextSplitter(chunk_size=300, chunk_overlap=50)
        return text_splitter.split_documents(documents)

    def _reciprocal_rank_fusion(self, bm25_docs, vector_docs, weight_bm25=0.4, weight_vector=0.6, top_k=3):
        k = 60 
        fused_scores = {}
        doc_map = {}

        for rank, doc in enumerate(bm25_docs):
            doc_hash = doc.page_content 
            if doc_hash not in fused_scores:
                fused_scores[doc_hash] = 0
                doc_map[doc_hash] = doc
            fused_scores[doc_hash] += weight_bm25 / (k + rank + 1)

        for rank, doc in enumerate(vector_docs):
            doc_hash = doc.page_content
            if doc_hash not in fused_scores:
                fused_scores[doc_hash] = 0
                doc_map[doc_hash] = doc
            fused_scores[doc_hash] += weight_vector / (k + rank + 1)

        reranked_docs = sorted(fused_scores.items(), key=lambda x: x[1], reverse=True)
        return [doc_map[doc_hash] for doc_hash, score in reranked_docs[:top_k]]

    def query(self, user_text, top_k=3):
        if not self.bm25_retriever or not self.vector_retriever:
            return ""
        
        try:
            vector_docs = self.vector_retriever.invoke(user_text)
            if not vector_docs:
                return ""
                
            bm25_docs = self.bm25_retriever.invoke(user_text)
            
            fused_docs = self._reciprocal_rank_fusion(
                bm25_docs=bm25_docs,
                vector_docs=vector_docs,
                weight_bm25=0.4,
                weight_vector=0.6,
                top_k=top_k
            )
            
            context = "\n".join([f"[{i+1}] {doc.page_content}" for i, doc in enumerate(fused_docs)])
            return context
            
        except Exception as e:
            print(f"❌ 檢索發生錯誤: {e}")
            return ""