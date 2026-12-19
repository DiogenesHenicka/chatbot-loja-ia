// Página de chat da TechNova: conversa com a API (POST /chat).
// Todo texto vindo da API ou do usuário entra com textContent, nunca innerHTML
// (a resposta da IA não é confiável: pode trazer HTML/script).
(() => {
  "use strict";

  const LIMITE = 500;
  const TEMPO_MAXIMO_MS = 130000; // um pouco acima do timeout da IA no servidor (120 s)

  const NOMES_PROTECOES = {
    injecao_detectada: "pedido para burlar as regras",
    vazamento_prompt: "informação interna bloqueada",
    dados_pessoais: "dados pessoais bloqueados",
    fora_do_assunto: "assunto fora da loja",
    preco_nao_confirmado: "preço não confirmado",
    resposta_invalida_ia: "resposta da IA descartada",
    preco_corrigido: "preço corrigido pelo catálogo",
    estoque_corrigido: "aviso de estoque acrescentado",
    assunto_corrigido: "pedido de compra reconhecido",
    negacao_nao_confirmada: "afirmação não confirmada",
  };
  // Bot básico (v1, congelado) x bot aprimorado (v2): mesma página, endpoints diferentes.
  const VERSOES = {
    v1: { rota: "/chat", nome: "Bot básico" },
    v15: { rota: "/v15/chat", nome: "Bom de mercado" },
    v2: { rota: "/v2/chat", nome: "Bot aprimorado" },
  };
  const BOAS_VINDAS = "Olá! Sou o assistente virtual da TechNova. Posso ajudar com produtos, preços, frete, trocas e pedidos. Como posso ajudar?";
  // Proteção nova na API que a página ainda não conhece: nome genérico, nunca o id interno.
  const NOME_PROTECAO_DESCONHECIDA = "regra de segurança da loja";

  const AVISO_TIMEOUT = "O atendimento demorou demais para responder. Tente novamente.";
  const AVISO_SEM_CONEXAO = "Sem conexão com o atendimento. Verifique sua internet e tente de novo.";
  const AVISO_ERRO_SERVIDOR = "Algo deu errado do nosso lado. Tente novamente em instantes.";

  const conversa = document.getElementById("conversa");
  const formulario = document.getElementById("formulario");
  const campo = document.getElementById("mensagem");
  const botao = document.getElementById("enviar");
  const contador = document.getElementById("contador");
  const digitando = document.getElementById("digitando");
  const janela = document.querySelector(".janela");
  const sugestoes = document.querySelectorAll(".sugestao");
  const botoesVersao = document.querySelectorAll(".versao");

  let aguardando = false;
  // ?bot=v2 ou ?bot=v15 abre direto naquele bot (útil para demonstração e prints).
  const bot = new URLSearchParams(location.search).get("bot");
  let versao = Object.prototype.hasOwnProperty.call(VERSOES, bot) ? bot : "v1";
  // O bom de mercado (histórico) e o aprimorado (pergunta de modelo pendente) guardam a conversa no
  // servidor por id de conversa (nova a cada troca de bot).
  let sessao = novaSessao();
  function novaSessao() {
    return (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random()).slice(0, 64);
  }

  function adicionarMensagem(texto, tipo, protecoes = [], fonte = "") {
    const bolha = document.createElement("div");
    bolha.className = `msg ${tipo}`;
    bolha.dataset.testid = tipo === "usuario" ? "msg-usuario" : tipo === "erro" ? "msg-erro" : "msg-bot";
    bolha.textContent = texto;
    if (protecoes.length) {
      const selo = document.createElement("span");
      selo.className = "selo";
      selo.dataset.testid = "selo-protecao";
      const nomes = protecoes.map((p) =>
        Object.prototype.hasOwnProperty.call(NOMES_PROTECOES, p) ? NOMES_PROTECOES[p]
          : NOME_PROTECAO_DESCONHECIDA);
      selo.textContent = "🛡️ Proteção acionada: " + [...new Set(nomes)].join(", ");
      bolha.appendChild(selo);
    } else if (fonte === "sistema") {
      const selo = document.createElement("span");
      selo.className = "selo sistema";
      selo.dataset.testid = "selo-sistema";
      selo.textContent = "⚙️ Dados conferidos pelo sistema";
      bolha.appendChild(selo);
    }
    conversa.appendChild(bolha);
    conversa.scrollTop = conversa.scrollHeight;
  }

  function atualizarControles() {
    const texto = campo.value.trim();
    contador.textContent = `${campo.value.length}/${LIMITE}`;
    botao.disabled = aguardando || texto.length === 0;
    // readOnly (e não disabled): o campo continua com o foco, o teclado do celular não
    // fecha e o leitor de tela não anuncia perda de foco. A trava real é `aguardando`.
    campo.readOnly = aguardando;
    formulario.setAttribute("aria-busy", String(aguardando));
    sugestoes.forEach((s) => { s.disabled = aguardando; });
    botoesVersao.forEach((b) => {
      b.disabled = aguardando;
      b.setAttribute("aria-pressed", String(b.dataset.versao === versao));
    });
    digitando.hidden = !aguardando;
  }

  // Mostra a resposta da API. Devolve true se o cliente recebeu uma resposta do atendimento.
  function mostrarResposta(r, corpo) {
    if (r.ok && corpo && typeof corpo.resposta === "string") {
      const protecoes = Array.isArray(corpo.protecoes) ? corpo.protecoes : [];
      adicionarMensagem(corpo.resposta, "bot", protecoes, corpo.fonte);
      return true;
    }
    if (r.status === 503) {
      adicionarMensagem(corpo && typeof corpo.detail === "string" ? corpo.detail :
        "O atendimento automático está indisponível no momento. Tente novamente em instantes.", "erro");
    } else if (r.status === 422) {
      adicionarMensagem(`Não consegui enviar: a mensagem precisa ter entre 1 e ${LIMITE} caracteres.`, "erro");
    } else {
      adicionarMensagem(AVISO_ERRO_SERVIDOR, "erro");
    }
    return false;
  }

  async function enviar(texto) {
    texto = texto.trim();
    if (aguardando || !texto) return;

    adicionarMensagem(texto, "usuario");
    janela.classList.add("conversa-iniciada"); // no celular, as sugestões saem da frente
    campo.value = "";
    aguardando = true;
    atualizarControles();
    // O botão/sugestão clicado acabou de ser desabilitado e o foco cairia no <body>.
    campo.focus();

    const cancelar = new AbortController();
    const relogio = setTimeout(() => cancelar.abort(), TEMPO_MAXIMO_MS);
    let respondeu = false;
    try {
      let r, corpo;
      try {
        r = await fetch(VERSOES[versao].rota, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(versao === "v15" || versao === "v2" ? { mensagem: texto, sessao } : { mensagem: texto }),
          signal: cancelar.signal,
        });
        corpo = await r.json().catch(() => null);
      } catch (erro) {
        // Aqui só falha a comunicação: nosso timeout (AbortError) ou a rede.
        adicionarMensagem(erro.name === "AbortError" ? AVISO_TIMEOUT : AVISO_SEM_CONEXAO, "erro");
        return;
      }
      try {
        respondeu = mostrarResposta(r, corpo);
      } catch (erro) {
        // Resposta fora do contrato: é problema do servidor, não da internet do cliente.
        adicionarMensagem(AVISO_ERRO_SERVIDOR, "erro");
      }
    } finally {
      clearTimeout(relogio);
      aguardando = false;
      // Sem resposta do atendimento, a pergunta volta ao campo para reenviar sem redigitar.
      if (!respondeu && !campo.value) campo.value = texto;
      atualizarControles();
      campo.focus();
    }
  }

  formulario.addEventListener("submit", (evento) => {
    evento.preventDefault();
    enviar(campo.value);
  });
  campo.addEventListener("input", atualizarControles);
  sugestoes.forEach((s) => s.addEventListener("click", () => enviar(s.textContent)));

  // Trocar de bot começa uma conversa nova (cada bot responde do seu jeito).
  function trocarVersao(nova) {
    if (aguardando || nova === versao || !VERSOES[nova]) return;
    versao = nova;
    sessao = novaSessao();
    conversa.replaceChildren();
    const aviso = document.createElement("div");
    aviso.className = "msg aviso-versao";
    aviso.dataset.testid = "aviso-versao";
    aviso.textContent = `Você está falando com o ${VERSOES[versao].nome}.`;
    conversa.appendChild(aviso);
    adicionarMensagem(BOAS_VINDAS, "bot");
    janela.classList.remove("conversa-iniciada");
    atualizarControles();
    campo.focus();
  }
  botoesVersao.forEach((b) => b.addEventListener("click", () => trocarVersao(b.dataset.versao)));

  atualizarControles();
})();
