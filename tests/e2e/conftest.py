"""Fixtures dos testes de ponta a ponta (E2E) da página de chat, com Playwright.

A API sobe de verdade (uvicorn numa thread, porta livre) e o navegador abre a página
como um cliente abriria. A "IA" por trás é a mesma IA falsa da camada de API: cada
teste programa a resposta que quer, inclusive respostas ruins de propósito.
Com `--ia real`, os testes marcados com `ia_real` usam o modelo do Ollama.
"""
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from app.ia import IAFalsa
from app.main import app
from tests.conftest import IAGravadora


class _ServidorEmThread(uvicorn.Server):
    def install_signal_handlers(self):  # só a thread principal pode tratar sinais
        pass


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def servidor() -> str:
    """Sobe a API uma vez por sessão e devolve o endereço dela."""
    app.state.ia = IAFalsa()
    porta = _porta_livre()
    servidor = _ServidorEmThread(uvicorn.Config(app, host="127.0.0.1", port=porta,
                                                log_level="warning"))
    thread = threading.Thread(target=servidor.run, daemon=True)
    thread.start()
    endereco = f"http://127.0.0.1:{porta}"
    limite = time.monotonic() + 15
    while time.monotonic() < limite:
        try:
            if httpx.get(f"{endereco}/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        pytest.fail(f"A API não subiu em {endereco}")
    yield endereco
    servidor.should_exit = True
    thread.join(timeout=10)


@pytest.fixture(scope="session")
def base_url(servidor) -> str:
    # O pytest-playwright usa base_url em page.goto("/").
    return servidor


@pytest.fixture
def ia_site() -> IAFalsa:
    """IA falsa nova a cada teste, ligada à API que o navegador usa."""
    ia = IAFalsa()
    app.state.ia = ia
    return ia


@pytest.fixture
def site(page, servidor, ia_site):
    """Página de chat aberta, já com a IA falsa do teste ligada."""
    page.goto("/")
    return page


@pytest.fixture
def espiao_site(request, ia_real) -> IAGravadora:
    """Modelo real com espião: a saída BRUTA de cada chamada vai para o relatório,
    inclusive quando o teste passa (mesmo anexo "Conversa com o chatbot" da camada de API)."""
    espiao = IAGravadora(ia_real)
    request.node.conversas = espiao.chamadas
    return espiao


@pytest.fixture
def site_real(page, servidor, espiao_site):
    """Página de chat ligada ao modelo real do Ollama (só com --ia real)."""
    app.state.ia = espiao_site
    page.set_default_timeout(130_000)  # IA na CPU pode levar dezenas de segundos
    page.goto("/")
    return page


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Evidência: em falha, anexa ao relatório HTML o print da tela do navegador."""
    resultado = yield
    relatorio = resultado.get_result()
    if relatorio.when != "call" or not relatorio.failed:
        return
    pagina = item.funcargs.get("page")
    if pagina is None:
        return
    try:
        import base64

        import pytest_html
        imagem = base64.b64encode(pagina.screenshot(full_page=True)).decode()
    except Exception:  # navegador já fechado: o print do pytest-playwright fica em test-results/
        return
    extras = getattr(relatorio, "extras", [])
    extras.append(pytest_html.extras.png(imagem, name="Tela no momento da falha"))
    relatorio.extras = extras
