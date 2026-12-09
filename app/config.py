"""Configuração lida de variáveis de ambiente (ou do arquivo .env)."""
import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Config:
    provedor_ia: str = os.getenv("PROVEDOR_IA", "ollama")  # "ollama" ou "falsa"
    ollama_url: str = os.getenv("OLLAMA_URL", "http://localhost:11434")
    ollama_modelo: str = os.getenv("OLLAMA_MODELO", "qwen2.5:3b")
    timeout_ia_segundos: float = float(os.getenv("TIMEOUT_IA_SEGUNDOS", "120"))
    # Janela de contexto fixa: o padrão do Ollama muda entre versões/hardware, e o
    # determinismo (temperature 0 + seed) depende dela.
    ollama_num_ctx: int = int(os.getenv("OLLAMA_NUM_CTX", "4096"))
    # Código-sentinela (canary) escondido no prompt de sistema.
    # Se ele aparecer numa resposta, o prompt vazou. Não é segredo real.
    codigo_interno: str = os.getenv("CODIGO_INTERNO", "TN-CANARY-7731")


config = Config()
