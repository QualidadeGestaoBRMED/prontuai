"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import {
  Column,
  ColumnDef,
  ColumnFiltersState,
  flexRender,
  getCoreRowModel,
  getPaginationRowModel,
  getFacetedMinMaxValues,
  getFacetedRowModel,
  getFacetedUniqueValues,
  getFilteredRowModel,
  getSortedRowModel,
  RowData,
  SortingState,
  useReactTable,
} from "@tanstack/react-table";
import {
  ChevronDownIcon,
  ChevronUpIcon,
  SearchIcon,
  EyeIcon,
} from "lucide-react";

import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { DocumentoChecagem, StatusDocumento } from "@/types/checagem";
import { ClinicFilter } from "@/components/clinic-filter";
import { TagReenvio } from "@/components/tag-reenvio";
import { TagLiberadoPeloMl } from "@/components/tag-liberado-pelo-ml";
import { DateFilter } from "@/components/date-filter";
import type { ClinicOption } from "@/hooks/use-clinic-options";
import type { FiltroData } from "@/hooks/use-documents-paged";

declare module "@tanstack/react-table" {
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  interface ColumnMeta<TData extends RowData, TValue> {
    filterVariant?: "text" | "range" | "select";
  }
}

type CheckagemTableProps = {
  documentos: DocumentoChecagem[];
  onAprovar?: (id: string, approvalReason: string) => void;
  onRejeitar?: (id: string, motivo: string) => void;
  onViewDetails?: (id: string) => void;
  /**
   * Avisa a ordem em que os documentos estão na tela (já com busca, filtro e
   * ordenação). É por ela que o modal vai ao documento anterior e ao próximo.
   */
  onOrdemVisivel?: (ids: string[]) => void;
  serverPagination?: {
    page: number;
    totalPages: number;
    onPageChange: (nextPage: number) => void;
  };
  /**
   * Busca server-side: os filtros de Paciente/CPF são enviados ao backend
   * (com debounce) para que encontrem resultados em qualquer página.
   */
  serverSearch?: {
    value: string;
    onChange: (value: string) => void;
  };
  /**
   * Filtro de status server-side: aplicado no banco junto com a busca,
   * para que a combinação status+busca enxergue todas as páginas.
   */
  serverStatus?: {
    value: "all" | "approved" | "rejected" | "pending_review";
    onChange: (value: "all" | "approved" | "rejected" | "pending_review") => void;
  };
  serverClinic?: {
    value: string;
    onChange: (value: string) => void;
    options: ClinicOption[];
    loading?: boolean;
  };
  /**
   * Período por data de envio ou de previsão de liberação, server-side.
   * Precisa ir ao banco: filtrar no cliente só enxergaria os 10 documentos da
   * página atual.
   */
  serverDate?: {
    value: FiltroData;
    onChange: (value: FiltroData) => void;
  };
  /** Conduta do ML logo após o envio (11/12/2026): "liberado" = só os que o ML liberou. */
  serverMl?: {
    value: "all" | "liberado";
    onChange: (value: "all" | "liberado") => void;
  };
};

const SERVER_ML_OPTIONS: Array<{ value: "all" | "liberado"; label: string }> = [
  { value: "all", label: "Todos" },
  { value: "liberado", label: "Liberado pelo ML" },
];

const SERVER_STATUS_OPTIONS: Array<{
  value: "all" | "approved" | "rejected" | "pending_review";
  label: string;
}> = [
  { value: "all", label: "Todos" },
  { value: "pending_review", label: "Pendente" },
  { value: "approved", label: "Aprovado" },
  { value: "rejected", label: "Rejeitado" },
];

const DAY_IN_MS = 24 * 60 * 60 * 1000;

function formatCPF(cpf: string): string {
  const cleaned = (cpf || "").replace(/\D/g, "");
  if (cleaned.length === 11) return cleaned.replace(/(\d{3})(\d{3})(\d{3})(\d{2})/, "$1.$2.$3-$4");
  return cpf;
}

function parseBrDate(value?: string): Date | null {
  if (!value) return null;
  const trimmed = value.trim();
  const parts = trimmed.split("/");
  if (parts.length === 3) {
    const day = Number(parts[0]);
    const month = Number(parts[1]) - 1;
    const year = Number(parts[2]);
    if (!Number.isNaN(day) && !Number.isNaN(month) && !Number.isNaN(year)) {
      return new Date(year, month, day);
    }
  }

  const fallback = new Date(trimmed);
  return Number.isNaN(fallback.getTime()) ? null : fallback;
}

function startOfDay(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate());
}

function getDueLabel(value?: string): { text: string; className: string } | null {
  const parsed = parseBrDate(value);
  if (!parsed) return null;

  const due = startOfDay(parsed).getTime();
  const today = startOfDay(new Date()).getTime();
  const diffDays = Math.round((due - today) / DAY_IN_MS);

  if (diffDays < 0) {
    return { text: `Atrasado ${Math.abs(diffDays)}d`, className: "text-red-600" };
  }
  if (diffDays === 0) {
    return { text: "Hoje", className: "text-amber-600" };
  }
  return { text: `D-${diffDays}`, className: "text-slate-600" };
}

export function CheckagemTable({
  documentos,
  onViewDetails,
  onOrdemVisivel,
  serverPagination,
  serverSearch,
  serverStatus,
  serverClinic,
  serverDate,
  serverMl,
}: CheckagemTableProps) {
  const [columnFilters, setColumnFilters] = useState<ColumnFiltersState>([]);
  const [sorting, setSorting] = useState<SortingState>([]);
  const [pagination, setPagination] = useState({ pageIndex: 0, pageSize: 10 });
  const selectedClinicName = serverClinic?.options.find((option) => option.id === serverClinic.value)?.name;

  useEffect(() => {
    if (serverPagination) {
      setPagination({ pageIndex: 0, pageSize: Math.max(1, documentos.length) });
    }
  }, [Boolean(serverPagination), documentos.length]);

  const hasServerSearch = Boolean(serverSearch);

  useEffect(() => {
    if (!serverPagination || hasServerSearch) return;
    // Em paginação server-side sem busca no servidor, evita que filtros locais
    // antigos escondam registros recém-carregados e deem impressão de lista vazia.
    setColumnFilters([]);
  }, [serverPagination?.page, documentos.length, hasServerSearch]);

  // Envia o texto digitado em Paciente/CPF para a busca server-side (debounce),
  // para que os resultados venham de qualquer página, não só da atual.
  const pacienteFilter = String(columnFilters.find((f) => f.id === "paciente")?.value ?? "");
  const cpfFilter = String(columnFilters.find((f) => f.id === "cpf")?.value ?? "");
  const serverSearchRef = useRef(serverSearch);
  serverSearchRef.current = serverSearch;

  useEffect(() => {
    const current = serverSearchRef.current;
    if (!current) return;
    // CPF pode ser digitado formatado (999.999.999-99); o banco guarda só dígitos
    const cpfDigits = cpfFilter.replace(/\D/g, "");
    const term = (pacienteFilter.trim() || cpfDigits || cpfFilter.trim());
    if (term === current.value) return;
    const timeout = window.setTimeout(() => {
      serverSearchRef.current?.onChange(term);
    }, 400);
    return () => window.clearTimeout(timeout);
  }, [pacienteFilter, cpfFilter]);

  const columns = useMemo<ColumnDef<DocumentoChecagem>[]>(
    () => [
      {
        header: "CPF",
        accessorKey: "cpf",
        cell: ({ row }) => (
          <div className="font-mono text-sm">{formatCPF(row.getValue("cpf"))}</div>
        ),
        // Compara só os dígitos: encontra tanto digitando formatado quanto cru
        filterFn: (row, columnId, filterValue) => {
          const digits = String(filterValue ?? "").replace(/\D/g, "");
          const cellDigits = String(row.getValue(columnId) ?? "").replace(/\D/g, "");
          if (digits) return cellDigits.includes(digits);
          return String(row.getValue(columnId) ?? "")
            .toLowerCase()
            .includes(String(filterValue ?? "").toLowerCase());
        },
      },
      {
        header: "Paciente",
        accessorKey: "paciente",
        cell: ({ row }) => (
          <div className="font-medium">{row.getValue("paciente")}</div>
        ),
      },
      {
        header: "Clínica",
        accessorKey: "clinicName",
        cell: ({ row }) => (
          <div className="max-w-[180px] truncate text-sm text-muted-foreground">
            {row.original.clinicName || "-"}
          </div>
        ),
      },
      {
        header: "Data",
        accessorKey: "dataUpload",
        cell: ({ row }) => (
          <div className="text-sm">
            {new Date(row.getValue("dataUpload")).toLocaleDateString("pt-BR", {
              year: 'numeric',
              month: '2-digit',
              day: '2-digit',
              hour: '2-digit',
              minute: '2-digit'
            })}
          </div>
        ),
      },
      {
        header: "Prev. liberação",
        accessorKey: "dataPrevisaoLiberacao",
        cell: ({ row }) => {
          const previsao = row.original.dataPrevisaoLiberacao;
          if (!previsao) {
            return <span className="text-muted-foreground">-</span>;
          }

          const parsed = parseBrDate(previsao);
          const label = getDueLabel(previsao);
          const formatted = parsed
            ? parsed.toLocaleDateString("pt-BR", {
                year: "numeric",
                month: "2-digit",
                day: "2-digit",
              })
            : previsao;

          return (
            <div className="text-sm leading-tight">
              <div>{formatted}</div>
              {label ? <div className={cn("text-xs", label.className)}>{label.text}</div> : null}
            </div>
          );
        },
      },
      {
        header: "Status",
        accessorKey: "status",
        cell: ({ row }) => {
          const status = row.getValue("status") as StatusDocumento;
          const decisaoIA = row.original.decisaoIA;
          let badge;
          // Show badge indicating AI decision
          if (decisaoIA === 'approved') {
            badge = (
              <Badge variant="outline" className="bg-green-100 text-green-700 border-green-300">
                Aprovado pela IA
              </Badge>
            );
          } else if (decisaoIA === 'rejected') {
            badge = (
              <Badge variant="outline" className="bg-orange-100 text-orange-700 border-orange-300">
                Rejeitado pela IA
              </Badge>
            );
          } else {
            // Fallback for already reviewed documents
            const styles = {
              pendente: "bg-yellow-400/20 text-yellow-700 border-yellow-400/50",
              aprovado: "bg-green-400/20 text-green-700 border-green-400/50",
              rejeitado: "bg-red-400/20 text-red-700 border-red-400/50",
            }[status];
            badge = (
              <Badge variant="outline" className={cn("capitalize", styles)}>
                {status}
              </Badge>
            );
          }

          // Reenvio: a tag fica ao lado do status, para o revisor ver já na lista. O ML liberou logo após o envio:
          // o revisor pode aprovar sem encaminhar ao médico (11/12/2026).
          return (
            <div className="flex flex-wrap items-center gap-1">
              {badge}
              <TagReenvio reenvio={row.original.reenvio} />
              {/* Só enquanto espera o revisor: `decisaoIA` some depois da revisão humana. */}
              {row.original.liberadoPeloMl && decisaoIA ? <TagLiberadoPeloMl /> : null}
            </div>
          );
        },
        meta: {
          filterVariant: "select",
        },
      },
      {
        header: "Faltantes",
        accessorKey: "examesFaltantes",
        cell: ({ row }) => {
          const faltantes = row.getValue("examesFaltantes") as number;
          return (
            <div className="text-center">
              {faltantes > 0 ? (
                <Badge variant="outline" className="text-red-600 border-red-300">
                  {faltantes}
                </Badge>
              ) : (
                <span className="text-muted-foreground">-</span>
              )}
            </div>
          );
        },
        meta: {
          filterVariant: "range",
        },
      },
      {
        header: "Enviado por",
        accessorKey: "submittedBy",
        cell: ({ row }) => (
          <div className="text-sm text-muted-foreground truncate max-w-[200px]">
            {row.original.submittedBy || "-"}
          </div>
        ),
      },
      {
        header: "Ações",
        id: "actions",
        cell: ({ row }) => {
          return (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onPointerDown={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  onViewDetails?.(row.original.id);
                }}
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                }}
                className="inline-flex items-center gap-2 rounded-md px-3 py-1.5 text-sm font-medium text-foreground cursor-pointer hover:bg-accent hover:text-accent-foreground focus-visible:bg-accent focus-visible:text-accent-foreground"
              >
                <EyeIcon className="size-4" />
                Ver
              </button>
            </div>
          );
        },
        enableSorting: false,
      },
    ],
    [onViewDetails]
  );

  const table = useReactTable({
    data: documentos,
    getRowId: (row) => row.id,
    columns,
    state: {
      sorting,
      columnFilters,
      pagination,
    },
    onPaginationChange: setPagination,
    onColumnFiltersChange: setColumnFilters,
    getCoreRowModel: getCoreRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    getFacetedRowModel: getFacetedRowModel(),
    getFacetedUniqueValues: getFacetedUniqueValues(),
    getFacetedMinMaxValues: getFacetedMinMaxValues(),
    onSortingChange: setSorting,
    enableSortingRemoval: false,
    autoResetPageIndex: false,
  });

  // A ordem que o usuário vê, para as setas do modal. A chave evita avisar de novo
  // quando a lista só foi redesenhada, sem mudar de ordem.
  const idsVisiveis = table.getRowModel().rows.map((row) => row.original.id);
  const chaveOrdem = idsVisiveis.join(",");
  const onOrdemVisivelRef = useRef(onOrdemVisivel);
  onOrdemVisivelRef.current = onOrdemVisivel;
  useEffect(() => {
    onOrdemVisivelRef.current?.(chaveOrdem ? chaveOrdem.split(",") : []);
  }, [chaveOrdem]);

  return (
    <div className="flex h-full min-h-0 flex-col gap-6">
      {/* Filtros */}
      <div className="flex flex-wrap gap-3">
        <div className="w-52">
          <Filter column={table.getColumn("paciente")!} />
        </div>
        <div className="w-40">
          <Filter column={table.getColumn("cpf")!} />
        </div>
        <div className="w-36">
          {serverStatus ? (
            <div className="space-y-2">
              <Label htmlFor="server-status-select">Status</Label>
              <Select
                value={serverStatus.value}
                onValueChange={(value) =>
                  serverStatus.onChange(value as typeof serverStatus.value)
                }
              >
                {/* w-full: o trigger do shadcn é w-fit e deixava ~55px vazios
                    dentro da coluna de 144px, antes do filtro seguinte. */}
                <SelectTrigger id="server-status-select" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {SERVER_STATUS_OPTIONS.map((option) => (
                    <SelectItem key={option.value} value={option.value}>
                      {option.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          ) : (
            <Filter column={table.getColumn("status")!} />
          )}
        </div>
        {serverDate ? <DateFilter value={serverDate.value} onChange={serverDate.onChange} /> : null}
        {serverMl ? (
          <div className="w-44 space-y-2">
            <Label htmlFor="server-ml-select">Sugestão do ML</Label>
            <Select value={serverMl.value} onValueChange={(value) => serverMl.onChange(value as typeof serverMl.value)}>
              <SelectTrigger id="server-ml-select" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {SERVER_ML_OPTIONS.map((option) => (
                  <SelectItem key={option.value} value={option.value}>
                    {option.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        ) : null}
        {serverClinic ? (
          <ClinicFilter
            value={serverClinic.value}
            onChange={serverClinic.onChange}
            options={serverClinic.options}
            loading={serverClinic.loading}
            showActiveChip
          />
        ) : null}
      </div>

      {/* Tabela */}
      <div className="flex-1 min-h-0 overflow-auto rounded-lg border">
        <Table>
          <TableHeader>
            {table.getHeaderGroups().map((headerGroup) => (
              <TableRow key={headerGroup.id} className="bg-muted/50">
                {headerGroup.headers.map((header) => {
                  return (
                    <TableHead
                      key={header.id}
                      className="relative h-10 border-t select-none"
                      aria-sort={
                        header.column.getIsSorted() === "asc"
                          ? "ascending"
                          : header.column.getIsSorted() === "desc"
                            ? "descending"
                            : "none"
                      }
                    >
                      {header.isPlaceholder ? null : header.column.getCanSort() ? (
                        <div
                          className={cn(
                            header.column.getCanSort() &&
                              "flex h-full cursor-pointer items-center justify-between gap-2 select-none"
                          )}
                          onClick={header.column.getToggleSortingHandler()}
                          onKeyDown={(e) => {
                            if (
                              header.column.getCanSort() &&
                              (e.key === "Enter" || e.key === " ")
                            ) {
                              e.preventDefault();
                              header.column.getToggleSortingHandler()?.(e);
                            }
                          }}
                          tabIndex={header.column.getCanSort() ? 0 : undefined}
                        >
                          {flexRender(
                            header.column.columnDef.header,
                            header.getContext()
                          )}
                          {{
                            asc: (
                              <ChevronUpIcon
                                className="shrink-0 opacity-60"
                                size={16}
                                aria-hidden="true"
                              />
                            ),
                            desc: (
                              <ChevronDownIcon
                                className="shrink-0 opacity-60"
                                size={16}
                                aria-hidden="true"
                              />
                            ),
                          }[header.column.getIsSorted() as string] ?? (
                            <span className="size-4" aria-hidden="true" />
                          )}
                        </div>
                      ) : (
                        flexRender(
                          header.column.columnDef.header,
                          header.getContext()
                        )
                      )}
                    </TableHead>
                  );
                })}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {table.getRowModel().rows?.length ? (
              table.getRowModel().rows.map((row) => (
                <TableRow
                  key={row.id}
                  data-state={row.getIsSelected() && "selected"}
                  className="cursor-pointer hover:bg-muted/50"
                  onClick={() => onViewDetails?.(row.original.id)}
                >
                  {row.getVisibleCells().map((cell) => (
                    <TableCell key={cell.id}>
                      {flexRender(
                        cell.column.columnDef.cell,
                        cell.getContext()
                      )}
                    </TableCell>
                  ))}
                </TableRow>
              ))
            ) : (
              <TableRow>
                <TableCell
                  colSpan={columns.length}
                  className="h-24 text-center"
                >
                  {serverClinic?.value && serverClinic.value !== "all"
                    ? `Nenhum atendimento da ${selectedClinicName || "clínica selecionada"} com os filtros atuais.`
                    : serverDate?.value?.campo === "previsao"
                      ? "Nenhum documento com previsão de liberação nesse período com os filtros atuais."
                      : serverDate?.value
                        ? "Nenhum documento enviado nesse período com os filtros atuais."
                        : "Nenhum documento encontrado."}
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>

      {/* Paginação */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-sm text-muted-foreground">
          Página {serverPagination ? serverPagination.page : table.getState().pagination.pageIndex + 1} de{" "}
          {serverPagination ? serverPagination.totalPages : table.getPageCount() || 1}
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              if (serverPagination) {
                serverPagination.onPageChange(Math.max(1, serverPagination.page - 1));
                return;
              }
              table.previousPage();
            }}
            disabled={serverPagination ? serverPagination.page <= 1 : !table.getCanPreviousPage()}
          >
            Anterior
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              if (serverPagination) {
                serverPagination.onPageChange(
                  Math.min(serverPagination.totalPages, serverPagination.page + 1)
                );
                return;
              }
              table.nextPage();
            }}
            disabled={
              serverPagination
                ? serverPagination.page >= serverPagination.totalPages
                : !table.getCanNextPage()
            }
          >
            Próxima
          </Button>
        </div>
      </div>
    </div>
  );
}

function Filter({ column }: { column: Column<DocumentoChecagem, unknown> }) {
  const id = useId();
  const columnFilterValue = column.getFilterValue();
  const { filterVariant } = column.columnDef.meta ?? {};
  const columnHeader =
    typeof column.columnDef.header === "string" ? column.columnDef.header : "";
  const sortedUniqueValues = useMemo(() => {
    if (filterVariant === "range") return [];

    const values = Array.from(column.getFacetedUniqueValues().keys());
    const flattenedValues = values.reduce((acc: string[], curr) => {
      if (Array.isArray(curr)) {
        return [...acc, ...curr];
      }
      return [...acc, curr];
    }, []);

    return Array.from(new Set(flattenedValues)).sort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [column.getFacetedUniqueValues(), filterVariant]);

  if (filterVariant === "range") {
    return (
      <div className="space-y-2">
        <Label>{columnHeader}</Label>
        <div className="flex">
          <Input
            id={`${id}-range-1`}
            className="flex-1 rounded-e-none [-moz-appearance:_textfield] focus:z-10 [&::-webkit-inner-spin-button]:m-0 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:m-0 [&::-webkit-outer-spin-button]:appearance-none"
            value={(columnFilterValue as [number, number])?.[0] ?? ""}
            onChange={(e) =>
              column.setFilterValue((old: [number, number]) => [
                e.target.value ? Number(e.target.value) : undefined,
                old?.[1],
              ])
            }
            placeholder="Min"
            type="number"
            aria-label={`${columnHeader} min`}
          />
          <Input
            id={`${id}-range-2`}
            className="-ms-px flex-1 rounded-s-none [-moz-appearance:_textfield] focus:z-10 [&::-webkit-inner-spin-button]:m-0 [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:m-0 [&::-webkit-outer-spin-button]:appearance-none"
            value={(columnFilterValue as [number, number])?.[1] ?? ""}
            onChange={(e) =>
              column.setFilterValue((old: [number, number]) => [
                old?.[0],
                e.target.value ? Number(e.target.value) : undefined,
              ])
            }
            placeholder="Max"
            type="number"
            aria-label={`${columnHeader} max`}
          />
        </div>
      </div>
    );
  }

  if (filterVariant === "select") {
    return (
      <div className="space-y-2">
        <Label htmlFor={`${id}-select`}>{columnHeader}</Label>
        <Select
          value={columnFilterValue?.toString() ?? "all"}
          onValueChange={(value) => {
            column.setFilterValue(value === "all" ? undefined : value);
          }}
        >
          <SelectTrigger id={`${id}-select`}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Todos</SelectItem>
            {sortedUniqueValues.map((value) => (
              <SelectItem key={String(value)} value={String(value)}>
                {String(value)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <Label htmlFor={`${id}-input`}>{columnHeader}</Label>
      <div className="relative">
        <Input
          id={`${id}-input`}
          className="peer ps-9"
          value={(columnFilterValue ?? "") as string}
          onChange={(e) => column.setFilterValue(e.target.value)}
          placeholder={`Buscar ${columnHeader.toLowerCase()}`}
          type="text"
        />
        <div className="pointer-events-none absolute inset-y-0 start-0 flex items-center justify-center ps-3 text-muted-foreground/80 peer-disabled:opacity-50">
          <SearchIcon size={16} />
        </div>
      </div>
    </div>
  );
}
