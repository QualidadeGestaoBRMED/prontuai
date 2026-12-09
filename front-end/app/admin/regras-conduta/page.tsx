"use client";

/**
 * Regras de conduta por empresa (STC-1240).
 *
 * As particularidades de cada cliente que estavam só no artifact "Conduta ASO por Empresa", da Saúde: para cada
 * exame e alteração, se retém o ASO, se encaminha, se manda comunicado e em que tipo de exame. ADMIN, MANAGER e
 * MEDICO ajustam (`CONDUTA_ROLES`). Nada se apaga: desativar tira a regra da conduta e a mantém guardada, e cada
 * mudança fica no histórico com o antes e o depois.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { RiAddLine, RiEditLine, RiHistoryLine, RiSearchLine } from "@remixicon/react";
import { toast } from "sonner";

import { AppSidebar } from "@/components/app-sidebar";
import { pedir, json, dataHora } from "@/components/regras-conduta/api";
import { DadosEmpresa, EmpresaDialog, ObservacaoDialog } from "@/components/regras-conduta/dialogos-simples";
import { FormularioRegra } from "@/components/regras-conduta/formulario-regra";
import { HistoricoDialog } from "@/components/regras-conduta/historico-dialog";
import { PainelProtocolo } from "@/components/regras-conduta/painel-protocolo";
import { RequireRole } from "@/components/require-role";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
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

function Marca({ valor }: { valor: TriEstado }) {
  if (valor === null) return <span className="text-gray-400" title="A empresa não define">—</span>;
  return (
    <span className={cn("font-medium", valor ? "text-gray-900" : "text-gray-500")}>{valor ? "Sim" : "Não"}</span>
  );
}

/** Sem acento e minúsculo, para a busca achar "hemoglobina" em "HEMOGLOBINA" e "glicemia" em "GLICÊMIA". */
function normalizar(texto: string): string {
  return texto.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

const ATIVIDADE: Record<string, string> = {
  nr_10: "NR-10", nr_30: "NR-30", nr_33: "NR-33", nr_35: "NR-35", nr_37: "NR-37",
  condutor_ab: "condutor A/B", condutor_cde: "condutor C/D/E", operador_equipamento_pesado: "equipamento pesado",
};
const rotuloAtividade = (a: string) => ATIVIDADE[a] ?? a;

export default function RegrasCondutaPage() {
  const [empresas, setEmpresas] = useState<EmpresaResumo[]>([]);
  const [empresaId, setEmpresaId] = useState<string | null>(null);
  const [detalhe, setDetalhe] = useState<EmpresaDetalhe | null>(null);
  const [carregando, setCarregando] = useState(true);

  const [busca, setBusca] = useState("");
  const [tipo, setTipo] = useState<string>(TODOS);
  const [mostrarDesativadas, setMostrarDesativadas] = useState(false);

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

  const regrasVisiveis = useMemo(() => {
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
    <RequireRole allowedRoles={["ADMIN", "MANAGER", "MEDICO"]}>
      <SidebarProvider>
        <AppSidebar />
        <SidebarInset className="bg-sidebar">
          <header className="flex h-16 shrink-0 items-center gap-2 px-4 md:px-6 lg:px-8 bg-sidebar text-sidebar-foreground">
            <SidebarTrigger className="-ms-2 text-sidebar-foreground" />
            <h1 className="text-lg font-semibold">Regras de Conduta</h1>
            <div className="ml-auto">
              <UserDropdown />
            </div>
          </header>

          <main className="p-4 md:p-6 lg:p-8 space-y-6">
            <div>
              <h2 className="text-2xl font-bold text-white">Regras de conduta por empresa</h2>
              <p className="text-sm text-white/80 mt-1 max-w-3xl">
                O que cada cliente pede quando um exame vem alterado: reter o ASO, encaminhar, mandar comunicado. Um
                traço (—) quer dizer que a regra da empresa não define o ponto, e o médico decide. As empresas com
                coordenação BR MED seguem o protocolo da BR MED: os limites e fluxos dele ficam em Protocolo BR MED.
              </p>
            </div>

            {/* Empresas */}
            <div className="flex flex-wrap items-center gap-2">
              {carregando && <span className="text-sm text-white/70">Carregando...</span>}
              {!carregando && (
                <button
                  type="button"
                  onClick={() => setEmpresaId(PROTOCOLO_BRMED)}
                  className={cn(
                    "rounded-full border px-4 py-1.5 text-sm transition-colors",
                    empresaId === PROTOCOLO_BRMED
                      ? "bg-white text-gray-900 border-white"
                      : "border-white/30 text-white/90 hover:bg-white/10",
                  )}
                >
                  Protocolo BR MED
                </button>
              )}
              {!carregando && <span className="mx-1 h-5 w-px bg-white/30" aria-hidden />}
              {empresas.map((e) => (
                <button
                  key={e.id}
                  type="button"
                  onClick={() => setEmpresaId(e.id)}
                  className={cn(
                    "rounded-full border px-4 py-1.5 text-sm transition-colors",
                    e.id === empresaId
                      ? "bg-white text-gray-900 border-white"
                      : "border-white/30 text-white/90 hover:bg-white/10",
                    !e.ativo && "opacity-60",
                  )}
                >
                  {e.nome}
                  <span className="ml-2 text-xs opacity-70">{e.regras_ativas}</span>
                  {!e.ativo && <span className="ml-1 text-xs">(desativada)</span>}
                </button>
              ))}
              <Button
                size="sm"
                variant="outline"
                className="rounded-full"
                onClick={() => setEmpresaDialog("nova")}
              >
                <RiAddLine /> Nova empresa
              </Button>
            </div>

            {empresaId === PROTOCOLO_BRMED && <PainelProtocolo />}

            {detalhe && (
              <div className="bg-white rounded-lg shadow">
                <div className="flex flex-wrap items-start justify-between gap-4 border-b px-6 py-4">
                  <div>
                    <div className="flex items-center gap-2">
                      <h3 className="text-xl font-semibold text-gray-900">{detalhe.nome}</h3>
                      {!detalhe.ativo && <Badge variant="secondary">Desativada</Badge>}
                    </div>
                    <p className="text-sm text-gray-600 mt-1">
                      Termo para reter: <strong>{detalhe.termo_reter ?? "não informado"}</strong>
                      <span className="mx-2 text-gray-300">|</span>
                      Atualizada em {dataHora(detalhe.atualizado_em)}
                      {detalhe.atualizado_por_email ? ` por ${detalhe.atualizado_por_email}` : ""}
                    </p>
                  </div>
                  <div className="flex gap-2">
                    <Button variant="outline" size="sm" onClick={() => setHistorico({ titulo: detalhe.nome })}>
                      <RiHistoryLine /> Histórico
                    </Button>
                    <Button variant="outline" size="sm" onClick={() => setEmpresaDialog("editar")}>
                      <RiEditLine /> Editar empresa
                    </Button>
                  </div>
                </div>

                {/* Filtros */}
                <div className="flex flex-wrap items-center gap-3 px-6 py-3 border-b bg-gray-50">
                  <div className="relative w-full max-w-xs">
                    <RiSearchLine className="absolute left-2.5 top-1/2 -translate-y-1/2 text-gray-400" size={16} />
                    <Input
                      className="pl-8 bg-white"
                      placeholder="Buscar exame ou alteração"
                      value={busca}
                      onChange={(e) => setBusca(e.target.value)}
                    />
                  </div>
                  <Select value={tipo} onValueChange={setTipo}>
                    <SelectTrigger className="w-[210px] bg-white">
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
                  <label className="flex items-center gap-2 text-sm text-gray-700">
                    <Checkbox
                      className="border-gray-400"
                      checked={mostrarDesativadas}
                      onCheckedChange={(marcado) => setMostrarDesativadas(marcado === true)}
                    />
                    Mostrar desativadas ({desativadas})
                  </label>
                  <span className="text-sm text-gray-500">{regrasVisiveis.length} regras</span>
                  <Button
                    size="sm"
                    className="ml-auto"
                    onClick={() => {
                      setRegraEmEdicao(null);
                      setFormularioAberto(true);
                    }}
                  >
                    <RiAddLine /> Nova regra
                  </Button>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead className="bg-gray-50 border-b">
                      <tr>
                        {["Exame", "Alteração", "Reter ASO", "Encaminhar", "Comunicado", "Tipos de exame", "Referência / observação", ""].map(
                          (t) => (
                            <th
                              key={t}
                              className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase whitespace-nowrap"
                            >
                              {t}
                            </th>
                          ),
                        )}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-200">
                      {regrasVisiveis.map((r) => (
                        <tr key={r.id} className={cn("align-top", !r.ativo && "bg-gray-50 text-gray-400")}>
                          <td className="px-4 py-3 font-medium text-gray-900 min-w-[160px]">
                            {r.exame}
                            {!r.ativo && (
                              <Badge variant="secondary" className="ml-2">
                                Desativada
                              </Badge>
                            )}
                          </td>
                          <td className="px-4 py-3 min-w-[200px]">
                            {r.alteracao}
                            {r.escopo && <div className="mt-1 text-xs text-gray-500">Escopo: {r.escopo}</div>}
                            {r.avaliar_individualmente && (
                              <div className="mt-1 text-xs text-amber-700">Avaliar individualmente</div>
                            )}
                          </td>
                          <td className="px-4 py-3 whitespace-nowrap">
                            <Marca valor={r.reter_aso} />
                            {r.termo && <div className="text-xs text-gray-500">{r.termo}</div>}
                          </td>
                          <td className="px-4 py-3">
                            <Marca valor={r.encaminhar} />
                          </td>
                          <td className="px-4 py-3">
                            <Marca valor={r.comunicado} />
                          </td>
                          <td className="px-4 py-3 min-w-[140px] text-gray-700">
                            {r.tipos_exame ? r.tipos_exame.join(", ") : <span className="text-gray-400">Todos</span>}
                            {r.atividades && (
                              <div className="mt-1 text-xs text-gray-500">Só {r.atividades.map(rotuloAtividade).join(", ")}</div>
                            )}
                          </td>
                          <td className="px-4 py-3 min-w-[220px] max-w-[360px] text-gray-700">
                            {r.pendente ? (
                              <Badge variant="secondary" className="mb-1 bg-red-50 text-red-800">Pendente: sem critério</Badge>
                            ) : (
                              r.modo === "manual" && (
                                <Badge variant="secondary" className="mb-1 bg-amber-50 text-amber-900">Manual: o médico confere</Badge>
                              )
                            )}
                            {(r.referencia_gerada ?? r.referencia) && (
                              <div className="font-medium">{r.referencia_gerada ?? r.referencia}</div>
                            )}
                            {r.observacao && <div className="text-xs text-gray-500 mt-0.5">{r.observacao}</div>}
                          </td>
                          <td className="px-4 py-3 whitespace-nowrap text-right">
                            <Button
                              variant="ghost"
                              size="icon-sm"
                              title="Editar"
                              onClick={() => {
                                setRegraEmEdicao(r);
                                setFormularioAberto(true);
                              }}
                            >
                              <RiEditLine />
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon-sm"
                              title="Histórico"
                              onClick={() =>
                                setHistorico({
                                  titulo: `${r.exame}: ${r.alteracao}`,
                                  entidade: "regra",
                                  registro_id: String(r.id),
                                })
                              }
                            >
                              <RiHistoryLine />
                            </Button>
                            <Button
                              variant="ghost"
                              size="sm"
                              disabled={salvando}
                              onClick={() => alternarRegra(r)}
                            >
                              {r.ativo ? "Desativar" : "Reativar"}
                            </Button>
                          </td>
                        </tr>
                      ))}
                      {regrasVisiveis.length === 0 && (
                        <tr>
                          <td colSpan={8} className="px-4 py-8 text-center text-gray-500">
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
              <div className="bg-white rounded-lg shadow">
                <div className="flex items-center justify-between border-b px-6 py-4">
                  <h3 className="text-base font-semibold text-gray-900">Observações gerais</h3>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      setObsEmEdicao(null);
                      setObsDialogAberto(true);
                    }}
                  >
                    <RiAddLine /> Nova observação
                  </Button>
                </div>
                <ol className="divide-y">
                  {obsVisiveis.map((o) => (
                    <li key={o.id} className={cn("flex gap-4 px-6 py-3 text-sm", !o.ativo && "bg-gray-50 text-gray-400")}>
                      <p className="flex-1 whitespace-pre-line">{o.texto}</p>
                      <div className="flex shrink-0 items-start gap-1">
                        <Button
                          variant="ghost"
                          size="icon-sm"
                          title="Editar"
                          onClick={() => {
                            setObsEmEdicao(o);
                            setObsDialogAberto(true);
                          }}
                        >
                          <RiEditLine />
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon-sm"
                          title="Histórico"
                          onClick={() =>
                            setHistorico({ titulo: "Observação geral", entidade: "observacao", registro_id: String(o.id) })
                          }
                        >
                          <RiHistoryLine />
                        </Button>
                        <Button variant="ghost" size="sm" disabled={salvando} onClick={() => alternarObs(o)}>
                          {o.ativo ? "Desativar" : "Reativar"}
                        </Button>
                      </div>
                    </li>
                  ))}
                  {obsVisiveis.length === 0 && (
                    <li className="px-6 py-6 text-center text-sm text-gray-500">Nenhuma observação geral.</li>
                  )}
                </ol>
              </div>
            )}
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
