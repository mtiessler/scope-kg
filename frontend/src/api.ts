import type { HealthStatus, QueryRequest, QueryResponse, TechTransferUnits, TemplateInfo, UnitOption } from "./types";

/** All requests go through `/api`; Vite (dev) and nginx (prod) proxy it to FastAPI. */
const BASE = "/api";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status?: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function readError(res: Response): Promise<ApiError> {
  const body = await res.json().catch(() => null);
  const detail = body && typeof body.detail === "string" ? body.detail : res.statusText;
  return new ApiError(detail || `Request failed with status ${res.status}`, res.status);
}

export async function runQuery(params: QueryRequest, signal?: AbortSignal): Promise<QueryResponse> {
  let res: Response;
  try {
    res = await fetch(`${BASE}/query`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
      signal,
    });
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    throw new ApiError("The API could not be reached.");
  }
  if (!res.ok) throw await readError(res);
  return res.json();
}

export async function fetchTemplates(): Promise<TemplateInfo[]> {
  const res = await fetch(`${BASE}/templates`);
  if (!res.ok) throw await readError(res);
  const data = await res.json();
  return data.templates as TemplateInfo[];
}

export async function fetchUnits(): Promise<UnitOption[]> {
  const res = await fetch(`${BASE}/units`);
  if (!res.ok) throw await readError(res);
  const data = await res.json();
  return data.units as UnitOption[];
}

export async function fetchTechTransferUnits(): Promise<TechTransferUnits> {
  const res = await fetch(`${BASE}/units?template=tech_transfer`);
  if (!res.ok) throw await readError(res);
  const data = await res.json();
  return {
    units: data.units as UnitOption[],
    total: Number(data.tech_transfer_total ?? 0),
    maxAnswers: Number(data.max_answers ?? 10),
  };
}

export async function checkHealth(): Promise<HealthStatus> {
  const res = await fetch(`${BASE}/health`);
  if (!res.ok) throw await readError(res);
  return res.json();
}

/** A user-safe explanation first; the raw detail is kept for a technical disclosure. */
export interface ErrorView {
  title: string;
  message: string;
  technical: string;
}

export function describeError(message: string, status?: number): ErrorView {
  const technical = status ? `HTTP ${status}: ${message}` : message;
  if (status === undefined && /could not be reached/i.test(message)) {
    return {
      title: "SCOPE could not reach its server",
      message: "Check your connection, then try again. If this continues, the service may be restarting.",
      technical,
    };
  }
  if (status === 503) {
    return {
      title: "The service is starting up",
      message: "The query engine is not ready yet. Wait a moment, then try again.",
      technical,
    };
  }
  if (status !== undefined && status >= 400 && status < 500) {
    return {
      title: "This query could not be run",
      message: "The server rejected the request. Check the query fields, then try again.",
      technical,
    };
  }
  return {
    title: "The query failed on the server",
    message:
      "Searching the knowledge graph failed. Try again; if it keeps failing, a backing service may be down.",
    technical,
  };
}
