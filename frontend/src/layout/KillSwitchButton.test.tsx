import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { KillSwitchButton } from "./KillSwitchButton";
import { system } from "../test/fixtures";
import { apiError, mockFetch, networkDown, renderApp } from "../test/utils";

describe("KillSwitchButton", () => {
  it("engages with one click and then offers release with confirmation", async () => {
    let engaged = false;
    const ks = () => ({ engaged, reason: engaged ? "Emergency stop from console" : null, since: engaged ? "2026-12-14T12:00:00Z" : null });
    const f = mockFetch({
      "/api/system/status": () => system({ killswitch: ks() }),
      "POST /api/safety/emergency-stop": () => {
        engaged = true;
        return { killswitch: ks(), cancelled_tasks: ["t1"] };
      },
      "POST /api/safety/release": () => {
        engaged = false;
        return { killswitch: ks() };
      },
    });
    renderApp(<KillSwitchButton />);
    const stop = await screen.findByRole("button", { name: /emergency stop/i });
    await userEvent.click(stop);
    await waitFor(() => expect(f.mock.calls.some(([u, i]) => String(u).endsWith("/api/safety/emergency-stop") && i?.method === "POST")).toBe(true));
    const release = await screen.findByRole("button", { name: /release emergency stop/i });
    await userEvent.click(release);
    const dialog = await screen.findByRole("dialog", { name: /release emergency stop/i });
    expect(dialog).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^release$/i }));
    await waitFor(() => expect(f.mock.calls.some(([u]) => String(u).endsWith("/api/safety/release"))).toBe(true));
    expect(await screen.findByRole("button", { name: /emergency stop/i })).toBeInTheDocument();
  });

  it("shows engaged state from the backend", async () => {
    mockFetch({ "/api/system/status": system({ killswitch: { engaged: true, reason: "manual", since: null } }) });
    renderApp(<KillSwitchButton />);
    expect(await screen.findByRole("button", { name: /release emergency stop/i })).toBeInTheDocument();
  });

  it("stays usable and reports errors when the backend is down", async () => {
    networkDown();
    renderApp(<KillSwitchButton />);
    const stop = screen.getByRole("button", { name: /emergency stop/i });
    expect(stop).toBeEnabled();
    await userEvent.click(stop);
    expect(await screen.findByRole("alert")).toHaveTextContent(/stop failed/i);
  });

  it("surfaces API errors", async () => {
    mockFetch({
      "/api/system/status": system(),
      "POST /api/safety/emergency-stop": apiError(401, "unauthorized", "Missing token"),
    });
    renderApp(<KillSwitchButton />);
    await userEvent.click(await screen.findByRole("button", { name: /emergency stop/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Missing token");
  });
});
