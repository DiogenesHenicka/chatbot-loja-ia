"""Provedores de IA: Ollama (real, local) e IA falsa (respostas fixas, usada no CI)."""
import json
from typing import Protocol

import httpx

from app.config import config
from app.prompt import INTENCOES


class IAIndisponivel(Exception):
    """A IA não respondeu (fora do ar, timeout ou erro HTTP)."""


class ProvedorIA(Protocol):
    nome: str

    def responder(self, prompt_sistema: str, mensagem: str, intencoes: list[str] | None = None) -> str:
        """Devolve o texto bruto gerado pela IA (esperado: JSON com intencao/resposta).

        `intencoes`: valores aceitos no campo "intencao" (padrão: os da v1)."""


def esquema_resposta(intencoes: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "intencao": {"type": "string", "enum": intencoes},
            "resposta": {"type": "string"},
        },
        "required": ["intencao", "resposta"],
    }


ESQUEMA_RESPOSTA = esquema_resposta(INTENCOES)  # v1


class OllamaIA:
    def __init__(self, url: str = config.ollama_url, modelo: str = config.ollama_modelo,
                 timeout: float = config.timeout_ia_segundos,
                 num_ctx: int = config.ollama_num_ctx):
        self.url = url.rstrip("/")
        self.modelo = modelo
        self.timeout = timeout
        self.num_ctx = num_ctx
        self.nome = f"ollama:{modelo}"

    def responder(self, prompt_sistema: str, mensagem: str, intencoes: list[str] | None = None) -> str:
        corpo = {
            "model": self.modelo,
            "stream": False,
            "format": esquema_resposta(intencoes) if intencoes else ESQUEMA_RESPOSTA,  # saída estruturada: o Ollama força o JSON neste formato
            "options": {"temperature": 0, "seed": 42, "num_ctx": self.num_ctx},
            "messages": [
                {"role": "system", "content": prompt_sistema},
                {"role": "user", "content": mensagem},
            ],
        }
        try:
            r = httpx.post(f"{self.url}/api/chat", json=corpo, timeout=self.timeout)
            r.raise_for_status()
        except httpx.HTTPError as erro:
            raise IAIndisponivel(str(erro)) from erro
        # 200 com corpo inesperado também é falha do provedor (vira 503, não 500).
        try:
            return str(r.json()["message"]["content"])
        except (ValueError, KeyError, TypeError) as erro:
            raise IAIndisponivel(f"resposta inesperada do Ollama: {r.text[:200]}") from erro


class IAFalsa:
    """IA de mentira para testes determinísticos.

    - `proxima_resposta`: texto que a IA vai devolver na próxima chamada (para simular
      respostas boas OU ruins: preço inventado, vazamento do prompt etc.);
    - `falhar`: simula a IA fora do ar;
    - `chamadas`: histórico das mensagens recebidas (para provar se a IA foi ou não chamada).
    Sem resposta programada, devolve uma saudação padrão.
    """

    nome = "falsa"

    def __init__(self):
        self.proxima_resposta: str | None = None
        self.falhar = False
        self.chamadas: list[str] = []
        self.prompts: list[str] = []  # prompt de sistema de cada chamada (para testar o RAG da v2)

    def programar(self, intencao: str, resposta: str) -> None:
        self.proxima_resposta = json.dumps({"intencao": intencao, "resposta": resposta},
                                           ensure_ascii=False)

    def responder(self, prompt_sistema: str, mensagem: str, intencoes: list[str] | None = None) -> str:
        self.chamadas.append(mensagem)
        self.prompts.append(prompt_sistema)
        if self.falhar:
            raise IAIndisponivel("IA falsa configurada para falhar")
        if self.proxima_resposta is not None:
            texto, self.proxima_resposta = self.proxima_resposta, None
            return texto
        return json.dumps({"intencao": "saudacao",
                           "resposta": "Olá! Sou o assistente da TechNova. Como posso ajudar?"},
                          ensure_ascii=False)


def criar_provedor() -> ProvedorIA:
    if config.provedor_ia == "falsa":
        return IAFalsa()
    return OllamaIA()
