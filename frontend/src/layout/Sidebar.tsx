import { NavLink } from "react-router";
import { Brain, Cpu, LayoutDashboard, Monitor, Settings, Shield, Sparkles, Wrench } from "lucide-react";
import { useEvents } from "../features/events/EventProvider";
import { cn } from "../lib/cn";

const NAV = [
  { to: "/", label: "Command Center", icon: LayoutDashboard, end: true },
  { to: "/live", label: "Live View", icon: Monitor },
  { to: "/memory", label: "Memory", icon: Brain },
  { to: "/skills", label: "Skills", icon: Sparkles },
  { to: "/tools", label: "Tools", icon: Wrench },
  { to: "/models", label: "Models", icon: Cpu },
  { to: "/safety", label: "Safety", icon: Shield },
];

export function Sidebar() {
  const { serverVersion } = useEvents();
  return (
    <nav aria-label="Main" className="flex w-[200px] shrink-0 flex-col border-r border-line bg-surface">
      <div className="flex h-12 items-center gap-2 border-b border-line px-4">
        <svg viewBox="0 0 32 32" className="size-5" aria-hidden>
          <circle cx="16" cy="16" r="11" fill="none" stroke="var(--accent)" strokeWidth="3" />
          <circle cx="16" cy="16" r="4" fill="var(--accent)" />
        </svg>
        <span className="text-[13px] font-semibold tracking-tight">AURA</span>
        <span className="text-[11px] text-subtle">console</span>
      </div>
      <ul className="flex-1 space-y-0.5 p-2">
        {NAV.map(({ to, label, icon: Icon, end }) => (
          <li key={to}>
            <NavLink
              to={to}
              end={end}
              className={({ isActive }) =>
                cn(
                  "flex h-8 items-center gap-2.5 rounded-md px-2.5 text-[13px] transition-colors",
                  isActive ? "bg-raised font-medium text-fg" : "text-muted hover:bg-raised/60 hover:text-fg",
                )
              }
            >
              {({ isActive }) => (
                <>
                  <Icon className={cn("size-4", isActive ? "text-accent" : "")} aria-hidden />
                  {label}
                </>
              )}
            </NavLink>
          </li>
        ))}
      </ul>
      <div className="border-t border-line p-2">
        <NavLink
          to="/settings"
          className={({ isActive }) =>
            cn(
              "flex h-8 items-center gap-2.5 rounded-md px-2.5 text-[13px]",
              isActive ? "bg-raised text-fg" : "text-muted hover:bg-raised/60 hover:text-fg",
            )
          }
        >
          <Settings className="size-4" aria-hidden />
          Settings
        </NavLink>
        <p className="px-2.5 pt-2 font-mono text-[10px] text-subtle">{serverVersion ? `backend v${serverVersion}` : "backend: not connected"}</p>
      </div>
    </nav>
  );
}
