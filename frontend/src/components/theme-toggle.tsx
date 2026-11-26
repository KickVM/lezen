"use client";
import { useSyncExternalStore } from "react";
import { Monitor, Moon, Sun } from "lucide-react";
import { applyTheme, readTheme, subscribeTheme, type Theme } from "@/lib/theme";

const OPTIONS: { value: Theme; label: string; Icon: typeof Sun }[] = [
  { value: "light", label: "Licht", Icon: Sun },
  { value: "dark", label: "Donker", Icon: Moon },
  { value: "system", label: "Systeem", Icon: Monitor },
];

/** Kiezen tussen licht, donker en het systeemthema. `compact` toont alleen pictogrammen. */
export function ThemeToggle({ compact = false }: { compact?: boolean }) {
  const theme = useSyncExternalStore(subscribeTheme, readTheme, () => "system" as Theme);
  return (
    <div className="theme-toggle" role="radiogroup" aria-label="Thema">
      {OPTIONS.map(({ value, label, Icon }) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={theme === value}
          aria-label={compact ? label : undefined}
          title={compact ? label : undefined}
          onClick={() => applyTheme(value)}
        >
          <Icon size={16} aria-hidden="true" />
          {!compact && label}
        </button>
      ))}
    </div>
  );
}
