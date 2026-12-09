"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { API_ENDPOINTS } from "@/lib/config";
import { cn } from "@/lib/utils";
import {
  CatalogoCriterio,
  Condicao,
  RegraConduta,
  RegraEntrada,
  TIPOS_EXAME,
  TipoExame,
  TriEstado,
} from "@/types/conduta-regras";
import { pedir } from "./api";
import { CriterioEditor } from "./criterio-editor";

const VAZIA: RegraEntrada = {
  exame: "",
  alteracao: "",
  reter_aso: null,
  encaminhar: null,
  comunicado: null,
  avaliar_individualmente: null,
  referencia: null,
  observacao: null,
  tipos_exame: null,
  escopo: null,
  termo: null,
  condicao: null,
  atividades: null,
  campos_manuais: null,
};

type Modo = "automatica" | "manual";
// Achado da regra manual: os dois valores especiais e os do catálogo (exame inteiro ou um achado dele).
const PELO_NOME = "__pelo_nome__";
const SO_ALERTA = "__so_alerta__";

/** O catálogo do critério muda só com deploy: carrega uma vez por página. */
let catalogoEmCache: Promise<CatalogoCriterio> | null = null;
function carregarCatalogo(): Promise<CatalogoCriterio> {
  catalogoEmCache ??= pedir<CatalogoCriterio>(API_ENDPOINTS.CONDUTA_REGRAS_CRITERIO_CATALOGO).catch((e) => {
    catalogoEmCache = null;
    throw e;
  });
  return catalogoEmCache;
}

/** Sim / Não / Não define. "Não define" grava nulo: a empresa não diz, e o médico decide. */
export function SeletorTriEstado({
  id,
  valor,
  onChange,
}: {
  id: string;
  valor: TriEstado;
  onChange: (valor: TriEstado) => void;
}) {
  const opcoes: { rotulo: string; valor: TriEstado }[] = [
    { rotulo: "Sim", valor: true },
    { rotulo: "Não", valor: false },
    { rotulo: "Não define", valor: null },
  ];
  return (
    <div id={id} role="radiogroup" className="inline-flex rounded-md border bg-white p-0.5">
      {opcoes.map((o) => (
        <button
          key={o.rotulo}
          type="button"
          role="radio"
          aria-checked={valor === o.valor}
          onClick={() => onChange(o.valor)}
          className={cn(
            "px-3 py-1 text-sm rounded-[5px] transition-colors whitespace-nowrap",
            valor === o.valor ? "bg-gray-900 text-white" : "text-gray-600 hover:bg-gray-100",
          )}
        >
          {o.rotulo}
        </button>
      ))}
    </div>
  );
}

/** Texto vazio vira nulo, que é como o back guarda "sem valor". */
function textoOuNulo(valor: string): string | null {
  const t = valor.trim();
  return t ? t : null;
}

export function FormularioRegra({
  aberto,
  regra,
  empresaNome,
  salvando,
  onFechar,
  onSalvar,
}: {
  aberto: boolean;
  /** Regra em edição; `null` = nova regra. */
  regra: RegraConduta | null;
  empresaNome: string;
  salvando: boolean;
  onFechar: () => void;
  onSalvar: (dados: RegraEntrada) => void;
}) {
  const [dados, setDados] = useState<RegraEntrada>(VAZIA);
  const [catalogo, setCatalogo] = useState<CatalogoCriterio | null>(null);
  const [erroCatalogo, setErroCatalogo] = useState<string | null>(null);
  const [modo, setModo] = useState<Modo>("automatica");
  const [condicao, setCondicao] = useState<Condicao | null>(null);
  const [textoGerado, setTextoGerado] = useState("");

  useEffect(() => {
    if (!aberto || catalogo) return;
    carregarCatalogo().then(setCatalogo, (e: Error) => setErroCatalogo(e.message));
  }, [aberto, catalogo]);

  useEffect(() => {
    if (!aberto) return;
    // Regra nova nasce automática; a que já existe abre no modo dela.
    setModo(regra && !regra.condicao ? "manual" : "automatica");
    setCondicao(regra?.condicao ?? null);
    setTextoGerado(regra?.referencia_gerada ?? "");
    setDados(
      regra
        ? {
            exame: regra.exame,
            alteracao: regra.alteracao,
            reter_aso: regra.reter_aso,
            encaminhar: regra.encaminhar,
            comunicado: regra.comunicado,
            avaliar_individualmente: regra.avaliar_individualmente,
            referencia: regra.referencia,
            observacao: regra.observacao,
            tipos_exame: regra.tipos_exame,
            escopo: regra.escopo,
            termo: regra.termo,
            condicao: regra.condicao,
            atividades: regra.atividades,
            campos_manuais: regra.campos_manuais,
          }
        : VAZIA,
    );
  }, [aberto, regra]);

  const mudar = <K extends keyof RegraEntrada>(campo: K, valor: RegraEntrada[K]) =>
    setDados((atual) => ({ ...atual, [campo]: valor }));

  const todosOsTipos = dados.tipos_exame === null;
  const alternarTipo = (tipo: TipoExame, marcado: boolean) => {
    const atuais = dados.tipos_exame ?? [];
    const novos = marcado ? [...atuais, tipo] : atuais.filter((t) => t !== tipo);
    // Na ordem da lista; todos marcados é o mesmo que "todos os tipos" (nulo).
    const ordenados = TIPOS_EXAME.filter((t) => novos.includes(t));
    mudar("tipos_exame", ordenados.length === TIPOS_EXAME.length ? null : ordenados);
  };

  const semTipo = dados.tipos_exame !== null && dados.tipos_exame.length === 0;
  const semCriterio = modo === "automatica" && condicao === null;
  const podeSalvar =
    dados.exame.trim() !== "" && dados.alteracao.trim() !== "" && !semTipo && !semCriterio && !!catalogo && !salvando;

  const alternarAtividade = (atividade: string, marcado: boolean) => {
    const atuais = dados.atividades ?? [];
    const novas = marcado ? [...atuais, atividade] : atuais.filter((a) => a !== atividade);
    mudar("atividades", novas.length ? novas : null);
  };

  // O achado gravado aparece como a opção do catálogo com os mesmos campos.
  const achadoAtual =
    dados.campos_manuais === null
      ? PELO_NOME
      : dados.campos_manuais.length === 0
        ? SO_ALERTA
        : (catalogo?.achados_manuais.find(
            (a) => a.campos.length === dados.campos_manuais!.length && a.campos.every((c) => dados.campos_manuais!.includes(c)),
          )?.id ?? PELO_NOME);
  const escolherAchado = (id: string) =>
    mudar(
      "campos_manuais",
      id === PELO_NOME ? null : id === SO_ALERTA ? [] : (catalogo?.achados_manuais.find((a) => a.id === id)?.campos ?? null),
    );

  const salvar = () => {
    const automatica = modo === "automatica";
    onSalvar({
      ...dados,
      exame: dados.exame.trim(),
      alteracao: dados.alteracao.trim(),
      // Com critério, o back grava a referência gerada dele; sem, a referência é só texto para o médico.
      condicao: automatica ? condicao : null,
      referencia: automatica ? textoGerado || null : textoOuNulo(dados.referencia ?? ""),
      campos_manuais: automatica ? null : dados.campos_manuais,
      observacao: textoOuNulo(dados.observacao ?? ""),
      escopo: textoOuNulo(dados.escopo ?? ""),
      termo: textoOuNulo(dados.termo ?? ""),
    });
  };

  return (
    <Dialog open={aberto} onOpenChange={(abrir) => !abrir && onFechar()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-[900px]">
        <DialogHeader>
          <DialogTitle>{regra ? "Editar regra" : "Nova regra"}</DialogTitle>
          <DialogDescription>
            {empresaNome}. &quot;Não define&quot; significa que a regra da empresa não diz nada sobre o ponto, e o
            médico decide.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="regra-exame">Exame</Label>
              <Input id="regra-exame" value={dados.exame} onChange={(e) => mudar("exame", e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="regra-alteracao">Alteração</Label>
              <Input
                id="regra-alteracao"
                value={dados.alteracao}
                onChange={(e) => mudar("alteracao", e.target.value)}
              />
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            {(
              [
                ["reter_aso", "Reter ASO"],
                ["encaminhar", "Encaminhar"],
                ["comunicado", "Comunicado"],
                ["avaliar_individualmente", "Avaliar individualmente"],
              ] as const
            ).map(([campo, rotulo]) => (
              <div key={campo} className="flex items-center justify-between gap-3 rounded-md border px-3 py-2">
                <Label htmlFor={`regra-${campo}`}>{rotulo}</Label>
                <SeletorTriEstado
                  id={`regra-${campo}`}
                  valor={dados[campo]}
                  onChange={(valor) => mudar(campo, valor)}
                />
              </div>
            ))}
          </div>

          <div className="space-y-2">
            <Label>Tipos de exame</Label>
            <div className="flex flex-wrap gap-x-5 gap-y-2 rounded-md border px-3 py-2">
              <label className="flex items-center gap-2 text-sm font-medium">
                <Checkbox
                  className="border-gray-400"
                  checked={todosOsTipos}
                  onCheckedChange={(marcado) => mudar("tipos_exame", marcado === true ? null : [])}
                />
                Todos
              </label>
              {TIPOS_EXAME.map((tipo) => (
                <label key={tipo} className="flex items-center gap-2 text-sm">
                  <Checkbox
                    className="border-gray-400"
                    checked={todosOsTipos || (dados.tipos_exame ?? []).includes(tipo)}
                    disabled={todosOsTipos}
                    onCheckedChange={(marcado) => alternarTipo(tipo, marcado === true)}
                  />
                  {tipo}
                </label>
              ))}
            </div>
            {/* Linha reservada: o aviso aparecer não empurra o formulário para baixo do clique. */}
            <p className="min-h-4 text-xs text-red-600">
              {semTipo && "Marque pelo menos um tipo de exame, ou \"Todos\"."}
            </p>
          </div>

          <div className="space-y-3 rounded-md border p-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <Label>Como a regra é avaliada</Label>
              <div role="radiogroup" className="inline-flex rounded-md border bg-white p-0.5">
                {(
                  [
                    ["automatica", "Automática (critério)"],
                    ["manual", "Manual (o médico confere)"],
                  ] as const
                ).map(([valor, rotulo]) => (
                  <button
                    key={valor}
                    type="button"
                    role="radio"
                    aria-checked={modo === valor}
                    onClick={() => setModo(valor)}
                    className={cn(
                      "px-3 py-1 text-sm rounded-[5px] transition-colors whitespace-nowrap",
                      modo === valor ? "bg-gray-900 text-white" : "text-gray-600 hover:bg-gray-100",
                    )}
                  >
                    {rotulo}
                  </button>
                ))}
              </div>
            </div>
            {regra?.pendente && modo === "manual" && (
              <p className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-800">
                Pendente: a referência abaixo foi digitada e o ProntuAI não a compara. Monte o critério em
                &quot;Automática&quot; ou escolha o achado que a regra cobre.
              </p>
            )}
            {erroCatalogo && <p className="text-sm text-red-700">Não foi possível carregar os campos: {erroCatalogo}</p>}
            {!catalogo && !erroCatalogo && <p className="text-sm text-gray-500">Carregando os campos...</p>}
            {catalogo && modo === "automatica" && (
              <CriterioEditor
                key={regra?.id ?? "nova"}
                catalogo={catalogo}
                inicial={regra?.condicao ?? null}
                onChange={(c, texto) => {
                  setCondicao(c);
                  setTextoGerado(texto);
                }}
              />
            )}
            {catalogo && modo === "manual" && (
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-1">
                  <Label htmlFor="regra-achado">Achado do exame que a regra cobre</Label>
                  <select
                    id="regra-achado"
                    className="h-9 w-full rounded-md border border-gray-300 bg-white px-2 text-sm"
                    value={achadoAtual}
                    onChange={(e) => escolherAchado(e.target.value)}
                  >
                    <option value={PELO_NOME}>Pelo nome do exame (como antes)</option>
                    <option value={SO_ALERTA}>Sem campo: só alerta ao médico</option>
                    {catalogo.achados_manuais.map((a) => (
                      <option key={a.id} value={a.id}>{a.nome}</option>
                    ))}
                  </select>
                  <p className="text-xs text-gray-500">O alerta só aparece ao médico quando esse achado está no laudo.</p>
                </div>
                <div className="space-y-1">
                  <Label htmlFor="regra-referencia">Referência (só texto, o médico confere)</Label>
                  <Input
                    id="regra-referencia"
                    value={dados.referencia ?? ""}
                    onChange={(e) => mudar("referencia", e.target.value)}
                  />
                </div>
              </div>
            )}
          </div>

          {catalogo && (
            <div className="space-y-2">
              <Label>Só para atividade crítica (nenhuma marcada = qualquer)</Label>
              <div className="flex flex-wrap gap-x-5 gap-y-2 rounded-md border px-3 py-2">
                {catalogo.atividades.map(([id, nome]) => (
                  <label key={id} className="flex items-center gap-2 text-sm">
                    <Checkbox
                      className="border-gray-400"
                      checked={(dados.atividades ?? []).includes(id)}
                      onCheckedChange={(marcado) => alternarAtividade(id, marcado === true)}
                    />
                    {nome}
                  </label>
                ))}
              </div>
            </div>
          )}

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="regra-escopo">Escopo (texto do cliente)</Label>
              <Input
                id="regra-escopo"
                placeholder="Ex.: NR-33/NR-35. Vazio = qualquer atividade"
                value={dados.escopo ?? ""}
                onChange={(e) => mudar("escopo", e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="regra-termo">Termo da regra</Label>
              <Input
                id="regra-termo"
                placeholder="Ex.: Não liberar. Vazio = o da empresa"
                value={dados.termo ?? ""}
                onChange={(e) => mudar("termo", e.target.value)}
              />
            </div>
          </div>

          <div className="space-y-1">
            <Label htmlFor="regra-observacao">
              Orientação ao médico <span className="font-normal text-gray-500">(texto livre; não entra na comparação)</span>
            </Label>
            <Textarea
              id="regra-observacao"
              rows={3}
              value={dados.observacao ?? ""}
              onChange={(e) => mudar("observacao", e.target.value)}
            />
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={onFechar} disabled={salvando}>
            Cancelar
          </Button>
          <Button onClick={salvar} disabled={!podeSalvar}>
            {salvando ? "Salvando..." : "Salvar"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
