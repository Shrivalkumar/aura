import type { ReactNode } from "react";
import { Route, Routes } from "react-router";
import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { AppShell } from "./layout/AppShell";
import { EventProvider } from "./features/events/EventProvider";
import { CommandCenterPage } from "./pages/CommandCenterPage";
import { LivePage } from "./pages/LivePage";
import { TaskPage } from "./pages/TaskPage";
import { MemoryPage } from "./pages/MemoryPage";
import { SkillsPage } from "./pages/SkillsPage";
import { ToolsPage } from "./pages/ToolsPage";
import { ModelsPage } from "./pages/ModelsPage";
import { SafetyPage } from "./pages/SafetyPage";
import { SettingsPage } from "./pages/SettingsPage";
import { NotFoundPage } from "./pages/NotFoundPage";

export function Providers({
  client,
  children,
  WebSocketImpl,
  streamEnabled = true,
}: {
  client: QueryClient;
  children: ReactNode;
  WebSocketImpl?: typeof WebSocket;
  streamEnabled?: boolean;
}) {
  return (
    <QueryClientProvider client={client}>
      <EventProvider WebSocketImpl={WebSocketImpl} enabled={streamEnabled}>
        {children}
      </EventProvider>
    </QueryClientProvider>
  );
}

export function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<CommandCenterPage />} />
        <Route path="live/:taskId?" element={<LivePage />} />
        <Route path="tasks/:id" element={<TaskPage />} />
        <Route path="memory" element={<MemoryPage />} />
        <Route path="skills" element={<SkillsPage />} />
        <Route path="tools" element={<ToolsPage />} />
        <Route path="models" element={<ModelsPage />} />
        <Route path="safety" element={<SafetyPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
