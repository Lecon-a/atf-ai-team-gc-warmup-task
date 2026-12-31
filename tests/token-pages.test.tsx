import { render, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import InvitationForm from "@/components/InvitationForm";
import { ResetPasswordForm } from "@/components/PasswordRecoveryForm";

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }));
vi.mock("@/lib/api", () => ({ apiRequest: mocks.apiRequest }));

describe("token bearing pages", () => {
  beforeEach(() => {
    window.history.replaceState({}, "", "/");
    vi.clearAllMocks();
  });

  it("removes invitation tokens from the address bar while retaining acceptance state", async () => {
    window.history.replaceState({}, "", "/accept-invitation?token=invite-secret");
    mocks.apiRequest.mockResolvedValue({
      invitation: {
        listName: "Shared list",
        email: "person@example.com",
        role: "viewer",
        expiresAt: "2030-01-01T00:00:00Z",
      },
    });

    render(<InvitationForm token="invite-secret" />);

    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalled());
    expect(window.location.search).toBe("");
  });

  it("removes password reset tokens from the address bar", () => {
    window.history.replaceState({}, "", "/reset-password?token=reset-secret");

    render(<ResetPasswordForm token="reset-secret" />);

    expect(window.location.search).toBe("");
  });
});
