import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

describe("apiRequest", () => {
  beforeEach(() => {
    vi.resetModules();
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://api.example.test/");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("sends credentials and returns parsed JSON", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ status: "ok" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const { apiRequest } = await import("@/lib/api");

    await expect(apiRequest<{ status: string }>("/api/health")).resolves.toEqual({
      status: "ok",
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "https://api.example.test/api/health",
      expect.objectContaining({ credentials: "include" }),
    );
  });

  it("preserves safe API errors and status codes", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ error: "Please sign in to continue." }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    const { ApiError, apiRequest } = await import("@/lib/api");

    await expect(apiRequest("/api/lists")).rejects.toMatchObject({
      name: ApiError.name,
      message: "Please sign in to continue.",
      status: 401,
    });
  });

  it("exposes structured database outages as safe retryable API errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            success: false,
            error: {
              code: "DATABASE_UNAVAILABLE",
              message: "We're having trouble connecting to our database. Please try again shortly.",
            },
          }),
          { status: 503, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    const { ApiError, apiRequest } = await import("@/lib/api");

    await expect(apiRequest("/api/lists")).rejects.toMatchObject({
      name: ApiError.name,
      code: "DATABASE_UNAVAILABLE",
      status: 503,
      message: "We're having trouble connecting to our database. Please try again shortly.",
    });
  });
});
