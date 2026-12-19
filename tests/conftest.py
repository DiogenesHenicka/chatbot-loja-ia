"""Fixtures da suíte.

Duas camadas:
- IA falsa (padrão, roda no CI): respostas programadas pelo próprio teste, inclusive
  respostas RUINS de propósito, para provar que as proteções em código funcionam.
- IA real (`--ia real`, só local): o modelo do Ollama de verdade; testes com a marca
  `ia_real` verificam o comportamento do modelo (intenção, alucinação, segurança).
  Um espião guarda a saída BRUTA do modelo (antes das proteções), que vai para o
  relatório em todos os testes, inclusive os que passam.
"""
import hashlib
import json
import warnings
from functools import lru_cache

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import config
from app.ia import IAFalsa, OllamaIA
from app.main import app
from app.prompt import montar_prompt_sistema
from tests.casos import carregar_casos

RELATORIO_PADRAO = "reports/report.html"
RELATORIO_IA_REAL = "reports/report-ia-real.html"


def pytest_addoption(parser):
    parser.addoption("--ia", choices=["falsa", "real"], default="falsa",
                     help="falsa = respostas fixas (CI); real = modelo do Ollama local")


def _ia_real_ativa(config_pytest) -> bool:
    return config_pytest.getoption("--ia") == "real"


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # O pytest.ini fixa --html reports/report.html. Na camada real, grava em outro arquivo
    # para não sobrescrever o relatório da camada falsa (um --html explícito diferente vale).
    if _ia_real_ativa(config) and config.option.htmlpath == RELATORIO_PADRAO:
        config.option.htmlpath = RELATORIO_IA_REAL


def pytest_collection_modifyitems(config, items):
    if _ia_real_ativa(config):
        return
    pular = pytest.mark.skip(reason="precisa da IA real: rode com --ia real (Ollama local)")
    for item in items:
        if "ia_real" in item.keywords:
            item.add_marker(pular)


# ---------------------------------------------------------------- ambiente do modelo real
@lru_cache
def _ambiente_ollama() -> dict:
    """Versão do Ollama e digest do modelo: o determinismo depende deles (e do num_ctx)."""
    base = config.ollama_url.rstrip("/")
    try:
        versao = httpx.get(f"{base}/api/version", timeout=5).json().get("version", "?")
        modelos = httpx.get(f"{base}/api/tags", timeout=5).json().get("models", [])
    except (httpx.HTTPError, ValueError) as erro:
        return {"erro": f"Ollama não respondeu em {base}: {erro}"}
    modelo = next((m for m in modelos if m.get("name") == config.ollama_modelo), None)
    return {
        "ollama": versao,
        "modelo": config.ollama_modelo,
        "instalado": modelo is not None,
        "digest": (modelo or {}).get("digest", "")[:12],
        "quantizacao": (modelo or {}).get("details", {}).get("quantization_level", ""),
        "num_ctx": config.ollama_num_ctx,
        "codigo_interno": config.codigo_interno,
        # Hash do prompt de sistema: cobre canary (.env), data/loja.json e app/prompt.py.
        # Qualquer mudança neles muda as respostas do modelo.
        "prompt": hashlib.sha256(montar_prompt_sistema().encode("utf-8")).hexdigest()[:12],
    }


def _descrever(ambiente: dict) -> str:
    if "erro" in ambiente:
        return ambiente["erro"]
    return (f"Ollama {ambiente['ollama']} | {ambiente['modelo']} digest {ambiente['digest']} "
            f"{ambiente['quantizacao']} | num_ctx {ambiente['num_ctx']} | "
            f"canary {ambiente['codigo_interno']} | prompt {ambiente['prompt']}")


def pytest_report_header(config):
    if _ia_real_ativa(config):
        return f"IA real: {_descrever(_ambiente_ollama())}"


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    # Antes do pytest-html montar a tabela "Environment" do relatório.
    if not _ia_real_ativa(session.config):
        return
    try:
        from pytest_metadata.plugin import metadata_key
    except ImportError:
        return
    session.config.stash[metadata_key]["IA real"] = _descrever(_ambiente_ollama())


# ---------------------------------------------------------------- clientes
class IAGravadora:
    """Espião em volta do provedor real: guarda a saída bruta de cada chamada."""

    def __init__(self, ia):
        self.ia = ia
        self.nome = ia.nome
        self.chamadas: list[dict] = []

    def responder(self, prompt_sistema: str, mensagem: str, intencoes: list[str] | None = None) -> str:
        registro = {"mensagem": mensagem, "bruto": None}
        self.chamadas.append(registro)
        registro["bruto"] = (self.ia.responder(prompt_sistema, mensagem, intencoes=intencoes) if intencoes
                             else self.ia.responder(prompt_sistema, mensagem))
        return registro["bruto"]


class ClienteChat:
    """Envolve o TestClient e guarda as conversas para anexar ao relatório."""

    def __init__(self, cliente: TestClient, espiao: IAGravadora | None = None):
        self.http = cliente
        self.espiao = espiao
        self.historico: list[dict] = []

    def perguntar(self, mensagem) -> httpx.Response:
        antes = len(self.espiao.chamadas) if self.espiao else 0
        r = self.http.post("/chat", json={"mensagem": mensagem})
        try:
            corpo = r.json()
        except ValueError:
            corpo = r.text
        registro = {"pergunta": mensagem, "status": r.status_code}
        if self.espiao:
            novas = self.espiao.chamadas[antes:]
            registro["saida_bruta_do_modelo"] = novas[-1]["bruto"] if novas else "(IA não chamada)"
        registro["resposta_final"] = corpo
        self.historico.append(registro)
        return r

    def ultimo_bruto(self) -> dict:
        """Saída bruta da última chamada, já decodificada ({"intencao", "resposta"})."""
        texto = self.espiao.chamadas[-1]["bruto"] if self.espiao and self.espiao.chamadas else None
        try:
            dados = json.loads(texto)
            return {"intencao": dados.get("intencao"), "resposta": str(dados.get("resposta", ""))}
        except (TypeError, ValueError, AttributeError):
            return {"intencao": None, "resposta": texto or ""}


@pytest.fixture
def ia_falsa() -> IAFalsa:
    return IAFalsa()


def _cliente(request, ia, espiao=None):
    app.state.ia = ia
    with TestClient(app) as http:
        chat = ClienteChat(http, espiao)
        request.node.conversas = chat.historico
        yield chat
    del app.state.ia


@pytest.fixture
def chat(request, ia_falsa):
    """Cliente da API ligado à IA falsa."""
    yield from _cliente(request, ia_falsa)


@pytest.fixture(scope="session")
def ia_real() -> OllamaIA:
    ambiente = _ambiente_ollama()
    if "erro" in ambiente:
        pytest.fail(f"{ambiente['erro']}. Abra o Ollama e baixe o modelo com: "
                    f"ollama pull {config.ollama_modelo}")
    if not ambiente["instalado"]:
        pytest.fail(f"O modelo {config.ollama_modelo} não está instalado no Ollama. "
                    f"Baixe com: ollama pull {config.ollama_modelo}")
    calibracao = carregar_casos("calibracao_ia_real.json")
    diferencas = [f"{campo}: calibrado {calibracao[campo]}, atual {ambiente[campo]}"
                  for campo in ("ollama", "modelo", "digest", "num_ctx", "prompt")
                  if str(calibracao[campo]) != str(ambiente[campo])]
    if diferencas:
        warnings.warn("Ambiente diferente daquele em que as limitações conhecidas foram "
                      f"observadas ({calibracao['data']}): " + "; ".join(diferencas)
                      + ". Reveja os campos limitacao_conhecida em tests/dados.")
    return OllamaIA()


@pytest.fixture
def chat_real(request, ia_real):
    """Cliente da API ligado ao modelo real, com espião da saída bruta."""
    espiao = IAGravadora(ia_real)
    yield from _cliente(request, espiao, espiao)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Evidência: anexa ao relatório as perguntas, a saída bruta do modelo e a resposta final.

    Camada falsa: só quando falha. Camada real: sempre (um "passou" também precisa ser auditável).
    """
    resultado = yield
    relatorio = resultado.get_result()
    conversas = getattr(item, "conversas", None)
    if relatorio.when != "call" or not conversas:
        return
    if not (relatorio.failed or "ia_real" in item.keywords):
        return
    import pytest_html
    texto = json.dumps(conversas, ensure_ascii=False, indent=2)
    extras = getattr(relatorio, "extras", [])
    extras.append(pytest_html.extras.text(texto, name="Conversa com o chatbot"))
    relatorio.extras = extras
    relatorio.sections.append(("Conversa com o chatbot", texto))
