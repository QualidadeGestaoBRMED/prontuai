"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { RiArrowGoBackLine, RiHistoryLine } from "@remixicon/react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { API_ENDPOINTS } from "@/lib/config";
import { cn } from "@/lib/utils";
import {
  EntidadeHistorico,
  FluxoProtocolo,
  ParametroProtocolo,
  PROTOCOLO_BRMED,
} from "@/types/conduta-regras";

import { dataHora, json, pedir } from "./api";
import { HistoricoDialog } from "./historico-dialog";

/** Número no jeito brasileiro: vírgula decimal. */
function numero(valor: number): string {
  return valor.toLocaleString("pt-BR", { maximumFractionDigits: 2 });
}

function paraCampo(valor: number): string {
  return String(valor).replace(".", ",");
}

function doCampo(texto: string): number | null {
  const limpo = texto.trim().replace(",", ".");
  if (!limpo) return null;
  const n = Number(limpo);
  return Number.isFinite(n) ? n : null;
}

function Chave({ ligado, desabilitado, onTrocar, rotulo }: {
  ligado: boolean;
  desabilitado: boolean;
  onTrocar: () => void;
  rotulo: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={ligado}
      aria-label={rotulo}
      disabled={desabilitado}
      onClick={onTrocar}
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors disabled:opacity-50",
        ligado ? "bg-emerald-600" : "bg-gray-300",
      )}
    >
      <span
        className={cn(
          "inline-block h-4 w-4 rounded-full bg-white shadow transition-transform",
          ligado ? "translate-x-[18px]" : "translate-x-0.5",
        )}
      />
    </button>
  );
}

function LinhaParametro({ parametro, desligado, ocupado, somenteLeitura, onSalvar, onRestaurar, onHistorico }: {
  parametro: ParametroProtocolo;
  desligado: boolean;
  ocupado: boolean;
  somenteLeitura: boolean;
  onSalvar: (valor: number) => Promise<boolean>;
  onRestaurar: () => void;
  onHistorico: () => void;
}) {
  const [texto, setTexto] = useState(paraCampo(parametro.valor));
  useEffect(() => setTexto(paraCampo(parametro.valor)), [parametro.valor]);

  const valor = doCampo(texto);
  const mudou = valor !== parametro.valor;
  const foraDaFaixa = valor !== null && (valor < parametro.minimo || valor > parametro.maximo);

  const salvar = async () => {
    if (valor === null) {
      toast.error("Digite um número");
      return;
    }
    if (!(await onSalvar(valor))) setTexto(paraCampo(parametro.valor));
  };

  return (
    <div className={cn("grid grid-cols-1 gap-2 py-2 md:grid-cols-[1fr_auto] md:items-center", desligado && "opacity-60")}>
      <div className="text-sm text-gray-800">
        {parametro.rotulo}
        {parametro.ajustado && (
          <Badge variant="outline" className="ml-2 border-amber-300 bg-amber-50 text-amber-800">
            Ajustado
          </Badge>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Input
          inputMode="decimal"
          aria-label={parametro.rotulo}
          className={cn("h-8 w-28 bg-white text-right", foraDaFaixa && "border-red-400")}
          value={texto}
          readOnly={somenteLeitura}
          onChange={(e) => setTexto(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && mudou) salvar();
            if (e.key === "Escape") setTexto(paraCampo(parametro.valor));
          }}
        />
        <span className="w-24 text-xs text-gray-500">{parametro.unidade}</span>
        <span className="w-28 text-xs text-gray-500" title={`Aceita de ${numero(parametro.minimo)} a ${numero(parametro.maximo)}`}>
          padrão {numero(parametro.padrao)}
        </span>
        <div className="flex w-[190px] justify-end gap-1">
          {mudou && !somenteLeitura && (
            <>
              <Button size="sm" className="h-8" disabled={ocupado || valor === null} onClick={salvar}>
                Salvar
              </Button>
              <Button size="sm" variant="ghost" className="h-8" onClick={() => setTexto(paraCampo(parametro.valor))}>
                Cancelar
              </Button>
            </>
          )}
          {!mudou && parametro.ajustado && !somenteLeitura && (
            <Button size="sm" variant="ghost" className="h-8" disabled={ocupado} onClick={onRestaurar}>
              <RiArrowGoBackLine /> Padrão
            </Button>
          )}
          <Button size="sm" variant="ghost" className="h-8 px-2" aria-label="Histórico do limite" onClick={onHistorico}>
            <RiHistoryLine />
          </Button>
        </div>
      </div>
    </div>
  );
}

/** `somenteLeitura`: o Auditor (STC-1374) vê os fluxos e os limites, sem ligar, desligar nem ajustar. */
export function PainelProtocolo({ somenteLeitura = false }: { somenteLeitura?: boolean }) {
  const [fluxos, setFluxos] = useState<FluxoProtocolo[] | null>(null);
  const [ocupado, setOcupado] = useState(false);
  const [historico, setHistorico] = useState<{
    titulo: string;
    entidade?: EntidadeHistorico;
    registro_id?: string;
  } | null>(null);

  const carregar = useCallback(async () => {
    const r = await pedir<{ fluxos: FluxoProtocolo[] }>(API_ENDPOINTS.CONDUTA_REGRAS_PROTOCOLO);
    setFluxos(r.fluxos);
  }, []);

  useEffect(() => {
    carregar().catch((e: Error) => toast.error(`Erro ao carregar o protocolo: ${e.message}`));
  }, [carregar]);

  const executar = async (acao: () => Promise<unknown>, sucesso: string): Promise<boolean> => {
    setOcupado(true);
    try {
      await acao();
      await carregar();
      toast.success(sucesso);
      return true;
    } catch (e) {
      toast.error((e as Error).message);
      return false;
    } finally {
      setOcupado(false);
    }
  };

  const nomes = useMemo(() => {
    const n: Record<string, string> = {};
    for (const f of fluxos ?? []) {
      n[f.id] = f.nome;
      for (const p of f.parametros) n[p.chave] = `${f.nome} — ${p.rotulo}`;
    }
    return n;
  }, [fluxos]);

  const desligados = fluxos?.filter((f) => !f.ligado).length ?? 0;
  const ajustados = fluxos?.reduce((t, f) => t + f.parametros.filter((p) => p.ajustado).length, 0) ?? 0;

  return (
    <div className="bg-white rounded-lg shadow">
      <div className="flex flex-wrap items-start justify-between gap-4 border-b px-6 py-4">
        <div className="max-w-3xl">
          <div className="flex items-center gap-2">
            <h3 className="text-xl font-semibold text-gray-900">Empresas com coordenação BR MED</h3>
            <Badge variant="secondary">Protocolo de 08/01/2026</Badge>
          </div>
          <p className="text-sm text-gray-600 mt-1">
            O modelo de conduta decide. O protocolo é uma trava: quando o modelo liberaria o ASO e algum fluxo ligado
            aqui não libera, o documento vai para revisão médica. O protocolo nunca encaminha nem libera sozinho.
          </p>
          <p className="text-sm text-gray-600 mt-1">
            A mudança vale para as próximas sugestões. Um documento já calculado é refeito quando for aberto de novo
            na Conduta Médica.
          </p>
          {fluxos && (
            <p className="text-sm mt-2">
              <strong>{desligados}</strong> {desligados === 1 ? "fluxo desligado" : "fluxos desligados"}
              <span className="mx-2 text-gray-300">|</span>
              <strong>{ajustados}</strong> {ajustados === 1 ? "limite fora do padrão" : "limites fora do padrão"}
            </p>
          )}
        </div>
        <Button variant="outline" size="sm" onClick={() => setHistorico({ titulo: "Protocolo BR MED" })}>
          <RiHistoryLine /> Histórico
        </Button>
      </div>

      {!fluxos && <p className="px-6 py-4 text-sm text-gray-500">Carregando...</p>}
      <ul className="divide-y">
        {fluxos?.map((f) => (
          <li key={f.id} className="px-6 py-3">
            <div className="flex items-start gap-3">
              <div className="pt-0.5">
                <Chave
                  ligado={f.ligado}
                  desabilitado={ocupado || somenteLeitura}
                  rotulo={`${f.ligado ? "Desligar" : "Ligar"} ${f.nome}`}
                  onTrocar={() =>
                    executar(
                      () => pedir(API_ENDPOINTS.CONDUTA_REGRAS_PROTOCOLO_FLUXO(f.id), json("POST", { ligado: !f.ligado })),
                      `${f.nome}: fluxo ${f.ligado ? "desligado" : "ligado"}`,
                    )
                  }
                />
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={cn("font-medium text-gray-900", !f.ligado && "text-gray-500")}>{f.nome}</span>
                  {!f.ligado && <Badge variant="secondary">Desligado: não trava</Badge>}
                  <Button
                    size="sm"
                    variant="ghost"
                    className="ml-auto h-7 px-2 text-gray-500"
                    aria-label={`Histórico do fluxo ${f.nome}`}
                    onClick={() => setHistorico({ titulo: f.nome, entidade: "protocolo_fluxo", registro_id: f.id })}
                  >
                    <RiHistoryLine />
                  </Button>
                </div>
                {f.descricao && <p className="text-sm text-gray-600">{f.descricao}</p>}
                {!f.ligado && f.atualizado_por_email && (
                  <p className="text-xs text-gray-500 mt-0.5">
                    Desligado em {dataHora(f.atualizado_em)} por {f.atualizado_por_email}
                  </p>
                )}
                {f.parametros.length > 0 && (
                  <div className="mt-1 divide-y divide-dashed">
                    {f.parametros.map((p) => (
                      <LinhaParametro
                        key={p.chave}
                        parametro={p}
                        desligado={!f.ligado}
                        ocupado={ocupado}
                        somenteLeitura={somenteLeitura}
                        onSalvar={(valor) =>
                          executar(
                            () => pedir(API_ENDPOINTS.CONDUTA_REGRAS_PROTOCOLO_PARAMETRO(p.chave), json("PUT", { valor })),
                            `${f.nome}: limite salvo`,
                          )
                        }
                        onRestaurar={() =>
                          executar(
                            () => pedir(API_ENDPOINTS.CONDUTA_REGRAS_PROTOCOLO_PADRAO(p.chave), { method: "POST" }),
                            `${f.nome}: limite de volta ao padrão`,
                          )
                        }
                        onHistorico={() =>
                          setHistorico({
                            titulo: `${f.nome} — ${p.rotulo}`,
                            entidade: "protocolo_parametro",
                            registro_id: p.chave,
                          })
                        }
                      />
                    ))}
                  </div>
                )}
              </div>
            </div>
          </li>
        ))}
      </ul>

      <HistoricoDialog
        aberto={historico !== null}
        titulo={historico?.titulo ?? ""}
        filtro={{ empresa_id: PROTOCOLO_BRMED, entidade: historico?.entidade, registro_id: historico?.registro_id }}
        nomes={nomes}
        onFechar={() => setHistorico(null)}
      />
    </div>
  );
}
