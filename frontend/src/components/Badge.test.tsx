import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { PermissionBadge, StatusPill, statusTone } from "./Badge";

describe("StatusPill", () => {
  it.each([
    ["completed", "ok"],
    ["running", "info"],
    ["waiting_approval", "warn"],
    ["failed", "danger"],
    ["paused", "violet"],
    ["interrupted", "orange"],
    ["cancelled", "neutral"],
  ])("%s → %s tone", (status, tone) => {
    render(<StatusPill status={status} />);
    const pill = screen.getByRole("status");
    expect(pill).toHaveAttribute("data-tone", tone);
    expect(pill).toHaveTextContent(status.replace(/_/g, " "));
  });

  it("handles missing status", () => {
    render(<StatusPill status={undefined} />);
    expect(screen.getByRole("status")).toHaveTextContent("unknown");
  });

  it("maps step and approval statuses", () => {
    expect(statusTone("succeeded")).toBe("ok");
    expect(statusTone("awaiting_approval")).toBe("warn");
    expect(statusTone("denied")).toBe("danger");
    expect(statusTone("something-new")).toBe("neutral");
  });

  it("renders permission badges", () => {
    render(<PermissionBadge permission="sensitive" />);
    expect(screen.getByText("SENSITIVE")).toBeInTheDocument();
  });
});
