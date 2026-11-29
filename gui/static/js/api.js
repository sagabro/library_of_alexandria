// Talking to the server.

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

function explain(data) {
  if (typeof data?.detail === "string") return data.detail;
  if (Array.isArray(data?.detail)) {
    return data.detail.map((problem) => `${problem.loc?.at(-1)}: ${problem.msg}`).join("; ");
  }
  return null;
}

export async function api(path, { method = "GET", body, signal } = {}) {
  let response;
  try {
    response = await fetch(path, {
      method,
      signal,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError("Cannot reach the library server. Is it still running?", 0);
  }
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(explain(data) || `The request failed (${response.status}).`, response.status);
  return data;
}

let counts = null;

/** Library-wide counts, fetched once and again after a change. */
export function summary() {
  counts ??= api("/api/summary").catch((error) => {
    counts = null;
    throw error;
  });
  return counts;
}

export function invalidate() {
  counts = null;
}
