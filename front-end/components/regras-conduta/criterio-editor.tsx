"use client";

/**
 * Critério de uma regra de conduta montado por seleção (09/12/2026): campo, operador e valor sobre o catálogo do
 * back (criterio_regra.py). A referência é o texto gerado daqui, e é o mesmo critério que o ProntuAI compara.
 *
 * Forma: grupos ligados por E; dentro de cada grupo, condições ligadas por OU. Cobre as 148 condições da carga
 * 023 (as compostas também, como "(PA sistólica ≥ 130 OU diastólica ≥ 90) E sistólica ≤ 150 E diastólica ≤ 110").
 * "Entre" é uma linha só, gravada como "a partir de" E "até".
 */
import { useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { CampoCriterio, CatalogoCriterio, Condicao } from "@/types/conduta-regras";

interface Linha {
  campo: string;
  op: string;
  v1: string;
  v2: string;
}
type Grupo = Linha[];

const SELECT = "h-9 rounded-md border border-gray-300 bg-white px-2 text-sm focus:outline-none focus:ring-2 focus:ring-teal-700";

const numero = (v: string) => (v.trim() === "" ? NaN : Number(v.replace(",", ".")));
const fmt = (n: number | string) =>
  typeof n === "number" ? n.toLocaleString("pt-BR", { maximumFractionDigits: 3 }) : String(n);

type Folha = { campo: string; op: string; valor: number | string | string[] };
const ehFolha = (c: Condicao): c is Folha => "campo" in c;

/** Duas folhas do mesmo campo, ">= a" e "<= b", viram a linha "entre". */
function entre(a: Condicao, b: Condicao): Linha | null {
  if (!ehFolha(a) || !ehFolha(b) || a.campo !== b.campo) return null;
  const ops = Object.fromEntries([[a.op, a.valor], [b.op, b.valor]]);
  if (!(">=" in ops) || !("<=" in ops) || Object.keys(ops).length !== 2) return null;
  return { campo: a.campo, op: "entre", v1: String(ops[">="]), v2: String(ops["<="]) };
}

function linhasDaFolha(f: Folha): Linha[] {
  // "em" (um entre vários valores) é o mesmo que várias linhas "é" no OU.
  if (f.op === "em" && Array.isArray(f.valor)) return f.valor.map((v) => ({ campo: f.campo, op: "==", v1: v, v2: "" }));
  return [{ campo: f.campo, op: f.op, v1: String(f.valor), v2: "" }];
}

/** Condição do banco → grupos; `null` se ela não cabe nesta forma (nenhuma das atuais). */
export function lerCondicao(c: Condicao | null): Grupo[] | null {
  if (!c) return [];
  const grupo = (x: Condicao): Grupo | null => {
    if (ehFolha(x)) return linhasDaFolha(x);
    if ("todas" in x && x.todas.length === 2) {
      const e = entre(x.todas[0], x.todas[1]);
      if (e) return [e];
    }
    if ("qualquer" in x) {
      const linhas: Linha[] = [];
      for (const y of x.qualquer) {
        const g = grupo(y);
        if (!g) return null;
        linhas.push(...g);
      }
      return linhas;
    }
    return null;
  };
  if ("todas" in c) {
    const partes = [...c.todas];
    const grupos: Grupo[] = [];
    while (partes.length) {
      const p = partes.shift()!;
      const par = partes.findIndex((q) => entre(p, q));
      if (par >= 0) {
        grupos.push([entre(p, partes.splice(par, 1)[0])!]);
        continue;
      }
      const g = grupo(p);
      if (!g) return null;
      grupos.push(g);
    }
    return grupos;
  }
  const g = grupo(c);
  return g ? [g] : null;
}

/** Grupos → condição do banco; `null` com linha incompleta. */
export function escreverCondicao(grupos: Grupo[], campos: Record<string, CampoCriterio>): Condicao | null {
  const folha = (l: Linha): Condicao | null => {
    const campo = campos[l.campo];
    if (!campo) return null;
    if (campo.tipo === "lista") return l.v1 ? { campo: l.campo, op: l.op, valor: l.v1 } : null;
    const a = numero(l.v1);
    if (Number.isNaN(a)) return null;
    if (l.op !== "entre") return { campo: l.campo, op: l.op, valor: a };
    const b = numero(l.v2);
    if (Number.isNaN(b) || b < a) return null;
    return { todas: [{ campo: l.campo, op: ">=", valor: a }, { campo: l.campo, op: "<=", valor: b }] };
  };
  const partes: Condicao[] = [];
  for (const g of grupos.filter((g) => g.length)) {
    const itens = g.map(folha);
    if (itens.some((i) => i === null)) return null;
    partes.push(itens.length === 1 ? itens[0]! : { qualquer: itens as Condicao[] });
  }
  if (!partes.length) return null;
  return partes.length === 1 ? partes[0] : { todas: partes };
}

function textoLinha(l: Linha, campo: CampoCriterio | undefined, ops: Record<string, string>): string {
  if (!campo) return "…";
  const un = (v: string) => (campo.snellen ? `20/${fmt(numero(v) || v)}` : `${fmt(Number.isNaN(numero(v)) ? "…" : numero(v))}${campo.unidade ? ` ${campo.unidade}` : ""}`);
  if (campo.tipo === "lista") {
    const valores = campo.valores ?? [];
    const nome = valores.find(([v]) => v === l.v1)?.[1] ?? "…";
    if (valores.length === 1 && valores[0][0] === "sim") return l.op === "!=" ? `${campo.nome}: não` : campo.nome;
    if (campo.curto) return `${campo.curto} ${l.op === "!=" ? "não " : ""}${nome}`;
    return `${campo.nome} ${l.op === "!=" ? "não é" : "é"} ${nome}`;
  }
  if (l.op === "entre") return `${campo.nome} entre ${fmt(numero(l.v1) || l.v1 || "…")} e ${un(l.v2)}`;
  return `${campo.nome} ${ops[l.op] ?? l.op} ${un(l.v1)}`;
}

/** A referência gerada, igual à do back (criterio_regra.texto). */
export function textoGrupos(grupos: Grupo[], campos: Record<string, CampoCriterio>, ops: Record<string, string>) {
  const cheios = grupos.filter((g) => g.length);
  return cheios
    .map((g) => {
      // O mesmo campo de texto com "é" em várias linhas: "Espirometria: padrão é obstrutivo ou misto" (igual ao back).
      const c = campos[g[0].campo];
      if (g.length > 1 && c?.tipo === "lista" && g.every((l) => l.campo === g[0].campo && l.op === "==")) {
        const nomes = g.map((l) => c.valores?.find(([v]) => v === l.v1)?.[1] ?? l.v1).join(" ou ");
        return c.curto ? `${c.curto} ${nomes}` : `${c.nome} é ${nomes}`;
      }
      const t = g.map((l) => textoLinha(l, campos[l.campo], ops)).join(" OU ");
      return cheios.length > 1 && g.length > 1 ? `(${t})` : t;
    })
    .join(" E ");
}

function avaliar(l: Linha, campo: CampoCriterio | undefined, teste: Record<string, string>): boolean | null {
  const lido = teste[l.campo];
  if (!campo || lido === undefined || lido === "") return null;
  if (campo.tipo === "lista") return l.op === "!=" ? lido !== l.v1 : lido === l.v1;
  const x = numero(lido), a = numero(l.v1), b = numero(l.v2);
  if (Number.isNaN(x) || Number.isNaN(a)) return null;
  switch (l.op) {
    case ">": return x > a;
    case ">=": return x >= a;
    case "<": return x < a;
    case "<=": return x <= a;
    case "entre": return Number.isNaN(b) ? null : x >= a && x <= b;
    default: return null;
  }
}

export function CriterioEditor({
  catalogo,
  inicial,
  onChange,
}: {
  catalogo: CatalogoCriterio;
  inicial: Condicao | null;
  /** A condição pronta (ou `null` se falta completar) e a referência gerada. */
  onChange: (condicao: Condicao | null, texto: string) => void;
}) {
  const campos = useMemo(() => Object.fromEntries(catalogo.campos.map((c) => [c.id, c])), [catalogo]);
  const ops = useMemo(
    () => ({ ...Object.fromEntries(catalogo.operadores.numero), ...Object.fromEntries(catalogo.operadores.lista), entre: "entre" }),
    [catalogo],
  );
  const porGrupo = useMemo(() => {
    const m = new Map<string, CampoCriterio[]>();
    catalogo.campos.forEach((c) => m.set(c.grupo, [...(m.get(c.grupo) ?? []), c]));
    return Array.from(m.entries());
  }, [catalogo]);
  const lidos = useMemo(() => lerCondicao(inicial), [inicial]);
  const [grupos, setGrupos] = useState<Grupo[]>(() => (lidos && lidos.length ? lidos : [[novaLinha()]]));
  const [teste, setTeste] = useState<Record<string, string>>({});

  function novaLinha(): Linha {
    return { campo: "glicemia__valor", op: ">", v1: "", v2: "" };
  }

  const mudar = (novos: Grupo[]) => {
    setGrupos(novos);
    onChange(escreverCondicao(novos, campos), textoGrupos(novos, campos, ops));
  };
  const mudarLinha = (gi: number, li: number, parte: Partial<Linha>) =>
    mudar(grupos.map((g, i) => (i !== gi ? g : g.map((l, j) => (j === li ? { ...l, ...parte } : l)))));
  const trocarCampo = (gi: number, li: number, id: string) => {
    const c = campos[id];
    mudarLinha(gi, li, c?.tipo === "lista" ? { campo: id, op: "==", v1: c.valores?.[0]?.[0] ?? "", v2: "" } : { campo: id, op: ">", v1: "", v2: "" });
  };
  const remover = (gi: number, li: number) =>
    mudar(grupos.map((g, i) => (i === gi ? g.filter((_, j) => j !== li) : g)).filter((g) => g.length));

  const completo = escreverCondicao(grupos, campos) !== null;
  const usados = Array.from(new Set(grupos.flat().map((l) => l.campo))).filter((id) => campos[id]);
  const resultado = (() => {
    const porGrupoR = grupos.filter((g) => g.length).map((g) => {
      const r = g.map((l) => avaliar(l, campos[l.campo], teste));
      return r.some((x) => x === true) ? true : r.every((x) => x === false) ? false : null;
    });
    if (!porGrupoR.length) return null;
    return porGrupoR.some((x) => x === false) ? false : porGrupoR.every((x) => x === true) ? true : null;
  })();

  if (lidos === null) {
    return (
      <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900">
        Este critério tem uma forma que o editor não monta. Ele continua valendo; para mudar, peça ao time do ProntuAI.
      </p>
    );
  }

  return (
    <div className="space-y-3">
      {grupos.map((g, gi) => (
        <div key={gi} className="space-y-2">
          {gi > 0 && <div className="text-xs font-bold tracking-wide text-teal-800">E</div>}
          <div className="space-y-2 rounded-md border bg-gray-50 p-3">
            {g.map((l, li) => {
              const c = campos[l.campo];
              return (
                <div key={li} className="flex flex-wrap items-center gap-2">
                  <span className="w-8 text-xs font-bold text-teal-800">{li === 0 ? "SE" : "OU"}</span>
                  <select aria-label="Campo" className={cn(SELECT, "min-w-[220px] flex-[2]")} value={l.campo}
                    onChange={(e) => trocarCampo(gi, li, e.target.value)}>
                    {porGrupo.map(([grupo, lista]) => (
                      <optgroup key={grupo} label={grupo}>
                        {lista.map((x) => <option key={x.id} value={x.id}>{x.nome}</option>)}
                      </optgroup>
                    ))}
                  </select>
                  <select aria-label="Operador" className={cn(SELECT, "flex-1")} value={l.op}
                    onChange={(e) => mudarLinha(gi, li, { op: e.target.value })}>
                    {(c?.tipo === "lista" ? catalogo.operadores.lista : [...catalogo.operadores.numero, ["entre", "entre"]]).map(
                      ([v, n]) => <option key={v} value={v}>{n}</option>,
                    )}
                  </select>
                  {c?.tipo === "lista" ? (
                    <select aria-label="Valor" className={cn(SELECT, "flex-1")} value={l.v1}
                      onChange={(e) => mudarLinha(gi, li, { v1: e.target.value })}>
                      {(c.valores ?? []).map(([v, n]) => <option key={v} value={v}>{n}</option>)}
                    </select>
                  ) : (
                    <>
                      {c?.snellen && <span className="text-sm text-gray-600">20/</span>}
                      <input aria-label="Valor" inputMode="decimal" className={cn(SELECT, "w-24")} value={l.v1}
                        onChange={(e) => mudarLinha(gi, li, { v1: e.target.value })} />
                      {l.op === "entre" && (
                        <>
                          <span className="text-sm">e</span>
                          <input aria-label="Até" inputMode="decimal" className={cn(SELECT, "w-24")} value={l.v2}
                            onChange={(e) => mudarLinha(gi, li, { v2: e.target.value })} />
                        </>
                      )}
                      <span className="min-w-[48px] text-sm text-gray-600">{c?.unidade}</span>
                    </>
                  )}
                  <Button type="button" variant="outline" size="icon-sm" aria-label="Remover condição"
                    onClick={() => remover(gi, li)}>×</Button>
                </div>
              );
            })}
            <Button type="button" variant="ghost" size="sm" className="text-teal-800"
              onClick={() => mudar(grupos.map((x, i) => (i === gi ? [...x, novaLinha()] : x)))}>
              + OU (outra condição que também vale)
            </Button>
          </div>
        </div>
      ))}
      <Button type="button" variant="outline" size="sm" onClick={() => mudar([...grupos, [novaLinha()]])}>
        + E (condição que também precisa valer)
      </Button>

      <div className="rounded-md bg-teal-50 px-3 py-2">
        <div className="text-xs font-semibold text-teal-800">Referência gerada (o médico lê e o ProntuAI compara)</div>
        <div className="text-sm font-semibold text-gray-900">{textoGrupos(grupos, campos, ops) || "Sem critério"}</div>
        {!completo && <div className="mt-1 text-xs text-red-700">Complete os valores (no “entre”, o segundo não pode ser menor).</div>}
      </div>

      <div className="space-y-2">
        <div className="text-sm font-medium">Teste rápido: simule o que foi lido no documento</div>
        <div className="flex flex-wrap items-center gap-3">
          {usados.map((id) => {
            const c = campos[id];
            return (
              <label key={id} className="flex items-center gap-2 text-sm">
                {c.nome}
                {c.tipo === "lista" ? (
                  <select className={SELECT} value={teste[id] ?? ""} onChange={(e) => setTeste({ ...teste, [id]: e.target.value })}>
                    <option value="">—</option>
                    {(c.valores ?? []).map(([v, n]) => <option key={v} value={v}>{n}</option>)}
                  </select>
                ) : (
                  <input inputMode="decimal" className={cn(SELECT, "w-24")} value={teste[id] ?? ""}
                    onChange={(e) => setTeste({ ...teste, [id]: e.target.value })} />
                )}
              </label>
            );
          })}
          <span className={cn("rounded-md px-2 py-1 text-sm font-semibold",
            resultado === true ? "bg-red-50 text-red-800" : resultado === false ? "bg-green-50 text-green-800" : "bg-gray-100 text-gray-600")}>
            {resultado === true ? "Dispara: a regra vale para este caso" : resultado === false ? "Não dispara" : "Falta valor para decidir"}
          </span>
        </div>
      </div>
    </div>
  );
}
