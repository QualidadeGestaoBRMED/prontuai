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
import { cn } from "@/lib/utils";
import { RegraConduta, RegraEntrada, TIPOS_EXAME, TipoExame, TriEstado } from "@/types/conduta-regras";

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
};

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

  useEffect(() => {
    if (!aberto) return;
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
  const podeSalvar = dados.exame.trim() !== "" && dados.alteracao.trim() !== "" && !semTipo && !salvando;

  const salvar = () => {
    onSalvar({
      ...dados,
      exame: dados.exame.trim(),
      alteracao: dados.alteracao.trim(),
      referencia: textoOuNulo(dados.referencia ?? ""),
      observacao: textoOuNulo(dados.observacao ?? ""),
      escopo: textoOuNulo(dados.escopo ?? ""),
      termo: textoOuNulo(dados.termo ?? ""),
    });
  };

  return (
    <Dialog open={aberto} onOpenChange={(abrir) => !abrir && onFechar()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-[720px]">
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

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="regra-escopo">Escopo (atividade)</Label>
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
            <Label htmlFor="regra-referencia">Referência</Label>
            <Input
              id="regra-referencia"
              placeholder="Ex.: ACIMA DE 126 mg/dL"
              value={dados.referencia ?? ""}
              onChange={(e) => mudar("referencia", e.target.value)}
            />
          </div>

          <div className="space-y-1">
            <Label htmlFor="regra-observacao">Observação</Label>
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
