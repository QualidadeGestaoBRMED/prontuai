const TIPOS = {
  aso: ["ASO", "principal"],
  ficha_clinica: ["Ficha clínica", "principal"],
  audiometria: ["Audiometria", "exame"],
  acuidade_visual: ["Acuidade visual", "exame"],
  espirometria: ["Espirometria", "exame"],
  eletrocardiograma: ["Eletrocardiograma", "exame"],
  eletroencefalograma: ["Eletroencefalograma", "exame"],
  imagem: ["Imagem", "exame"],
  toxicologico: ["Toxicológico", "exame"],
  psicologico: ["Psicológico", "exame"],
  laboratorio: ["Laboratório", "exame"],
  encaminhamento: ["Encaminhamento", "encaminhamento"],
  em_branco: ["Em branco", "neutro"],
  voucher: ["Voucher", "encaminhamento"],
  outro: ["Outro", "neutro"],
};
const ESTRATEGIA_PADRAO = "por_tipo";
const CONFIANCA_BAIXA = 80;
const SEGUNDOS_POR_PAGINA = 2.8;

const ICONES = {
  carregando: '<svg class="girando" viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M21 12a9 9 0 1 1-6.2-8.6"/></svg>',
  ordenar: '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m3 16 4 4 4-4"/><path d="M7 20V4"/><path d="M11 4h10"/><path d="M11 8h7"/><path d="M11 12h4"/></svg>',
  ok: '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>',
  alerta: '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 9v4"/><path d="M12 17h.01"/><circle cx="12" cy="12" r="10"/></svg>',
};

const $ = (id) => document.getElementById(id);
let estado = novoEstado();

function novoEstado(id = null) {
  return {
    id,
    total: 0,
    ordem: [],
    historico: [],
    paginas: new Map(), // número original -> resumo do OCR
    padrao: null, // ordem sugerida pela estratégia padrão
    ordemTipos: [],
    selecionada: 1,
    visivel: null, // página em foco no "Ver como fica"
    modo: "organizar",
    situacao: "processando",
    lidas: 0,
    erro: "",
    inicioOcr: null,
    cartoes: new Map(),
  };
}

const imagem = (numero, tamanho = "miniatura") =>
  `/api/documentos/${estado.id}/paginas/${numero}.png?tamanho=${tamanho}`;
const rotuloDe = (numero) => {
  const tipo = estado.paginas.get(numero)?.tipo;
  return TIPOS[tipo] || [tipo || "", "neutro"];
};
const mesmaOrdem = (a, b) => !!a && !!b && a.length === b.length && a.every((n, i) => n === b[i]);
const original = () => Array.from({ length: estado.total }, (_, i) => i + 1);
const fora = (ordem) => ordem.filter((n, i) => n !== i + 1).length;
const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;

function el(tag, atributos = {}, ...filhos) {
  const elemento = document.createElement(tag);
  for (const [chave, valor] of Object.entries(atributos)) {
    if (valor === null || valor === undefined || valor === false) continue;
    if (chave === "class") elemento.className = valor;
    else if (chave === "html") elemento.innerHTML = valor;
    else if (chave.startsWith("on")) elemento.addEventListener(chave.slice(2), valor);
    else if (chave in elemento && typeof valor !== "string") elemento[chave] = valor;
    else elemento.setAttribute(chave, valor);
  }
  elemento.append(...filhos.flat().filter((f) => f !== null && f !== undefined && f !== false));
  return elemento;
}

// ================================================================ envio

document.querySelectorAll('input[type="file"]').forEach((entrada) =>
  entrada.addEventListener("change", () => {
    if (entrada.files[0]) enviar(entrada.files[0]);
    entrada.value = "";
  }),
);
document.addEventListener("dragover", (e) => {
  if (!e.dataTransfer.types.includes("Files")) return;
  e.preventDefault();
  document.body.classList.add("soltando");
});
document.addEventListener("dragleave", (e) => !e.relatedTarget && document.body.classList.remove("soltando"));
document.addEventListener("drop", (e) => {
  document.body.classList.remove("soltando");
  const arquivo = e.dataTransfer.files?.[0];
  if (!arquivo) return;
  e.preventDefault();
  enviar(arquivo);
});

async function enviar(arquivo) {
  const corpo = new FormData();
  corpo.append("arquivo", arquivo);
  $("nome").textContent = `Enviando ${arquivo.name}…`;
  const resposta = await fetch("/api/documentos", { method: "POST", body: corpo });
  if (!resposta.ok) {
    $("nome").textContent = (await resposta.json()).detail;
    return;
  }
  const { id } = await resposta.json();
  location.hash = id;
}

// ================================================================ documento

async function abrir(id) {
  estado = novoEstado(id);
  $("grade").replaceChildren();

  let doc = await consultar();
  if (!doc) return;
  $("nome").textContent = doc.nome;
  estado.total = doc.total_paginas;
  estado.ordem = original();
  estado.ordemTipos = doc.ordem_padrao;
  $("inicio").hidden = true;
  $("documento").hidden = false;
  $("trocar").hidden = false;
  aplicarDoc(doc);
  render();

  while (estado.situacao === "processando") {
    await new Promise((r) => setTimeout(r, 1200));
    if (estado.id !== id || !(doc = await consultar())) return;
    aplicarDoc(doc);
    render();
  }
}

function aplicarDoc(doc) {
  estado.situacao = doc.situacao;
  estado.erro = doc.erro;
  if (doc.situacao === "processando" && estado.inicioOcr === null) {
    estado.inicioOcr = { quando: Date.now(), lidas: doc.lidas };
  }
  estado.lidas = doc.situacao === "pronto" ? doc.total_paginas : doc.lidas;
  doc.paginas.forEach((p) => estado.paginas.set(p.numero, p));
  estado.padrao = doc.estrategias.find((e) => e.nome === ESTRATEGIA_PADRAO)?.ordem || null;
}

async function consultar() {
  const resposta = await fetch(`/api/documentos/${estado.id}`);
  if (resposta.ok) return resposta.json();
  $("nome").textContent = "Documento não encontrado";
  return null;
}

// ================================================================ ordem

function mudarOrdem(nova) {
  if (mesmaOrdem(nova, estado.ordem)) return;
  estado.historico.push(estado.ordem);
  estado.ordem = nova;
  render();
}

/** Tira `numero` do lugar e o põe antes (ou depois) de `alvo`. */
function soltar(numero, alvo, depois) {
  if (numero === alvo) return;
  const nova = estado.ordem.filter((n) => n !== numero);
  nova.splice(nova.indexOf(alvo) + (depois ? 1 : 0), 0, numero);
  estado.selecionada = numero;
  mudarOrdem(nova);
}

function moverPara(numero, destino) {
  const nova = estado.ordem.filter((n) => n !== numero);
  nova.splice(Math.max(0, Math.min(nova.length, destino)), 0, numero);
  mudarOrdem(nova);
}

function desfazer() {
  if (!estado.historico.length) return;
  estado.ordem = estado.historico.pop();
  render();
}

function reordenar() {
  if (!estado.padrao) return;
  mudarOrdem([...estado.padrao]);
}

function trocarModo(modo) {
  estado.modo = modo;
  render();
  document.querySelector(".conteudo").scrollTo({ top: 0 });
}

$("desfazer").addEventListener("click", desfazer);
$("restaurar").addEventListener("click", () => mudarOrdem(original()));
document.querySelectorAll("#modos button").forEach((b) => b.addEventListener("click", () => trocarModo(b.dataset.modo)));

document.addEventListener("keydown", (e) => {
  if (!estado.id || e.target.closest("input, textarea")) return;
  if ((e.ctrlKey || e.metaKey) && e.key === "z") {
    e.preventDefault();
    return desfazer();
  }
  if (estado.modo !== "organizar") return;
  const passo = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key];
  if (!passo) return;
  e.preventDefault();
  const indice = estado.ordem.indexOf(estado.selecionada);
  if (e.shiftKey) moverPara(estado.selecionada, indice + passo);
  else {
    estado.selecionada = estado.ordem[Math.max(0, Math.min(estado.total - 1, indice + passo))];
    render();
  }
  estado.cartoes.get(estado.selecionada)?.scrollIntoView({ block: "nearest" });
});

// ================================================================ arrastar

/**
 * Deixa `elemento` (a página `numero`) ser arrastada e receber outra página.
 * `eixo` diz se a linha de destino aparece ao lado (x) ou acima/abaixo (y).
 */
function arrastavel(elemento, numero, eixo) {
  elemento.draggable = true;
  if (eixo === "y") elemento.classList.add("vertical");
  const limpar = () => elemento.classList.remove("antes", "depois");

  elemento.addEventListener("dragstart", (e) => {
    e.dataTransfer.setData("text/x-pagina", String(numero));
    e.dataTransfer.effectAllowed = "move";
    elemento.classList.add("arrastando");
  });
  elemento.addEventListener("dragend", () => {
    elemento.classList.remove("arrastando");
    document.querySelectorAll(".antes, .depois").forEach((c) => c.classList.remove("antes", "depois"));
  });
  elemento.addEventListener("dragover", (e) => {
    if (!e.dataTransfer.types.includes("text/x-pagina")) return;
    e.preventDefault();
    const caixa = elemento.getBoundingClientRect();
    const depois = eixo === "x"
      ? e.clientX > caixa.left + caixa.width / 2
      : e.clientY > caixa.top + caixa.height / 2;
    elemento.classList.toggle("depois", depois);
    elemento.classList.toggle("antes", !depois);
  });
  elemento.addEventListener("dragleave", limpar);
  elemento.addEventListener("drop", (e) => {
    const arrastada = Number(e.dataTransfer.getData("text/x-pagina"));
    if (!arrastada) return;
    e.preventDefault();
    e.stopPropagation();
    const depois = elemento.classList.contains("depois");
    limpar();
    soltar(arrastada, numero, depois);
  });
}

// ================================================================ render

function render() {
  const visualizar = estado.modo === "visualizar";
  document.querySelectorAll("#modos button").forEach((b) =>
    b.setAttribute("aria-selected", String(b.dataset.modo === estado.modo)),
  );
  $("leitor").hidden = !visualizar;
  $("area").hidden = visualizar;
  $("desfazer").disabled = !estado.historico.length;
  $("restaurar").disabled = mesmaOrdem(estado.ordem, original());

  renderAcao();
  renderGabarito();
  if (visualizar) renderLeitor();
  else {
    renderGrade();
    renderPainel();
  }
}

// ---------------------------------------------------------------- cartão de ação

function renderAcao() {
  let icone, titulo, texto, botoes = [], extra = null, classe = "";
  const reordenarBotao = (rotulo = "Reordenar") =>
    el("button", { class: "botao primario grande", onclick: reordenar, disabled: !estado.padrao }, rotulo);

  if (estado.situacao === "processando") {
    const { quando, lidas } = estado.inicioOcr || { quando: Date.now(), lidas: 0 };
    const feitas = estado.lidas - lidas;
    const ritmo = feitas > 0 ? (Date.now() - quando) / 1000 / feitas : SEGUNDOS_POR_PAGINA;
    const segundos = Math.max(1, Math.round((estado.total - estado.lidas) * ritmo));
    icone = ICONES.carregando;
    titulo = `Identificando as páginas: ${estado.lidas} de ${estado.total}`;
    texto = `Cerca de ${segundos < 60 ? `${segundos} s` : `${Math.ceil(segundos / 60)} min`}. O botão libera quando todas forem lidas.`;
    extra = el("div", { class: "progresso" }, el("span", { style: `width:${(100 * estado.lidas) / estado.total}%` }));
    botoes = [reordenarBotao()];
  } else if (estado.situacao === "erro") {
    classe = "erro";
    icone = ICONES.alerta;
    titulo = "Não foi possível identificar as páginas";
    texto = `${estado.erro}. Dá para ordenar à mão arrastando as páginas.`;
  } else if (mesmaOrdem(estado.padrao, original())) {
    classe = "ok";
    icone = ICONES.ok;
    titulo = "O PDF já está na ordem padrão";
    texto = `${plural(estado.total, "página identificada", "páginas identificadas")}. Nada precisa mudar.`;
  } else if (mesmaOrdem(estado.ordem, estado.padrao)) {
    classe = "ok";
    icone = ICONES.ok;
    titulo = "Reordenado na ordem padrão";
    texto = `${plural(fora(estado.ordem), "página mudou", "páginas mudaram")} de lugar. Confira abaixo, ou em "Ver como fica", e baixe o PDF.`;
    botoes = [
      el("button", { class: "botao contorno", onclick: desfazer }, "Desfazer"),
      el("button", { class: "botao primario grande", onclick: baixar }, "Baixar PDF"),
    ];
  } else if (mesmaOrdem(estado.ordem, original())) {
    icone = ICONES.ordenar;
    titulo = `${plural(estado.total, "página identificada", "páginas identificadas")}`;
    texto = `Na ordem padrão, ${plural(fora(estado.padrao), "página muda", "páginas mudam")} de lugar.`;
    botoes = [reordenarBotao()];
  } else {
    icone = ICONES.ordenar;
    titulo = "Ordem ajustada à mão";
    texto = "Baixe como está ou volte para a ordem padrão.";
    botoes = [
      el("button", { class: "botao contorno", onclick: reordenar }, "Reordenar na ordem padrão"),
      el("button", { class: "botao primario grande", onclick: baixar }, "Baixar PDF"),
    ];
  }

  $("acao").className = `cartao acao ${classe}`;
  $("acao").replaceChildren(
    el("div", { class: "icone", html: icone }),
    el("div", { class: "texto" }, el("h3", {}, titulo), el("p", {}, texto), extra),
    ...botoes,
  );
}

// ---------------------------------------------------------------- ordem padrão (lateral)

function renderGabarito() {
  const quantos = new Map();
  estado.paginas.forEach((p) => quantos.set(p.tipo, (quantos.get(p.tipo) || 0) + 1));
  const foco = estado.modo === "visualizar" ? estado.visivel : estado.selecionada;
  const tipoFoco = estado.paginas.get(foco)?.tipo;

  $("gabarito").replaceChildren(
    ...estado.ordemTipos.map((tipo, i) => {
      const [rotulo, grupo] = TIPOS[tipo] || [tipo, "neutro"];
      const n = quantos.get(tipo) || 0;
      return el("li", {
        class: [n && "presente", n && tipo === tipoFoco && "destacado"].filter(Boolean).join(" "),
        "data-grupo": grupo,
      },
        el("span", { class: "indice" }, i + 1),
        rotulo,
        n > 0 && el("span", { class: "qtd" }, n),
      );
    }),
  );
}

// ---------------------------------------------------------------- todas as páginas

function renderGrade() {
  const grade = $("grade");
  estado.ordem.forEach((numero, i) => {
    let cartao = estado.cartoes.get(numero);
    if (!cartao) estado.cartoes.set(numero, (cartao = criarCartao(numero)));
    atualizarCartao(cartao, numero, i);
    grade.appendChild(cartao);
  });
}

function criarCartao(numero) {
  const cartao = el("li", {
    class: "pagina",
    onclick: () => {
      estado.selecionada = numero;
      render();
    },
  },
    el("div", { class: "folha" },
      el("img", { src: imagem(numero), alt: "", loading: "lazy" }),
      el("span", { class: "posicao" }),
      el("span", { class: "era" }),
      el("span", { class: "alerta" }, "leitura ruim"),
    ),
    el("div", { class: "rotulo" }, el("span", { class: "ponto" }), el("span", { class: "tipo" })),
  );
  arrastavel(cartao, numero, "x");
  return cartao;
}

function leituraRuim(pagina) {
  return pagina && pagina.palavras > 0 && pagina.confianca < CONFIANCA_BAIXA;
}

function atualizarCartao(cartao, numero, indice) {
  const pagina = estado.paginas.get(numero);
  const [rotulo, grupo] = rotuloDe(numero);
  cartao.classList.toggle("selecionada", numero === estado.selecionada);
  cartao.dataset.grupo = grupo;
  cartao.querySelector(".posicao").textContent = indice + 1;
  const era = cartao.querySelector(".era");
  era.hidden = numero === indice + 1;
  era.textContent = `era ${numero}`;
  cartao.querySelector(".alerta").hidden = !leituraRuim(pagina);

  const caixa = cartao.querySelector(".rotulo");
  caixa.classList.toggle("aguardando", !pagina);
  caixa.querySelector(".tipo").textContent = pagina
    ? rotulo
    : estado.situacao === "processando" ? "identificando…" : "sem leitura";
}

function renderPainel() {
  const numero = estado.selecionada;
  const indice = estado.ordem.indexOf(numero);
  const pagina = estado.paginas.get(numero);
  const [rotulo, grupo] = rotuloDe(numero);
  const detalhes = [
    numero === indice + 1 ? "Mesmo lugar do original" : `Era a página ${numero} no original`,
    pagina?.paginacao && `impressa como "página ${pagina.paginacao[0]} de ${pagina.paginacao[1]}"`,
  ].filter(Boolean).join(" · ");

  const painel = $("painel");
  painel.dataset.grupo = grupo;
  painel.replaceChildren(
    el("div", { class: "painel-topo" },
      el("h3", {}, el("span", { class: "ponto" }), `Página ${indice + 1} de ${estado.total}`, pagina && ` · ${rotulo}`),
      el("p", {}, detalhes),
      leituraRuim(pagina) && el("p", {}, el("span", { class: "alerta" }, `Leitura ruim (${pagina.confianca.toFixed(0)}%): o tipo pode estar errado`)),
    ),
    el("div", { class: "painel-imagem" }, el("img", { src: imagem(numero, "grande"), alt: `Página ${indice + 1}` })),
    el("div", { class: "painel-acoes" },
      el("button", { class: "botao contorno", disabled: indice === 0, onclick: () => moverPara(numero, 0) }, "Mover para o início"),
      el("button", { class: "botao contorno", disabled: indice === estado.total - 1, onclick: () => moverPara(numero, estado.total) }, "Mover para o fim"),
      el("span", { class: "atalhos" }, el("kbd", {}, "←"), " ", el("kbd", {}, "→"), " navegar · ", el("kbd", {}, "Shift"), " + seta move"),
    ),
  );
}

// ---------------------------------------------------------------- ver como fica

let observador = null;

function renderLeitor() {
  observador?.disconnect();
  const miniaturas = new Map();

  $("trilho").replaceChildren(
    ...estado.ordem.map((numero, i) => {
      const [, grupo] = rotuloDe(numero);
      const botao = el("button", {
        class: "miniatura",
        title: `Página ${i + 1}`,
        "data-grupo": grupo,
        onclick: () => $(`folha-${numero}`).scrollIntoView({ behavior: "smooth", block: "start" }),
      },
        el("img", { src: imagem(numero), alt: "", loading: "lazy" }),
        el("span", { class: "posicao" }, i + 1),
        estado.paginas.has(numero) && el("span", { class: "ponto" }),
      );
      arrastavel(botao, numero, "y");
      miniaturas.set(numero, botao);
      return botao;
    }),
  );

  $("folhas").replaceChildren(
    ...estado.ordem.map((numero, i) => {
      const [rotulo, grupo] = rotuloDe(numero);
      const pagina = estado.paginas.get(numero);
      const folha = el("section", { class: "folha-grande", id: `folha-${numero}`, "data-grupo": grupo },
        el("header", {},
          el("strong", {}, `Página ${i + 1} de ${estado.total}`),
          pagina && [el("span", { class: "ponto" }), rotulo],
          numero !== i + 1 && el("span", { class: "era" }, `era ${numero}`),
          leituraRuim(pagina) && el("span", { class: "alerta" }, "leitura ruim"),
          el("span", { class: "alca" }, "arraste para mover"),
        ),
        el("img", { src: imagem(numero, "grande"), alt: `Página ${i + 1}`, loading: "lazy" }),
      );
      arrastavel(folha, numero, "y");
      return folha;
    }),
  );

  observador = new IntersectionObserver((entradas) => {
    for (const entrada of entradas) {
      if (!entrada.isIntersecting) continue;
      const numero = Number(entrada.target.id.replace("folha-", ""));
      miniaturas.forEach((b) => b.classList.remove("atual"));
      miniaturas.get(numero)?.classList.add("atual");
      miniaturas.get(numero)?.scrollIntoView({ block: "nearest" });
      estado.visivel = numero;
      renderGabarito();
    }
  }, { root: document.querySelector(".conteudo"), rootMargin: "-40% 0px -55% 0px" });
  document.querySelectorAll(".folha-grande").forEach((f) => observador.observe(f));
}

// ================================================================ download

async function baixar() {
  const resposta = await fetch(`/api/documentos/${estado.id}/reordenado.pdf`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ordem: estado.ordem }),
  });
  if (!resposta.ok) return alert((await resposta.json()).detail);
  const url = URL.createObjectURL(await resposta.blob());
  el("a", { href: url, download: `${$("nome").textContent.replace(/\.pdf$/i, "")} - reordenado.pdf` }).click();
  URL.revokeObjectURL(url);
}
$("baixar").addEventListener("click", baixar);

// ================================================================ início

window.addEventListener("hashchange", () => location.hash.length > 1 && abrir(location.hash.slice(1)));
if (location.hash.length > 1) abrir(location.hash.slice(1));
else fetch("/api/ordem-padrao").then((r) => r.json()).then((tipos) => {
  estado.ordemTipos = tipos;
  renderGabarito();
});
