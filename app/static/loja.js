// Vitrine da TechNova e o balão que abre o chat (a conversa em si é o chat.js).
(() => {
  "use strict";

  const ICONES = { notebook: "💻", monitor: "🖥️", teclado: "⌨️", mouse: "🖱️", audio: "🎧",
                   camera: "📷", acessorio: "🔌", vestivel: "⌚" };
  const moeda = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
  const vitrine = document.getElementById("vitrine");
  const filtros = document.getElementById("filtros");
  const painel = document.getElementById("painel-chat");
  const balao = document.getElementById("abrir-chat");

  function abrirChat(aberto) {
    painel.hidden = !aberto;
    balao.hidden = aberto;
    balao.setAttribute("aria-expanded", String(aberto));
    document.body.classList.toggle("chat-aberto", aberto);
    (aberto ? document.getElementById("mensagem") : balao).focus();
  }
  balao.addEventListener("click", () => abrirChat(true));
  document.getElementById("fechar-chat").addEventListener("click", () => abrirChat(false));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !painel.hidden) abrirChat(false); });

  function criar(tag, classe, texto) {
    const el = document.createElement(tag);
    if (classe) el.className = classe;
    if (texto !== undefined) el.textContent = texto;
    return el;
  }

  function cartao(produto) {
    const item = criar("li", "produto");
    item.dataset.categoria = produto.categoria;
    const icone = criar("div", "icone", ICONES[produto.categoria] || "📦");
    icone.setAttribute("aria-hidden", "true");
    const estoque = produto.estoque > 0;
    item.append(icone, criar("h2", "", produto.nome), criar("p", "descricao", produto.descricao),
                criar("p", "preco", moeda.format(produto.preco)),
                criar("p", estoque ? "estoque" : "estoque esgotado", estoque ? "Em estoque" : "Sem estoque"));
    return item;
  }

  function filtrar(categoria) {
    filtros.querySelectorAll("button").forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset.categoria === categoria)));
    vitrine.querySelectorAll(".produto").forEach((p) => {
      p.hidden = categoria !== "todos" && p.dataset.categoria !== categoria;
    });
  }

  fetch("/api/catalogo")
    .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then((dados) => {
      document.getElementById("frete").textContent =
        `🚚 Frete grátis acima de ${moeda.format(dados.frete_gratis_acima_de)}`;
      [["todos", "Todos"], ...Object.entries(dados.categorias)].forEach(([id, nome]) => {
        const botao = criar("button", "filtro", nome);
        botao.type = "button";
        botao.dataset.categoria = id;
        botao.addEventListener("click", () => filtrar(id));
        filtros.appendChild(botao);
      });
      dados.produtos.forEach((p) => vitrine.appendChild(cartao(p)));
      filtrar("todos");
    })
    .catch(() => { document.getElementById("erro-catalogo").hidden = false; });
})();
