"""API do chatbot de atendimento da TechNova."""
import json
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from app import comparar, protecoes
from app.ia import IAIndisponivel, ProvedorIA, criar_provedor
from app.prompt import INTENCOES, montar_prompt_sistema
from app.v2 import servico as v2
from app.v15 import servico as v15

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
    if not hasattr(app.state, "chamados"):
        app.state.chamados = v2.Chamados()
    if not hasattr(app.state, "sessoes_v15"):
        app.state.sessoes_v15 = v15.Sessoes()
    if not hasattr(app.state, "pendencias_v2"):
        app.state.pendencias_v2 = v2.Pendencias()
    yield


app = FastAPI(title="Chatbot TechNova", version="2.0.0", lifespan=ciclo_de_vida,
              description="`/chat` e `/v1/chat`: bot básico (v1, congelado). `/v15/chat`: bot bom de mercado. `/v2/chat`: bot aprimorado.")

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


# Vitrine e área de comparação (a página de chat em "/" continua como era).
@app.get("/loja", include_in_schema=False)
def pagina_da_loja():
    return FileResponse(PASTA_SITE / "loja.html", headers=CABECALHOS_PAGINA)


@app.get("/comparar", include_in_schema=False)
def pagina_de_comparacao():
    return FileResponse(PASTA_SITE / "comparar.html", headers=CABECALHOS_PAGINA)


def _ia(request: Request) -> ProvedorIA:
    return request.app.state.ia


@app.get("/health")
def saude(request: Request):
    return {"status": "ok", "modelo": _ia(request).nome}


@app.post("/chat", response_model=RespostaChat, summary="Bot básico (v1)")
@app.post("/v1/chat", response_model=RespostaChat, summary="Bot básico (v1)")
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


# ---------------------------------------------------------------- v2 (bot aprimorado)
class RespostaChatV2(RespostaChat):
    fonte: str = Field(description='"ia" = redigida pela IA; "sistema" = montada pelo código '
                                   "(cálculo, atendimento humano ou correção de uma trava)")
    chamado: str | None = Field(default=None, description="Número do chamado de atendimento humano")


class PerguntaChatV2(PerguntaChat):
    sessao: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None = Field(
        default=None, description="Id de conversa (opcional): com ele o servidor lembra a pergunta de modelo "
                                  "(\"o fone e o cabo\" -> \"o NovaSound\").")


@app.post("/v2/chat", response_model=RespostaChatV2, summary="Bot aprimorado (v2)")
def conversar_v2(pergunta: PerguntaChatV2, request: Request):
    ia = _ia(request)
    try:
        r = v2.responder(pergunta.mensagem, ia, request.app.state.chamados, sessao=pergunta.sessao,
                         pendencias=request.app.state.pendencias_v2)
    except IAIndisponivel:
        return JSONResponse(status_code=503, content={
            "detail": "O atendimento automático está indisponível no momento. "
                      "Tente novamente em instantes."})
    return RespostaChatV2(resposta=r.resposta, intencao=r.intencao, protecoes=r.protecoes,
                          modelo=ia.nome, fonte=r.fonte, chamado=r.chamado)


# ---------------------------------------------------------------- v15 (bom de mercado)
class TurnoV15(BaseModel):
    papel: Literal["cliente", "assistente"]
    texto: Annotated[str, StringConstraints(max_length=1000)]


class PerguntaChatV15(PerguntaChat):
    historico: list[TurnoV15] = Field(
        default_factory=list, max_length=12,
        description="Falas anteriores da conversa (opcional). Tem prioridade sobre `sessao`.")
    sessao: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None = Field(
        default=None, description="Id de conversa: o servidor guarda o histórico (opcional).")


class RespostaChatV15(RespostaChat):
    fonte: str = Field(description='Sempre "ia": nada é montado pelo código neste bot')


@app.post("/v15/chat", response_model=RespostaChatV15, summary="Bot bom de mercado (v15)")
def conversar_v15(pergunta: PerguntaChatV15, request: Request):
    ia = _ia(request)
    sessoes: v15.Sessoes = request.app.state.sessoes_v15
    if pergunta.historico:
        historico = [(t.papel, t.texto) for t in pergunta.historico]
    else:
        historico = sessoes.historico(pergunta.sessao) if pergunta.sessao else []
    try:
        r = v15.responder(pergunta.mensagem, ia, historico)
    except IAIndisponivel:
        return JSONResponse(status_code=503, content={
            "detail": "O atendimento automático está indisponível no momento. "
                      "Tente novamente em instantes."})
    if pergunta.sessao:
        sessoes.registrar(pergunta.sessao, pergunta.mensagem, r.resposta)
    return RespostaChatV15(resposta=r.resposta, intencao=r.intencao, protecoes=r.protecoes,
                           modelo=ia.nome, fonte=r.fonte)


# ---------------------------------------------------------------- comparação e vitrine
@app.get("/api/catalogo", include_in_schema=False)
def catalogo():
    dados = json.loads((PASTA_SITE.parent.parent / "data" / "loja-v2.json").read_text(encoding="utf-8"))
    campos = ("nome", "categoria", "preco", "estoque", "descricao")
    return {"categorias": dados["categorias"], "frete_gratis_acima_de": dados["frete"]["gratis_acima_de"],
            "produtos": [{c: p[c] for c in campos} for p in dados["produtos"]]}


app.include_router(comparar.criar_rotas({
    "v1": lambda mensagem, request: conversar(PerguntaChat(mensagem=mensagem), request),
    "v15": lambda mensagem, request: conversar_v15(PerguntaChatV15(mensagem=mensagem), request),
    "v2": lambda mensagem, request: conversar_v2(PerguntaChatV2(mensagem=mensagem), request),
}))
