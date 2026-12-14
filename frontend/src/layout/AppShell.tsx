import { useCallback, useState } from "react";
import { Outlet } from "react-router";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";
import { ApprovalToaster } from "../features/approvals/ApprovalToaster";
import { ApprovalDrawer } from "../features/approvals/ApprovalDrawer";
import { useTheme } from "../hooks/useTheme";

export function AppShell() {
  const [theme, toggleTheme] = useTheme();
  const [drawer, setDrawer] = useState(false);
  const close = useCallback(() => setDrawer(false), []);
  return (
    <div className="flex h-full min-w-[1024px]">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded focus:bg-accent focus:px-3 focus:py-1 focus:text-accent-fg">
        Skip to content
      </a>
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar theme={theme} onToggleTheme={toggleTheme} onOpenApprovals={() => setDrawer(true)} />
        <main id="main" className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto max-w-[1440px] px-6 py-5">
            <Outlet />
          </div>
        </main>
      </div>
      <ApprovalToaster />
      <ApprovalDrawer open={drawer} onClose={close} />
    </div>
  );
}
