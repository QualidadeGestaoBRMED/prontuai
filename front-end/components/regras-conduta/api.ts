import { authFetch } from "@/lib/auth-fetch";

/** Faz a chamada e devolve o JSON; erro do back vira `Error` com a mensagem dele (400/404 e validação 422). */
export async function pedir<T>(url: string, init?: RequestInit): Promise<T> {
  const resposta = await authFetch(url, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  const corpo = await resposta.text();
  if (!resposta.ok) {
    throw new Error(mensagemDeErro(corpo, resposta.status));
  }
  return (corpo ? JSON.parse(corpo) : null) as T;
}

function mensagemDeErro(corpo: string, status: number): string {
  try {
    const { detail } = JSON.parse(corpo);
    if (typeof detail === "string") return detail;
    // 422 do Pydantic: lista de erros por campo.
    if (Array.isArray(detail) && detail.length) {
      return detail.map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc ?? []).slice(1).join(".")}: ${d.msg}`).join("; ");
    }
  } catch {
    // corpo não é JSON (500 com texto)
  }
  return `Erro ${status}`;
}

export function json(metodo: "POST" | "PATCH" | "PUT", corpo: unknown): RequestInit {
  return { method: metodo, body: JSON.stringify(corpo) };
}

export function dataHora(iso: string | null | undefined): string {
  if (!iso) return "—";
  // O back grava em UTC sem fuso (datetime.utcnow); sem o "Z" o navegador leria como hora local.
  const data = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  return data.toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
}
