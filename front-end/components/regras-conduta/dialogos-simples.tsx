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

export interface DadosEmpresa {
  nome: string;
  termo_reter: string | null;
  ativo: boolean;
}

/** Nova empresa (`inicial` nulo) ou edição do nome, do termo de reter e de ativa/desativada. */
export function EmpresaDialog({
  aberto,
  inicial,
  salvando,
  onFechar,
  onSalvar,
}: {
  aberto: boolean;
  inicial: DadosEmpresa | null;
  salvando: boolean;
  onFechar: () => void;
  onSalvar: (dados: DadosEmpresa) => void;
}) {
  const [nome, setNome] = useState("");
  const [termo, setTermo] = useState("");
  const [ativo, setAtivo] = useState(true);

  useEffect(() => {
    if (!aberto) return;
    setNome(inicial?.nome ?? "");
    setTermo(inicial?.termo_reter ?? "");
    setAtivo(inicial?.ativo ?? true);
  }, [aberto, inicial]);

  return (
    <Dialog open={aberto} onOpenChange={(abrir) => !abrir && onFechar()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{inicial ? "Editar empresa" : "Nova empresa"}</DialogTitle>
          <DialogDescription>
            O termo para reter é como a empresa chama o ASO retido (por exemplo, &quot;Inapto&quot; ou
            &quot;Pendente&quot;).
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <div className="space-y-1">
            <Label htmlFor="empresa-nome">Nome</Label>
            <Input id="empresa-nome" value={nome} onChange={(e) => setNome(e.target.value)} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="empresa-termo">Termo para reter</Label>
            <Input
              id="empresa-termo"
              placeholder="Vazio = a empresa não informa"
              value={termo}
              onChange={(e) => setTermo(e.target.value)}
            />
          </div>
          {inicial && (
            <label className="flex items-center gap-2 text-sm">
              <Checkbox className="border-gray-400" checked={ativo} onCheckedChange={(marcado) => setAtivo(marcado === true)} />
              Empresa ativa. Desativada, as regras dela deixam de valer, mas continuam guardadas.
            </label>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onFechar} disabled={salvando}>
            Cancelar
          </Button>
          <Button
            onClick={() => onSalvar({ nome: nome.trim(), termo_reter: termo.trim() || null, ativo })}
            disabled={!nome.trim() || salvando}
          >
            {salvando ? "Salvando..." : "Salvar"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Texto de uma observação geral (nova ou em edição). */
export function ObservacaoDialog({
  aberto,
  inicial,
  salvando,
  onFechar,
  onSalvar,
}: {
  aberto: boolean;
  inicial: string | null;
  salvando: boolean;
  onFechar: () => void;
  onSalvar: (texto: string) => void;
}) {
  const [texto, setTexto] = useState("");

  useEffect(() => {
    if (aberto) setTexto(inicial ?? "");
  }, [aberto, inicial]);

  return (
    <Dialog open={aberto} onOpenChange={(abrir) => !abrir && onFechar()}>
      <DialogContent className="sm:max-w-[640px]">
        <DialogHeader>
          <DialogTitle>{inicial === null ? "Nova observação geral" : "Editar observação geral"}</DialogTitle>
          <DialogDescription>Orientação da empresa que vale para todos os exames.</DialogDescription>
        </DialogHeader>
        <Textarea rows={6} value={texto} onChange={(e) => setTexto(e.target.value)} />
        <DialogFooter>
          <Button variant="outline" onClick={onFechar} disabled={salvando}>
            Cancelar
          </Button>
          <Button onClick={() => onSalvar(texto.trim())} disabled={!texto.trim() || salvando}>
            {salvando ? "Salvando..." : "Salvar"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
