import type { ReactNode } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AuthForm from "@/components/AuthForm";

const mocks = vi.hoisted(() => ({
  apiRequest: vi.fn(),
  replace: vi.fn(),
  refresh: vi.fn(),
}));

vi.mock("@/lib/api", () => ({ apiRequest: mocks.apiRequest }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mocks.replace, refresh: mocks.refresh }),
}));
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

describe("AuthForm", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("submits login and navigates after success", async () => {
    const user = userEvent.setup();
    mocks.apiRequest.mockResolvedValue({});
    render(<AuthForm mode="login" />);

    await user.type(screen.getByLabelText("Email address"), "person@example.com");
    await user.type(screen.getByLabelText(/^Password/), "correct-password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => expect(mocks.replace).toHaveBeenCalledWith("/"));
    expect(mocks.apiRequest).toHaveBeenCalledWith("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email: "person@example.com", password: "correct-password" }),
    });
  });

  it("shows a server validation error without navigating", async () => {
    const user = userEvent.setup();
    mocks.apiRequest.mockRejectedValue(new Error("An account with this email already exists."));
    render(<AuthForm mode="signup" />);

    await user.type(screen.getByLabelText("Email address"), "person@example.com");
    await user.type(screen.getByLabelText(/^Password/), "correct-password");
    await user.click(screen.getByRole("button", { name: "Create account" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "An account with this email already exists.",
    );
    expect(mocks.replace).not.toHaveBeenCalled();
  });

  it("renders only configured federated sign-in providers", async () => {
    mocks.apiRequest.mockResolvedValue({ providers: ["google", "github", "other"] });
    render(<AuthForm mode="login" />);

    expect(await screen.findByRole("button", { name: "Continue with Google" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Continue with GitHub" })).toBeVisible();
    expect(screen.queryByRole("button", { name: /Continue with other/ })).not.toBeInTheDocument();
  });

  it("clears token-bearing return targets from the URL and preserves them when switching forms", () => {
    const destination = "/accept-invitation?token=invite-secret";
    window.history.replaceState(
      {},
      "",
      `/login?next=${encodeURIComponent(destination)}`,
    );

    render(<AuthForm mode="login" returnTo={destination} />);

    expect(window.location.search).toBe("");
    expect(screen.getByRole("link", { name: "Create an account" })).toHaveAttribute(
      "href",
      `/signup?next=${encodeURIComponent(destination)}`,
    );
  });
});
