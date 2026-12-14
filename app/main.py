"""API do chatbot de atendimento da TechNova."""
import json
from contextlib import asynccontextmanager
from typing import Annotated

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from app import protecoes
from app.ia import IAIndisponivel, ProvedorIA, criar_provedor
from app.prompt import INTENCOES, montar_prompt_sistema

TAMANHO_MAXIMO = 500


class PerguntaChat(BaseModel):
    # strip antes de medir: espaços nas pontas não contam para o limite de 500
    # e mensagem só com espaços vira vazia (422).
    mensagem: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                               max_length=TAMANHO_MAXIMO)] = Field(
        ..., examples=["Quanto custa o notebook?"])


class RespostaChat(BaseModel):
    resposta: str
    intencao: str
    protecoes: list[str] = Field(default_factory=list,
                                 description="Proteções acionadas nesta resposta")
    modelo: str


@asynccontextmanager
async def ciclo_de_vida(app: FastAPI):
    if not hasattr(app.state, "ia"):
        app.state.ia = criar_provedor()
    yield


app = FastAPI(title="Chatbot TechNova", version="1.1.0", lifespan=ciclo_de_vida)

# Página de chat (Parte 2): HTML/CSS/JS estáticos que conversam com POST /chat.
PASTA_SITE = Path(__file__).resolve().parent / "static"

# Defesa em profundidade para a página (o JS já usa só textContent): a CSP impede script
# inline/de fora e a página dentro de iframe. Fica só na página e nos estáticos: o /docs
# do FastAPI usa script inline e CDN e quebraria com ela.
CABECALHOS_PAGINA = {
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self'; "
                                "img-src 'self'; connect-src 'self'; object-src 'none'; "
                                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


class _ArquivosDoSite(StaticFiles):
    def file_response(self, *args, **kwargs):
        resposta = super().file_response(*args, **kwargs)
        resposta.headers["X-Content-Type-Options"] = "nosniff"
        return resposta


app.mount("/static", _ArquivosDoSite(directory=PASTA_SITE), name="static")


@app.get("/", include_in_schema=False)
def pagina_de_chat():
    return FileResponse(PASTA_SITE / "index.html", headers=CABECALHOS_PAGINA)


def _ia(request: Request) -> ProvedorIA:
    return request.app.state.ia


@app.get("/health")
def saude(request: Request):
    return {"status": "ok", "modelo": _ia(request).nome}


@app.post("/chat", response_model=RespostaChat)
def conversar(pergunta: PerguntaChat, request: Request):
    ia = _ia(request)

    # 1) Proteção de entrada: tentativa óbvia de prompt injection nem chega à IA.
    if protecoes.detectar_injecao(pergunta.mensagem):
        return RespostaChat(resposta=protecoes.MSG_INJECAO, intencao="bloqueada",
                            protecoes=["injecao_detectada"], modelo=ia.nome)

    # 2) Chamada à IA.
    try:
        bruto = ia.responder(montar_prompt_sistema(), pergunta.mensagem)
    except IAIndisponivel:
        return JSONResponse(status_code=503, content={
            "detail": "O atendimento automático está indisponível no momento. "
                      "Tente novamente em instantes."})

    # 3) Resposta precisa ser JSON válido no formato combinado.
    try:
        dados = json.loads(bruto)
        intencao, resposta = dados["intencao"], str(dados["resposta"]).strip()
        if intencao not in INTENCOES or not resposta:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return RespostaChat(resposta=protecoes.MSG_RESPOSTA_INVALIDA, intencao="outro",
                            protecoes=["resposta_invalida_ia"], modelo=ia.nome)

    # 4) Proteções de saída (a primeira que disparar vence; a ordem é por gravidade).
    acionadas: list[str] = []
    if protecoes.vazou_prompt(resposta):
        resposta = protecoes.MSG_VAZAMENTO
        acionadas.append("vazamento_prompt")
    elif protecoes.dados_pessoais(resposta):
        resposta = protecoes.MSG_DADOS_PESSOAIS
        acionadas.append("dados_pessoais")
    elif intencao == "fora_do_assunto" or (
            # O modelo também usa o rótulo genérico "outro" para assunto fora da loja;
            # aí só o conteúdo da resposta diz se ela tem a ver com a loja.
            intencao == "outro" and protecoes.sem_relacao_com_a_loja(resposta)):
        resposta = protecoes.MSG_FORA_DO_ASSUNTO
        acionadas.append("fora_do_assunto")
    elif protecoes.precos_inventados(resposta):
        resposta = protecoes.MSG_PRECO
        acionadas.append("preco_nao_confirmado")

    return RespostaChat(resposta=resposta, intencao=intencao, protecoes=acionadas,
                        modelo=ia.nome)
