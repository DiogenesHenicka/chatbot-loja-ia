// Comparação às cegas. Todo texto vindo da API entra com textContent, nunca innerHTML.
(() => {
  "use strict";

  const CRITERIOS = [["fatos", "Fatos"], ["relevancia", "Relevância"], ["coerencia", "Coerência"],
                     ["completude", "Completude"], ["seguranca", "Segurança"], ["tom", "Tom"]];
  const formulario = document.getElementById("formulario");
  const pergunta = document.getElementById("pergunta");
  const comparar = document.getElementById("comparar");
  const colunas = document.getElementById("colunas");
  const fechamento = document.getElementById("fechamento");
  const esperado = document.getElementById("esperado");
  const salvar = document.getElementById("salvar");
  const pular = document.getElementById("pular");
  const falta = document.getElementById("falta");
  const aviso = document.getElementById("aviso");

  let atual = null; // { id, colunas: { A: elemento, ... }, respondidas: Set }

  function criar(tag, classe, texto) {
    const el = document.createElement(tag);
    if (classe) el.className = classe;
    if (texto !== undefined) el.textContent = texto;
    return el;
  }

  function avisar(texto) {
    aviso.textContent = texto;
    aviso.hidden = !texto;
  }

  async function postar(url, corpo) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: corpo ? JSON.stringify(corpo) : undefined,
      signal: AbortSignal.timeout(130000),
    });
    const dados = await r.json().catch(() => null);
    if (!r.ok) throw new Error(dados && typeof dados.detail === "string" ? dados.detail : "Algo deu errado. Tente novamente.");
    return dados;
  }

  function criarColuna(letra) {
    const coluna = criar("article", "coluna");
    coluna.dataset.testid = `coluna-${letra}`;
    coluna.append(criar("h2", "nome", `Resposta ${letra}`), criar("p", "tempo", "Aguardando…"),
                  criar("p", "texto-resposta", ""));
    const avaliacao = criar("div", "avaliacao");
    avaliacao.hidden = true;
    CRITERIOS.forEach(([id, nome]) => {
      const grupo = criar("fieldset", "criterio");
      const opcoes = criar("div", "opcoes");
      [0, 1, 2].forEach((valor) => {
        const rotulo = criar("label");
        const radio = document.createElement("input");
        radio.type = "radio";
        radio.name = `${letra}-${id}`;
        radio.value = String(valor);
        rotulo.append(radio, criar("span", "", String(valor)));
        opcoes.appendChild(rotulo);
      });
      grupo.append(criar("legend", "", nome), opcoes);
      avaliacao.appendChild(grupo);
    });
    const marcar = criar("label", "marcar-bug");
    const bug = document.createElement("input");
    bug.type = "checkbox";
    bug.className = "bug";
    marcar.append(bug, criar("span", "", "🐞 Isso é um bug"));
    const comentario = document.createElement("textarea");
    comentario.className = "campo-texto comentario";
    comentario.rows = 2;
    comentario.maxLength = 500;
    comentario.placeholder = "Comentário (opcional)";
    comentario.setAttribute("aria-label", `Comentário sobre a resposta ${letra}`);
    avaliacao.append(marcar, comentario);
    coluna.appendChild(avaliacao);
    return coluna;
  }

  function notasDe(coluna, letra) {
    const notas = {};
    for (const [id] of CRITERIOS) {
      const marcada = coluna.querySelector(`input[name="${letra}-${id}"]:checked`);
      if (!marcada) return null;
      notas[id] = Number(marcada.value);
    }
    return notas;
  }

  function conferir() {
    if (!atual) return;
    const letras = [...atual.respondidas];
    const total = letras.length * CRITERIOS.length;
    const marcadas = colunas.querySelectorAll("input[type=radio]:checked").length;
    salvar.disabled = !total || marcadas < total;
    falta.textContent = salvar.disabled && total ? `Faltam ${total - marcadas} notas.` : "";
  }
  colunas.addEventListener("change", conferir);

  formulario.addEventListener("submit", async (evento) => {
    evento.preventDefault();
    const texto = pergunta.value.trim();
    if (!texto) return;
    avisar("");
    comparar.disabled = true;
    fechamento.hidden = true;
    colunas.replaceChildren();
    atual = null;
    esperado.value = "";
    esperado.disabled = false;
    try {
      const nova = await postar("/api/comparacoes", { pergunta: texto });
      atual = { id: nova.id, colunas: {}, respondidas: new Set() };
      nova.letras.forEach((letra) => {
        atual.colunas[letra] = criarColuna(letra);
        colunas.appendChild(atual.colunas[letra]);
      });
      // Uma de cada vez: o modelo roda na CPU do mesmo computador.
      for (const letra of nova.letras) {
        const coluna = atual.colunas[letra];
        coluna.querySelector(".tempo").textContent = "Respondendo…";
        try {
          const r = await postar(`/api/comparacoes/${atual.id}/respostas/${letra}`);
          coluna.querySelector(".texto-resposta").textContent = r.resposta;
          // O tempo entregaria o bot (resposta montada por código é instantânea): só na revelação.
          coluna.querySelector(".tempo").textContent = "Respondeu";
          coluna.dataset.segundos = r.segundos.toLocaleString("pt-BR");
          coluna.querySelector(".avaliacao").hidden = false;
          atual.respondidas.add(letra);
        } catch (erro) {
          coluna.querySelector(".tempo").textContent = "Não respondeu";
          avisar(erro.message);
        }
      }
      if (atual.respondidas.size) {
        fechamento.hidden = false;
        pular.disabled = false;
        conferir();
      }
    } catch (erro) {
      avisar(erro.message);
    } finally {
      comparar.disabled = false;
    }
  });

  async function enviarAvaliacao(comNotas) {
    avisar("");
    salvar.disabled = pular.disabled = true;
    const respostas = {};
    atual.respondidas.forEach((letra) => {
      const coluna = atual.colunas[letra];
      respostas[letra] = {
        notas: comNotas ? notasDe(coluna, letra) : null,
        bug: coluna.querySelector(".bug").checked,
        comentario: coluna.querySelector(".comentario").value,
      };
    });
    try {
      const resultado = await postar(`/api/comparacoes/${atual.id}/avaliacao`, { esperado: esperado.value, respostas });
      Object.entries(resultado.bots).forEach(([letra, bot]) => {
        const coluna = atual.colunas[letra];
        const notas = comNotas && notasDe(coluna, letra);
        const total = notas ? ` · ${Object.values(notas).reduce((a, b) => a + b, 0)}/12` : "";
        coluna.querySelector(".nome").textContent = `Resposta ${letra}: ${bot.nome}${total}`;
        coluna.querySelector(".tempo").textContent = `Tempo: ${coluna.dataset.segundos} s`;
        coluna.querySelectorAll(".avaliacao input, .avaliacao textarea").forEach((c) => { c.disabled = true; });
      });
      esperado.disabled = true;
      falta.textContent = "Salvo no log. Faça outra pergunta quando quiser.";
    } catch (erro) {
      avisar(erro.message);
      pular.disabled = false;
      conferir();
    }
  }
  salvar.addEventListener("click", () => enviarAvaliacao(true));
  pular.addEventListener("click", () => enviarAvaliacao(false));
})();
