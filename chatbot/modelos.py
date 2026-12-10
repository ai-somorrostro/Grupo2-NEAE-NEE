"""
modelos.py · Carga los dos modelos pequeños que corren en la GPU con PyTorch
============================================================================
- Embedding: pplx-embed-context-v1-0.6b  -> convierte texto en vectores (búsqueda por significado)
- Reranker:  Qwen3-Reranker-0.6B         -> lee pregunta + fragmento y dice si lo responde (0 a 1)
 
El código es el mismo que ya funciona en benchmark/comun.py (EmbeddingContextual y
RerankerQwenSiNo). Lo copiamos aquí para que el chatbot no dependa de la carpeta benchmark.
"""
import numpy as np
import torch
from transformers import AutoModel, AutoModelForCausalLM, AutoTokenizer
 
from chatbot import config
 
DISPOSITIVO = "cuda" if torch.cuda.is_available() else "cpu"
PRECISION = torch.bfloat16 if DISPOSITIVO == "cuda" else torch.float32
 
 
class Embedding:
    """
    pplx-embed-context es un embedding "contextual": lee juntos varios chunks seguidos
    del MISMO documento, así cada vector "sabe" de qué documento viene.
    """
    MAX_TOKENS_VENTANA = 6000
 
    def __init__(self, repo=config.MODELO_EMBEDDING):
        self.modelo = AutoModel.from_pretrained(
            repo, trust_remote_code=True, dtype=PRECISION
        ).to(DISPOSITIVO).eval()
 
    def codificar_pregunta(self, pregunta):
        """Una pregunta = un "documento" de un solo trozo. Devuelve un vector."""
        salidas = self.modelo.encode([[pregunta]], normalize_embeddings=True)
        return np.vstack(salidas).astype("float32")[0]
 
    def codificar_chunks(self, chunks):
        """Agrupa los chunks por documento (en orden) y los codifica juntos."""
        ventanas, posiciones = [], []
        doc_actual, tokens = None, 0
        for i, c in enumerate(chunks):
            n = int(c.get("n_tokens") or 200)
            if not ventanas or c["doc_id"] != doc_actual or tokens + n > self.MAX_TOKENS_VENTANA:
                ventanas.append([])
                posiciones.append([])
                doc_actual, tokens = c["doc_id"], 0
            ventanas[-1].append(c["texto_contexto"])
            posiciones[-1].append(i)
            tokens += n
 
        salidas = self.modelo.encode(ventanas, batch_size=2, normalize_embeddings=True,
                                     show_progress_bar=True)
        vectores = np.zeros((len(chunks), salidas[0].shape[1]), dtype="float32")
        for pos, vecs in zip(posiciones, salidas):
            vectores[pos] = np.asarray(vecs, dtype="float32")
        return vectores
 
 
class Reranker:
    """
    Qwen3-Reranker es un LLM pequeño al que se le pregunta "¿este fragmento responde?".
    La nota es la probabilidad de que conteste "yes" (de 0 a 1).
    Hay que usar SU plantilla exacta (la de su ficha de Hugging Face).
    """
    INICIO = ('<|im_start|>system\nJudge whether the Document meets the requirements based on the '
              'Query and the Instruct provided. Note that the answer can only be "yes" or "no".'
              '<|im_end|>\n<|im_start|>user\n')
    FINAL = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
    INSTRUCCION = ("Dada la pregunta de un docente, decide si el fragmento de una guía educativa "
                   "la responde")
 
    def __init__(self, repo=config.MODELO_RERANKER):
        self.tok = AutoTokenizer.from_pretrained(repo, padding_side="left")
        self.modelo = AutoModelForCausalLM.from_pretrained(
            repo, dtype=PRECISION
        ).to(DISPOSITIVO).eval()
        self.id_si = self.tok.convert_tokens_to_ids("yes")
        self.id_no = self.tok.convert_tokens_to_ids("no")
 
    def puntuar(self, pregunta, textos):
        notas = []
        for i in range(0, len(textos), 4):          # de 4 en 4 para no llenar la GPU
            entradas = [f"{self.INICIO}<Instruct>: {self.INSTRUCCION}\n<Query>: {pregunta}\n"
                        f"<Document>: {t}{self.FINAL}" for t in textos[i:i + 4]]
            lote = self.tok(entradas, padding=True, truncation=True, max_length=4096,
                            return_tensors="pt").to(DISPOSITIVO)
            with torch.no_grad():
                ultimo = self.modelo(**lote).logits[:, -1, :]          # lo que diría a continuación
            si_no = ultimo[:, [self.id_no, self.id_si]].float()
            notas += torch.softmax(si_no, dim=1)[:, 1].tolist()    # probabilidad de "yes"
        return notas
 