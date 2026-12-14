import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { ApprovalCard } from "./ApprovalCard";
import { ApprovalToaster } from "./ApprovalToaster";
import { approval } from "../../test/fixtures";
import { apiError, FakeWebSocket, mockFetch, renderApp } from "../../test/utils";

describe("ApprovalCard", () => {
  it("denies with a note", async () => {
    const f = mockFetch({ "POST /api/approvals/ap-1/decide": approval({ status: "denied" }) });
    renderApp(<ApprovalCard approval={approval({ permissions: ["WRITE", "SENSITIVE"] })} />);
    expect(screen.getByText("fs.write_file")).toBeInTheDocument();
    expect(screen.getByText("SENSITIVE")).toBeInTheDocument();
    expect(screen.getByText("Writes a file in the workspace")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Decision note"), "not now");
    await userEvent.click(screen.getByRole("button", { name: /deny/i }));
    await waitFor(() => expect(f).toHaveBeenCalled());
    const call = f.mock.calls.find(([u]) => String(u).includes("/decide"))!;
    expect(JSON.parse(call[1]!.body as string)).toEqual({ approved: false, note: "not now" });
  });

  it("shows the error when the decision fails", async () => {
    mockFetch({ "POST /api/approvals/ap-1/decide": apiError(409, "conflict", "Approval already decided") });
    renderApp(<ApprovalCard approval={approval()} />);
    await userEvent.click(screen.getByRole("button", { name: /approve/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Approval already decided");
  });

  it("tolerates missing fields", () => {
    mockFetch({});
    renderApp(<ApprovalCard approval={{ id: "x" } as never} />);
    expect(screen.getByText("unknown tool")).toBeInTheDocument();
  });
});

describe("global approval toast", () => {
  beforeEach(() => FakeWebSocket.reset());

  it("appears on approval.requested and approves from anywhere", async () => {
    const f = mockFetch({
      "/api/approvals": [],
      "POST /api/approvals/ap-1/decide": approval({ status: "approved" }),
    });
    renderApp(<ApprovalToaster />, { ws: true });
    expect(screen.queryByText("Approval needed")).not.toBeInTheDocument();
    act(() => FakeWebSocket.last().open());
    act(() => FakeWebSocket.last().emit({ seq: 1, type: "approval.requested", task_id: "task-1", ts: "2026-12-14T12:00:00Z", data: { approval: approval() } }));
    expect(await screen.findByText("Approval needed")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /approve/i }));
    await waitFor(() => expect(screen.queryByText("Approval needed")).not.toBeInTheDocument());
    const call = f.mock.calls.find(([u]) => String(u).includes("/decide"))!;
    expect(JSON.parse(call[1]!.body as string)).toEqual({ approved: true });
  });

  it("disappears when the approval is decided elsewhere", async () => {
    mockFetch({ "/api/approvals": [] });
    renderApp(<ApprovalToaster />, { ws: true });
    act(() => FakeWebSocket.last().open());
    act(() => FakeWebSocket.last().emit({ seq: 1, type: "approval.requested", task_id: null, ts: "x", data: { approval: approval() } }));
    expect(await screen.findByText("Approval needed")).toBeInTheDocument();
    act(() => FakeWebSocket.last().emit({ seq: 2, type: "approval.decided", task_id: null, ts: "x", data: { approval: approval({ status: "denied" }) } }));
    await waitFor(() => expect(screen.queryByText("Approval needed")).not.toBeInTheDocument());
  });
});
