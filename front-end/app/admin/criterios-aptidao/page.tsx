"use client";

/**
 * Regras de conduta por empresa (STC-1240).
 *
 * As particularidades de cada cliente que estavam só no artifact "Conduta ASO por Empresa", da Saúde: para cada
 * exame e alteração, se retém o ASO, se encaminha, se manda comunicado e em que tipo de exame. ADMIN e MEDICO
 * ajustam (`CONDUTA_ROLES`). Nada se apaga: desativar tira a regra da conduta e a mantém guardada, e cada
 * mudança fica no histórico com o antes e o depois.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  RiAddLine,
  RiCheckLine,
  RiCloseLine,
  RiEditLine,
  RiHistoryLine,
  RiInformationLine,
  RiMoreLine,
  RiSearchLine,
  RiSubtractLine,
} from "@remixicon/react";
import { toast } from "sonner";

import { AppSidebar } from "@/components/app-sidebar";
import { pedir, json } from "@/components/regras-conduta/api";
import { DadosEmpresa, EmpresaDialog, ObservacaoDialog } from "@/components/regras-conduta/dialogos-simples";
import { FormularioRegra } from "@/components/regras-conduta/formulario-regra";
import { HistoricoDialog } from "@/components/regras-conduta/historico-dialog";
import { PainelProtocolo } from "@/components/regras-conduta/painel-protocolo";
import { CONDUTA_ROLES, usePermissions } from "@/hooks/usePermissions";
import { RequireRole } from "@/components/require-role";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { SidebarInset, SidebarProvider, SidebarTrigger } from "@/components/ui/sidebar";
import UserDropdown from "@/components/user-dropdown";
import { API_ENDPOINTS } from "@/lib/config";
import { cn } from "@/lib/utils";
import {
  EmpresaDetalhe,
  EmpresaResumo,
  EntidadeHistorico,
  ObsEmpresa,
  PROTOCOLO_BRMED,
  RegraConduta,
  RegraEntrada,
  TIPOS_EXAME,
  TipoExame,
  TriEstado,
} from "@/types/conduta-regras";

const TODOS = "todos";

/**
 * Uma ação da regra (reter, encaminhar, comunicar) como etiqueta de três estados: pede, não pede, ou a empresa não
 * define (o médico decide). "Não define" não é o mesmo que "não" (refatoração de 09/12/2026).
 */
function Acao({ rotulo, valor }: { rotulo: string; valor: TriEstado }) {
  const titulo =
    valor === null ? `${rotulo}: a empresa não define, o médico decide` : `${rotulo}: ${valor ? "sim" : "não"}`;
  return (
    <span
      title={titulo}
      aria-label={titulo}
      className={cn(
        "inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium whitespace-nowrap",
        valor === true && "border-[#CFE5EA] bg-[#EEF6F8] text-[#007891]",
        valor === false && "border-transparent bg-gray-100 text-gray-500 line-through decoration-gray-400",
        valor === null && "border-dashed border-gray-300 text-gray-400",
      )}
    >
      {valor === true ? <RiCheckLine size={13} /> : valor === false ? <RiCloseLine size={13} /> : <RiSubtractLine size={13} />}
      {rotulo}
    </span>
  );
}

// Palavras curtas que não são sigla ("RADIOGRAFIA DE TÓRAX").
const CONECTIVOS = new Set(["A", "AO", "AS", "O", "OS", "E", "DE", "DA", "DO", "DAS", "DOS", "EM", "NA", "NO", "COM", "POR"]);

/** "CLÍNICO OCUPACIONAL" → "Clínico ocupacional"; siglas curtas ("ECG", "PSA", "TGO") ficam como vêm. */
function nomeExame(nome: string): string {
  const baixo = nome
    .split(/(\s+|\/)/)
    .map((p) => (/^[A-ZÀ-Ý0-9-]{1,3}$/.test(p) && !CONECTIVOS.has(p) ? p : p.toLowerCase()))
    .join("");
  return baixo.charAt(0).toUpperCase() + baixo.slice(1);
}

/** "09/12/2026": só o dia, sem hora nem autor (14/12/2026). */
function dataDoDia(iso: string | null | undefined): string {
  if (!iso) return "—";
  const data = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  return data.toLocaleDateString("pt-BR");
}

type FiltroRapido = "todas" | "reter" | "manual" | "pendentes";
const FILTROS: [FiltroRapido, string][] = [
  ["todas", "Todas"],
  ["reter", "Reter ASO"],
  ["manual", "Manual"],
  ["pendentes", "Pendentes"],
];
const doFiltro: Record<FiltroRapido, (r: RegraConduta) => boolean> = {
  todas: () => true,
  reter: (r) => r.reter_aso === true,
  manual: (r) => r.modo === "manual" && !r.pendente,
  pendentes: (r) => r.pendente,
};

/** Sem acento e minúsculo, para a busca achar "hemoglobina" em "HEMOGLOBINA" e "glicemia" em "GLICÊMIA". */
function normalizar(texto: string): string {
  return texto.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

const ATIVIDADE: Record<string, string> = {
  nr_10: "NR-10", nr_30: "NR-30", nr_33: "NR-33", nr_35: "NR-35", nr_37: "NR-37",
  condutor_ab: "condutor A/B", condutor_cde: "condutor C/D/E", operador_equipamento_pesado: "equipamento pesado",
};
const rotuloAtividade = (a: string) => ATIVIDADE[a] ?? a;

/** Empresa na lista lateral: nome, quantas regras e quando mudou. */
function ItemEmpresa({ ativo, nome, detalhe, qtd, apagado, onClick }: {
  ativo: boolean;
  nome: string;
  detalhe?: string;
  qtd?: number;
  apagado?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={ativo ? "page" : undefined}
      className={cn(
        "flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left transition-colors",
        ativo ? "bg-white text-gray-900 shadow" : "text-white/90 hover:bg-white/10",
        apagado && "opacity-60",
      )}
    >
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-semibold">{nome}</span>
        {detalhe && <span className={cn("block text-xs", ativo ? "text-gray-500" : "text-white/60")}>{detalhe}</span>}
      </span>
      {qtd !== undefined && (
        <span className={cn("text-xs tabular-nums", ativo ? "text-gray-500" : "text-white/60")}>{qtd}</span>
      )}
    </button>
  );
}

/** Menu "⋯" da linha: histórico e desativar/reativar (nada se apaga). */
function MenuLinha({ ativo, salvando, onHistorico, onAlternar }: {
  ativo: boolean;
  salvando: boolean;
  onHistorico: () => void;
  /** Sem ele (Auditor, STC-1374), o menu só tem o Histórico. */
  onAlternar?: () => void;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" title="Mais ações" aria-label="Mais ações">
          <RiMoreLine />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem onSelect={onHistorico}>
          <RiHistoryLine /> Histórico
        </DropdownMenuItem>
        {onAlternar && (
          <DropdownMenuItem disabled={salvando} onSelect={onAlternar}>
            {ativo ? "Desativar" : "Reativar"}
          </DropdownMenuItem>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export default function RegrasCondutaPage() {
  // Auditor (STC-1374): vê empresas, regras, observações e o protocolo, sem criar, editar nem desativar.
  const { somenteLeitura } = usePermissions();
  const [empresas, setEmpresas] = useState<EmpresaResumo[]>([]);
  const [empresaId, setEmpresaId] = useState<string | null>(null);
  const [detalhe, setDetalhe] = useState<EmpresaDetalhe | null>(null);
  const [carregando, setCarregando] = useState(true);

  const [busca, setBusca] = useState("");
  const [tipo, setTipo] = useState<string>(TODOS);
  const [mostrarDesativadas, setMostrarDesativadas] = useState(false);
  const [filtro, setFiltro] = useState<FiltroRapido>("todas");

  const [salvando, setSalvando] = useState(false);
  const [regraEmEdicao, setRegraEmEdicao] = useState<RegraConduta | null>(null);
  const [formularioAberto, setFormularioAberto] = useState(false);
  const [empresaDialog, setEmpresaDialog] = useState<"nova" | "editar" | null>(null);
  const [obsEmEdicao, setObsEmEdicao] = useState<ObsEmpresa | null>(null);
  const [obsDialogAberto, setObsDialogAberto] = useState(false);
  const [historico, setHistorico] = useState<{
    titulo: string;
    entidade?: EntidadeHistorico;
    registro_id?: string;
  } | null>(null);

  const carregarEmpresas = useCallback(async () => {
    const r = await pedir<{ empresas: EmpresaResumo[] }>(API_ENDPOINTS.CONDUTA_REGRAS_EMPRESAS);
    setEmpresas(r.empresas);
    return r.empresas;
  }, []);

  const carregarDetalhe = useCallback(async (id: string) => {
    setDetalhe(await pedir<EmpresaDetalhe>(API_ENDPOINTS.CONDUTA_REGRAS_EMPRESA(id)));
  }, []);

  useEffect(() => {
    carregarEmpresas()
      .then((lista) => {
        const doLink = new URLSearchParams(window.location.search).get("empresa");
        if (doLink === PROTOCOLO_BRMED) {
          setEmpresaId(PROTOCOLO_BRMED);
          return;
        }
        const inicial = lista.find((e) => e.id === doLink) ?? lista.find((e) => e.ativo) ?? lista[0];
        if (inicial) setEmpresaId(inicial.id);
      })
      .catch((e: Error) => toast.error(`Erro ao carregar as empresas: ${e.message}`))
      .finally(() => setCarregando(false));
  }, [carregarEmpresas]);

  useEffect(() => {
    if (!empresaId) return;
    setDetalhe(null);
    const url = new URL(window.location.href);
    url.searchParams.set("empresa", empresaId);
    window.history.replaceState(null, "", url);
    if (empresaId === PROTOCOLO_BRMED) return; // o painel do protocolo carrega o dele
    carregarDetalhe(empresaId).catch((e: Error) => toast.error(`Erro ao carregar as regras: ${e.message}`));
  }, [empresaId, carregarDetalhe]);

  /** Recarrega a empresa aberta e as contagens da lista depois de qualquer mudança. */
  const recarregar = useCallback(async () => {
    const empresa = empresaId && empresaId !== PROTOCOLO_BRMED ? empresaId : null;
    await Promise.all([empresa ? carregarDetalhe(empresa) : Promise.resolve(), carregarEmpresas()]);
  }, [empresaId, carregarDetalhe, carregarEmpresas]);

  const executar = async (acao: () => Promise<unknown>, sucesso: string) => {
    setSalvando(true);
    try {
      await acao();
      await recarregar();
      toast.success(sucesso);
      return true;
    } catch (e) {
      toast.error((e as Error).message);
      return false;
    } finally {
      setSalvando(false);
    }
  };

  const regrasDaBusca = useMemo(() => {
    if (!detalhe) return [];
    const termo = normalizar(busca.trim());
    return detalhe.regras.filter((r) => {
      if (!mostrarDesativadas && !r.ativo) return false;
      // Regra sem tipo (nulo) vale para todos, então aparece em qualquer filtro.
      if (tipo !== TODOS && r.tipos_exame !== null && !r.tipos_exame.includes(tipo as TipoExame)) return false;
      if (!termo) return true;
      return normalizar(`${r.exame} ${r.alteracao} ${r.referencia_gerada ?? r.referencia ?? ""} ${r.observacao ?? ""}`).includes(termo);
    });
  }, [detalhe, busca, tipo, mostrarDesativadas]);
  const regrasVisiveis = regrasDaBusca.filter(doFiltro[filtro]);

  const desativadas = detalhe?.regras.filter((r) => !r.ativo).length ?? 0;
  // Memorizado: o diálogo reinicia o formulário quando `inicial` muda, e um objeto novo a cada render apagaria o
  // que a pessoa está digitando.
  const empresaInicial = useMemo<DadosEmpresa | null>(
    () =>
      empresaDialog === "editar" && detalhe
        ? { nome: detalhe.nome, termo_reter: detalhe.termo_reter, ativo: detalhe.ativo }
        : null,
    [empresaDialog, detalhe],
  );
  const obsVisiveis = detalhe?.obs_gerais.filter((o) => mostrarDesativadas || o.ativo) ?? [];

  const salvarRegra = async (dados: RegraEntrada) => {
    if (!empresaId) return;
    const ok = await executar(
      () =>
        regraEmEdicao
          ? pedir(API_ENDPOINTS.CONDUTA_REGRAS_REGRA(regraEmEdicao.id), json("PATCH", dados))
          : pedir(API_ENDPOINTS.CONDUTA_REGRAS_NOVA_REGRA(empresaId), json("POST", dados)),
      regraEmEdicao ? "Regra atualizada" : "Regra criada",
    );
    if (ok) setFormularioAberto(false);
  };

  const alternarRegra = (regra: RegraConduta) =>
    executar(
      () => pedir(API_ENDPOINTS.CONDUTA_REGRAS_REGRA_ATIVO(regra.id), json("POST", { ativo: !regra.ativo })),
      regra.ativo ? "Regra desativada" : "Regra reativada",
    );

  const salvarEmpresa = async (dados: DadosEmpresa) => {
    let ok: boolean;
    if (empresaDialog === "nova") {
      let novoId: string | null = null;
      ok = await executar(async () => {
        const criada = await pedir<EmpresaResumo>(
          API_ENDPOINTS.CONDUTA_REGRAS_EMPRESAS,
          json("POST", { nome: dados.nome, termo_reter: dados.termo_reter }),
        );
        novoId = criada.id;
      }, "Empresa criada");
      if (ok && novoId) setEmpresaId(novoId);
    } else {
      if (!detalhe) return;
      ok = await executar(async () => {
        await pedir(
          API_ENDPOINTS.CONDUTA_REGRAS_EMPRESA(detalhe.id),
          json("PATCH", { nome: dados.nome, termo_reter: dados.termo_reter }),
        );
        if (dados.ativo !== detalhe.ativo) {
          await pedir(API_ENDPOINTS.CONDUTA_REGRAS_EMPRESA_ATIVO(detalhe.id), json("POST", { ativo: dados.ativo }));
        }
      }, "Empresa atualizada");
    }
    if (ok) setEmpresaDialog(null);
  };

  const salvarObs = async (texto: string) => {
    if (!empresaId) return;
    const ok = await executar(
      () =>
        obsEmEdicao
          ? pedir(API_ENDPOINTS.CONDUTA_REGRAS_OBS(obsEmEdicao.id), json("PATCH", { texto }))
          : pedir(API_ENDPOINTS.CONDUTA_REGRAS_NOVA_OBS(empresaId), json("POST", { texto })),
      obsEmEdicao ? "Observação atualizada" : "Observação criada",
    );
    if (ok) setObsDialogAberto(false);
  };

  const alternarObs = (obs: ObsEmpresa) =>
    executar(
      () => pedir(API_ENDPOINTS.CONDUTA_REGRAS_OBS_ATIVO(obs.id), json("POST", { ativo: !obs.ativo })),
      obs.ativo ? "Observação desativada" : "Observação reativada",
    );

  return (
    <RequireRole allowedRoles={CONDUTA_ROLES}>
      <SidebarProvider>
        <AppSidebar />
        <SidebarInset className="bg-sidebar min-w-0">
          <header className="flex h-16 shrink-0 items-center gap-2 px-4 md:px-6 lg:px-8 bg-sidebar text-sidebar-foreground">
            <SidebarTrigger className="-ms-2 text-sidebar-foreground" />
            <h1 className="text-lg font-semibold">Critérios de Aptidão</h1>
            <div className="ml-auto">
              <UserDropdown />
            </div>
          </header>

          <main className="p-4 md:p-6 lg:p-8">
            <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
              {/* Empresas: lista à esquerda, o Protocolo BR MED fixo no topo */}
              <aside className="lg:sticky lg:top-6 lg:w-56 shrink-0" aria-label="Empresas">
                <div className="flex items-center justify-between px-1 pb-2">
                  <span className="text-xs font-semibold uppercase tracking-wider text-white/60">Empresas</span>
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    className={cn("text-white hover:bg-white/10 hover:text-white", somenteLeitura && "hidden")}
                    title="Nova empresa"
                    aria-label="Nova empresa"
                    onClick={() => setEmpresaDialog("nova")}
                  >
                    <RiAddLine />
                  </Button>
                </div>
                {carregando ? (
                  <p className="px-1 text-sm text-white/70">Carregando...</p>
                ) : (
                  <nav className="space-y-1">
                    <ItemEmpresa
                      ativo={empresaId === PROTOCOLO_BRMED}
                      nome="Protocolo BR MED"
                      detalhe="Empresas sem regra própria"
                      onClick={() => setEmpresaId(PROTOCOLO_BRMED)}
                    />
                    <div className="mx-1 my-2 h-px bg-white/15" aria-hidden />
                    {empresas.map((e) => (
                      <ItemEmpresa
                        key={e.id}
                        ativo={e.id === empresaId}
                        nome={e.nome}
                        detalhe={!e.ativo ? "Desativada" : undefined}
                        qtd={e.regras_ativas}
                        apagado={!e.ativo}
                        onClick={() => setEmpresaId(e.id)}
                      />
                    ))}
                  </nav>
                )}
              </aside>

              <div className="min-w-0 flex-1 space-y-6">
                {empresaId === PROTOCOLO_BRMED && <PainelProtocolo somenteLeitura={somenteLeitura} />}

                {detalhe && (
                  <div className="bg-white rounded-xl shadow">
                    <div className="flex flex-wrap items-start justify-between gap-4 px-6 pt-5">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <h2 className="text-2xl font-bold text-gray-900">{detalhe.nome}</h2>
                          {!detalhe.ativo && <Badge variant="secondary">Desativada</Badge>}
                        </div>
                        <p className="mt-1 text-sm text-gray-600">
                          Termo para reter: <strong>{detalhe.termo_reter ?? "não informado"}</strong>
                          <span className="mx-2 text-gray-300">·</span>
                          Atualizada em {dataDoDia(detalhe.atualizado_em)}
                        </p>
                      </div>
                      <div className="flex gap-2">
                        <Button variant="outline" size="sm" onClick={() => setHistorico({ titulo: detalhe.nome })}>
                          <RiHistoryLine /> Histórico
                        </Button>
                        {!somenteLeitura && (
                          <>
                            <Button variant="outline" size="sm" onClick={() => setEmpresaDialog("editar")}>
                              <RiEditLine /> Editar empresa
                            </Button>
                            <Button
                              size="sm"
                              onClick={() => {
                                setRegraEmEdicao(null);
                                setFormularioAberto(true);
                              }}
                            >
                              <RiAddLine /> Nova regra
                            </Button>
                          </>
                        )}
                      </div>
                    </div>

                    <div className="mx-6 mt-4 flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg bg-gray-50 px-4 py-2.5 text-sm text-gray-600">
                      <span className="flex items-center gap-2">
                        <RiInformationLine size={16} className="text-gray-400" />
                        O que a empresa pede quando o exame vem alterado.
                      </span>
                      <span className="flex items-center gap-2 text-xs">
                        <Acao rotulo="pede" valor={true} />
                        <Acao rotulo="não pede" valor={false} />
                        <Acao rotulo="não define: o médico decide" valor={null} />
                      </span>
                    </div>

                    {/* Filtros */}
                    <div className="flex flex-wrap items-center gap-3 px-6 py-4">
                      <div className="relative w-full max-w-xs">
                        <RiSearchLine className="absolute left-2.5 top-1/2 -translate-y-1/2 text-gray-400" size={16} />
                        <Input
                          className="pl-8"
                          placeholder="Buscar exame ou alteração"
                          value={busca}
                          onChange={(e) => setBusca(e.target.value)}
                        />
                      </div>
                      <div className="inline-flex rounded-lg bg-gray-100 p-1" role="tablist" aria-label="Filtro rápido">
                        {FILTROS.map(([id, rotulo]) => (
                          <button
                            key={id}
                            type="button"
                            role="tab"
                            aria-selected={filtro === id}
                            onClick={() => setFiltro(id)}
                            className={cn(
                              "rounded-md px-3 py-1 text-sm transition-colors",
                              filtro === id ? "bg-white font-medium text-gray-900 shadow-sm" : "text-gray-600 hover:text-gray-900",
                            )}
                          >
                            {rotulo} <span className="text-gray-400">{regrasDaBusca.filter(doFiltro[id]).length}</span>
                          </button>
                        ))}
                      </div>
                      <div className="ml-auto flex items-center gap-3">
                        <Select value={tipo} onValueChange={setTipo}>
                          <SelectTrigger className="w-[240px]">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value={TODOS}>Todos os tipos de exame</SelectItem>
                            {TIPOS_EXAME.map((t) => (
                              <SelectItem key={t} value={t}>
                                {t}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                        <label className="flex items-center gap-2 text-sm text-gray-600 whitespace-nowrap">
                          <Checkbox
                            className="border-gray-400"
                            checked={mostrarDesativadas}
                            onCheckedChange={(marcado) => setMostrarDesativadas(marcado === true)}
                          />
                          Desativadas ({desativadas})
                        </label>
                      </div>
                    </div>

                    <div className="overflow-x-auto border-t">
                      <table className="w-full text-sm">
                        <thead>
                          <tr className="border-b">
                            {["Exame", "Alteração", "Conduta", "Aplica-se a", "Critério / observação", ""].map((t) => (
                              <th
                                key={t}
                                className="px-4 py-3 text-left text-xs font-medium uppercase tracking-wide text-gray-500 whitespace-nowrap first:pl-6"
                              >
                                {t}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-gray-100">
                          {regrasVisiveis.map((r) => (
                            <tr key={r.id} className={cn("align-top hover:bg-gray-50/60", !r.ativo && "bg-gray-50 text-gray-400")}>
                              <td className="py-3.5 pl-6 pr-4 font-semibold text-gray-900 min-w-[140px]">
                                {nomeExame(r.exame)}
                                {!r.ativo && (
                                  <Badge variant="secondary" className="ml-2">
                                    Desativada
                                  </Badge>
                                )}
                              </td>
                              <td className="px-4 py-3.5 min-w-[160px] text-gray-700">
                                {r.alteracao}
                                {r.escopo && <div className="mt-1 text-xs text-gray-500">Escopo: {r.escopo}</div>}
                              </td>
                              <td className="px-4 py-3.5">
                                <div className="flex gap-1.5">
                                  <Acao rotulo="Reter" valor={r.reter_aso} />
                                  <Acao rotulo="Encaminhar" valor={r.encaminhar} />
                                  <Acao rotulo="Comunicar" valor={r.comunicado} />
                                  {r.avaliar_individualmente && (
                                    <span className="inline-flex items-center rounded-md bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800">
                                      Avaliar individualmente
                                    </span>
                                  )}
                                </div>
                                {r.termo && <div className="mt-1 text-xs text-gray-500">{r.termo}</div>}
                              </td>
                              <td className="px-4 py-3.5 min-w-[110px] text-gray-700">
                                {r.tipos_exame ? r.tipos_exame.join(", ") : <span className="text-gray-500">Todos</span>}
                                {r.atividades && (
                                  <div className="mt-0.5 text-xs text-gray-500">Só {r.atividades.map(rotuloAtividade).join(", ")}</div>
                                )}
                              </td>
                              <td className="px-4 py-3.5 min-w-[200px] max-w-[320px] text-gray-700">
                                {r.pendente ? (
                                  <Badge variant="secondary" className="mb-1 bg-red-50 text-red-800">Pendente: sem critério</Badge>
                                ) : (
                                  r.modo === "manual" && (
                                    <Badge variant="secondary" className="mb-1 bg-amber-50 text-amber-900">Manual: o médico confere</Badge>
                                  )
                                )}
                                {(r.referencia_gerada ?? r.referencia) && (
                                  <div className="text-gray-900">{r.referencia_gerada ?? r.referencia}</div>
                                )}
                                {r.observacao && <div className="mt-0.5 text-xs text-gray-500">{r.observacao}</div>}
                              </td>
                              <td className="py-3 pl-2 pr-4 whitespace-nowrap text-right">
                                <Button
                                  variant="ghost"
                                  size="icon-sm"
                                  className={cn(somenteLeitura && "hidden")}
                                  title="Editar"
                                  aria-label="Editar regra"
                                  onClick={() => {
                                    setRegraEmEdicao(r);
                                    setFormularioAberto(true);
                                  }}
                                >
                                  <RiEditLine />
                                </Button>
                                <MenuLinha
                                  ativo={r.ativo}
                                  salvando={salvando}
                                  onHistorico={() =>
                                    setHistorico({
                                      titulo: `${r.exame}: ${r.alteracao}`,
                                      entidade: "regra",
                                      registro_id: String(r.id),
                                    })
                                  }
                                  onAlternar={somenteLeitura ? undefined : () => alternarRegra(r)}
                                />
                              </td>
                            </tr>
                          ))}
                          {regrasVisiveis.length === 0 && (
                            <tr>
                              <td colSpan={6} className="px-4 py-8 text-center text-gray-500">
                                Nenhuma regra com esses filtros.
                              </td>
                            </tr>
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {detalhe && (
                  <div className="bg-white rounded-xl shadow">
                    <div className="flex items-center justify-between px-6 pt-5 pb-2">
                      <h3 className="text-base font-semibold text-gray-900">Observações gerais</h3>
                      <Button
                        size="sm"
                        variant="ghost"
                        className={cn(somenteLeitura && "hidden")}
                        onClick={() => {
                          setObsEmEdicao(null);
                          setObsDialogAberto(true);
                        }}
                      >
                        <RiAddLine /> Nova observação
                      </Button>
                    </div>
                    <ul className="px-6 pb-4">
                      {obsVisiveis.map((o) => (
                        <li
                          key={o.id}
                          className={cn("flex items-start gap-3 py-2 text-sm text-gray-700", !o.ativo && "text-gray-400")}
                        >
                          <span className="mt-2 size-1.5 shrink-0 rounded-full bg-gray-400" aria-hidden />
                          <p className="flex-1 whitespace-pre-line">{o.texto}</p>
                          <div className="flex shrink-0 items-start">
                            <Button
                              variant="ghost"
                              size="icon-sm"
                              className={cn(somenteLeitura && "hidden")}
                              title="Editar"
                              aria-label="Editar observação"
                              onClick={() => {
                                setObsEmEdicao(o);
                                setObsDialogAberto(true);
                              }}
                            >
                              <RiEditLine />
                            </Button>
                            <MenuLinha
                              ativo={o.ativo}
                              salvando={salvando}
                              onHistorico={() =>
                                setHistorico({ titulo: "Observação geral", entidade: "observacao", registro_id: String(o.id) })
                              }
                              onAlternar={somenteLeitura ? undefined : () => alternarObs(o)}
                            />
                          </div>
                        </li>
                      ))}
                      {obsVisiveis.length === 0 && (
                        <li className="py-4 text-center text-sm text-gray-500">Nenhuma observação geral.</li>
                      )}
                    </ul>
                  </div>
                )}
              </div>
            </div>
          </main>
        </SidebarInset>
      </SidebarProvider>

      <FormularioRegra
        aberto={formularioAberto}
        regra={regraEmEdicao}
        empresaNome={detalhe?.nome ?? ""}
        salvando={salvando}
        onFechar={() => setFormularioAberto(false)}
        onSalvar={salvarRegra}
      />
      <EmpresaDialog
        aberto={empresaDialog !== null}
        inicial={empresaInicial}
        salvando={salvando}
        onFechar={() => setEmpresaDialog(null)}
        onSalvar={salvarEmpresa}
      />
      <ObservacaoDialog
        aberto={obsDialogAberto}
        inicial={obsEmEdicao?.texto ?? null}
        salvando={salvando}
        onFechar={() => setObsDialogAberto(false)}
        onSalvar={salvarObs}
      />
      {detalhe && (
        <HistoricoDialog
          aberto={historico !== null}
          titulo={historico?.titulo ?? ""}
          filtro={{ empresa_id: detalhe.id, entidade: historico?.entidade, registro_id: historico?.registro_id }}
          onFechar={() => setHistorico(null)}
        />
      )}
    </RequireRole>
  );
}
