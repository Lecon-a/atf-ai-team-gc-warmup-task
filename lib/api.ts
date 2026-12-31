const API_BASE = (
  process.env.NEXT_PUBLIC_API_URL ||
  (process.env.NODE_ENV === "development" ? "http://localhost:5001" : "")
).replace(/\/$/, "");

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string) {
    super(message);
    this.name = "ApiError";
  }
}

export function apiUrl(path: string) {
  if (!API_BASE) {
    throw new Error("NEXT_PUBLIC_API_URL is not configured.");
  }
  return `${API_BASE}${path.startsWith("/") ? path : `/${path}`}`;
}

export async function apiRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (!headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const url = apiUrl(path);
  let response: Response;
  try {
    response = await fetch(url, {
      ...options,
      credentials: "include",
      headers,
    });
  } catch {
    throw new Error("Unable to reach Donezo. Check your connection and try again.");
  }

  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const errorBody =
      typeof body === "object" && body !== null && "error" in body ? body.error : null;
    const structuredError =
      typeof errorBody === "object" && errorBody !== null ? errorBody : null;
    const message =
      typeof errorBody === "string"
        ? errorBody
        : structuredError && "message" in structuredError && typeof structuredError.message === "string"
          ? structuredError.message
        : "The request could not be completed.";
    const code =
      structuredError && "code" in structuredError && typeof structuredError.code === "string"
        ? structuredError.code
        : undefined;
    throw new ApiError(message, response.status, code);
  }
  return body as T;
}
