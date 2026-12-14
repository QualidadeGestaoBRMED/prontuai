"use client";

import { useEffect, useState } from "react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { API_ENDPOINTS } from "@/lib/config";
import { EntidadeHistorico, MudancaHistorico, ROTULO_CAMPO } from "@/types/conduta-regras";

import { dataHora, pedir } from "./api";

const ROTULO_ACAO: Record<MudancaHistorico["acao"], string> = {
  carga: "Carga inicial",
  criar: "Criou",
  editar: "Editou",
  desativar: "Desativou",
  reativar: "Reativou",
};

const ROTULO_ENTIDADE: Record<EntidadeHistorico, string> = {
  empresa: "empresa",
  regra: "regra",
  observacao: "observação",
  protocolo: "protocolo",
  protocolo_fluxo: "fluxo",
  protocolo_parametro: "limite",
};

/** Fluxo do protocolo é ligado e desligado, não ativado. */
function rotuloAcao(m: MudancaHistorico): string {
  if (m.entidade === "protocolo_fluxo" && m.acao === "desativar") return "Desligou";
  if (m.entidade === "protocolo_fluxo" && m.acao === "reativar") return "Ligou";
  return ROTULO_ACAO[m.acao];
}

const BOOLEANOS = new Set(["reter_aso", "encaminhar", "comunicado", "avaliar_individualmente"]);

function formatar(valor: unknown, campo?: string): string {
  if (valor === null || valor === undefined || valor === "") {
    if (campo === "tipos_exame") return "Todos";
    if (campo === "atividades") return "Qualquer";
    if (campo === "condicao") return "sem critério (manual)";
    if (campo === "campos_manuais") return "pelo nome do exame";
    if (campo && BOOLEANOS.has(campo)) return "Não define";
    return "vazio";
  }
  // O critério muda junto com a referência gerada dele, que aparece na linha "Referência".
  if (campo === "condicao") return "critério estruturado (ver Referência)";
  if (valor === true) return "Sim";
  if (valor === false) return "Não";
  if (Array.isArray(valor) && !valor.length && campo === "campos_manuais") return "só alerta, sem campo";
  if (Array.isArray(valor)) return valor.join(", ");
  if (typeof valor === "number") return valor.toLocaleString("pt-BR");
  return String(valor);
}

/** Só os campos que mudaram. Em "criar" e "carga" não há antes: mostra o que foi gravado. */
function Diferencas({ mudanca }: { mudanca: MudancaHistorico }) {
  const antes = mudanca.antes ?? {};
  const depois = mudanca.depois ?? {};
  if (mudanca.acao === "carga" && mudanca.entidade === "protocolo") {
    return (
      <p className="text-sm text-gray-600">
        {formatar(depois.fluxos)} fluxos e {formatar(depois.parametros)} limites, de {formatar(depois.origem)}.
      </p>
    );
  }
  if (mudanca.acao === "carga") {
    return (
      <p className="text-sm text-gray-600">
        {formatar(depois.regras)} regras e {formatar(depois.obs_gerais)} observações, de {formatar(depois.origem)}.
      </p>
    );
  }
  const campos = Object.keys(depois).filter(
    (c) => mudanca.acao === "criar" || JSON.stringify(antes[c] ?? null) !== JSON.stringify(depois[c] ?? null),
  );
  if (!campos.length) return null;
  return (
    <dl className="mt-1 grid grid-cols-[minmax(120px,auto)_1fr] gap-x-3 gap-y-1 text-sm">
      {campos.map((c) => (
        <div key={c} className="contents">
          <dt className="text-gray-500">{ROTULO_CAMPO[c] ?? c}</dt>
          <dd className="text-gray-900">
            {mudanca.acao !== "criar" && (
              <>
                <span className="text-red-700 line-through decoration-red-300">{formatar(antes[c], c)}</span>
                <span className="mx-1 text-gray-400">→</span>
              </>
            )}
            <span className="text-green-800">{formatar(depois[c], c)}</span>
          </dd>
        </div>
      ))}
    </dl>
  );
}

export function HistoricoDialog({
  aberto,
  titulo,
  filtro,
  nomes,
  onFechar,
}: {
  aberto: boolean;
  titulo: string;
  /** Nome de cada registro (ex.: o rótulo do limite do protocolo), para a lista da empresa inteira. */
  nomes?: Record<string, string>;
  /** Empresa inteira, ou um registro dela. */
  filtro: { empresa_id: string; entidade?: EntidadeHistorico; registro_id?: string };
  onFechar: () => void;
}) {
  const [mudancas, setMudancas] = useState<MudancaHistorico[] | null>(null);
  const [erro, setErro] = useState<string | null>(null);

  useEffect(() => {
    if (!aberto) return;
    let ativo = true;
    setMudancas(null);
    setErro(null);
    const params = new URLSearchParams({ empresa_id: filtro.empresa_id, limite: "300" });
    if (filtro.entidade) params.set("entidade", filtro.entidade);
    if (filtro.registro_id) params.set("registro_id", filtro.registro_id);
    pedir<{ historico: MudancaHistorico[] }>(`${API_ENDPOINTS.CONDUTA_REGRAS_HISTORICO}?${params}`)
      .then((r) => ativo && setMudancas(r.historico))
      .catch((e: Error) => ativo && setErro(e.message));
    return () => {
      ativo = false;
    };
  }, [aberto, filtro.empresa_id, filtro.entidade, filtro.registro_id]);

  return (
    <Dialog open={aberto} onOpenChange={(abrir) => !abrir && onFechar()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-[680px]">
        <DialogHeader>
          <DialogTitle>Histórico</DialogTitle>
          <DialogDescription>{titulo}</DialogDescription>
        </DialogHeader>
        {erro && <p className="text-sm text-red-600">{erro}</p>}
        {!erro && mudancas === null && <p className="text-sm text-gray-500">Carregando...</p>}
        {mudancas?.length === 0 && <p className="text-sm text-gray-500">Nenhuma mudança registrada.</p>}
        <ol className="space-y-3">
          {mudancas?.map((m) => (
            <li key={m.id} className="rounded-md border px-3 py-2">
              <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
                <span className="font-medium text-gray-900">
                  {rotuloAcao(m)} {!filtro.registro_id && ROTULO_ENTIDADE[m.entidade]}
                  {!filtro.registro_id && nomes?.[m.registro_id] && (
                    <span className="font-normal text-gray-600">: {nomes[m.registro_id]}</span>
                  )}
                </span>
                <span className="text-gray-500">
                  {m.user_nome || m.user_email || "—"} · {dataHora(m.alterado_em)}
                </span>
              </div>
              <Diferencas mudanca={m} />
            </li>
          ))}
        </ol>
      </DialogContent>
    </Dialog>
  );
}
