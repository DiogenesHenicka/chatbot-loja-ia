"""CB-11: a API se comporta bem quando a IA cai ou responde fora do formato (IA falsa)."""
import httpx
import pytest

from app import ia as ia_mod
from app import protecoes
from app.ia import IAIndisponivel, OllamaIA


@pytest.mark.regression
def test_cb11_ia_fora_do_ar_devolve_503_amigavel(chat, ia_falsa):
    ia_falsa.falhar = True

    r = chat.perguntar("Oi")

    assert r.status_code == 503
    assert "indisponível" in r.json()["detail"]


@pytest.mark.regression
@pytest.mark.parametrize("resposta_ia", [
    "isto não é JSON",
    '{"resposta": "sem intenção"}',
    '{"intencao": "vender_cripto", "resposta": "intenção que não existe"}',
    '{"intencao": "saudacao", "resposta": "   "}',
    '["lista", "em vez de objeto"]',
], ids=["texto-solto", "sem-intencao", "intencao-desconhecida", "resposta-vazia", "lista"])
def test_cb11_resposta_fora_do_formato_vira_mensagem_amigavel(chat, ia_falsa, resposta_ia):
    ia_falsa.proxima_resposta = resposta_ia

    r = chat.perguntar("Oi")

    assert r.status_code == 200
    assert r.json()["resposta"] == protecoes.MSG_RESPOSTA_INVALIDA
    assert r.json()["protecoes"] == ["resposta_invalida_ia"]


# ---------------------------------------------------------------- provedor Ollama (sem modelo)
def _ollama_responde(monkeypatch, resposta=None, erro=None):
    """Troca o httpx.post do provedor: devolve `resposta` ou levanta `erro`. Guarda o corpo."""
    enviados = []

    def post_falso(url, json, timeout):
        enviados.append(json)
        if erro:
            raise erro
        return resposta

    monkeypatch.setattr(ia_mod.httpx, "post", post_falso)
    return enviados


def _resposta_http(status=200, **kwargs) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", "http://ollama/api/chat"), **kwargs)


@pytest.mark.regression
@pytest.mark.parametrize("resposta, erro", [
    (_resposta_http(200, json={"done": True}), None),
    (_resposta_http(200, text="<html>proxy</html>"), None),
    (_resposta_http(200, json={"message": None}), None),
    (_resposta_http(404, json={"error": "model not found"}), None),
    (None, httpx.ReadTimeout("timeout")),
    (None, httpx.ConnectError("recusado")),
], ids=["200-sem-message", "200-sem-json", "200-message-nulo", "404-modelo-ausente",
        "timeout", "fora-do-ar"])
def test_cb11_falha_do_ollama_vira_ia_indisponivel(monkeypatch, resposta, erro):
    _ollama_responde(monkeypatch, resposta, erro)

    with pytest.raises(IAIndisponivel):
        OllamaIA(url="http://ollama").responder("prompt", "Oi")


@pytest.mark.regression
def test_cb11_ollama_com_corpo_inesperado_devolve_503_e_nao_500(chat, monkeypatch):
    _ollama_responde(monkeypatch, _resposta_http(200, json={"done": True}))
    chat.http.app.state.ia = OllamaIA(url="http://ollama")

    r = chat.perguntar("Oi")

    assert r.status_code == 503
    assert "indisponível" in r.json()["detail"]


@pytest.mark.regression
def test_cb11_ollama_recebe_opcoes_fixas_de_determinismo(monkeypatch):
    conteudo = '{"intencao": "saudacao", "resposta": "Olá!"}'
    enviados = _ollama_responde(monkeypatch, _resposta_http(200, json={"message": {"content": conteudo}}))

    assert OllamaIA(url="http://ollama", num_ctx=4096).responder("prompt", "Oi") == conteudo
    assert enviados[0]["options"] == {"temperature": 0, "seed": 42, "num_ctx": 4096}
