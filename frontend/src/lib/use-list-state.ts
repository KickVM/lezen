"use client";
import { useCallback, useEffect, useRef } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

/**
 * Lijststatus in de URL (zoekterm, tabblad, bron). Gebruik binnen een
 * <Suspense>-grens, omdat useSearchParams() dat vereist voor `next build`.
 * Geeft [waarden, setAll, setEén]. Lege waarden en standaardwaarden verdwijnen uit het adres.
 */
export function useListState<K extends string>(
  keys: readonly K[],
  defaults: Partial<Record<K, string>> = {},
) {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const queryRef = useRef(params.toString());
  const keysRef = useRef(keys);
  const defaultsRef = useRef(defaults);
  useEffect(() => {
    queryRef.current = params.toString();
  });

  const state = {} as Record<K, string | undefined>;
  for (const key of keys) state[key] = params.get(key) ?? defaults[key] ?? undefined;

  const setAll = useCallback(
    (changes: Partial<Record<K, string>>) => {
      const next = new URLSearchParams(queryRef.current);
      for (const key of keysRef.current) {
        if (!(key in changes)) continue;
        const value = changes[key];
        if (!value || value === defaultsRef.current[key]) next.delete(key);
        else next.set(key, value);
      }
      const query = next.toString();
      if (query === queryRef.current) return;
      queryRef.current = query;
      router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    },
    [router, pathname],
  );
  const set = useCallback((key: K, value: string) => setAll({ [key]: value } as Partial<Record<K, string>>), [setAll]);
  return [state, setAll, set] as const;
}

/** Onthoudt de scrollpositie per lijst (sessionStorage) en herstelt die zodra `ready`. */
export function useScrollMemory(key: string, ready: boolean) {
  const storageKey = `lezen-scroll:${key}`;
  const restored = useRef(false);
  useEffect(() => {
    if (!ready || restored.current) return;
    restored.current = true;
    try {
      const saved = Number(sessionStorage.getItem(storageKey));
      if (saved > 0) window.scrollTo({ top: saved });
    } catch {
      /* opslag niet beschikbaar */
    }
  }, [ready, storageKey]);
  useEffect(() => {
    let frame = 0;
    const save = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        try {
          sessionStorage.setItem(storageKey, String(Math.round(window.scrollY)));
        } catch {
          /* opslag niet beschikbaar */
        }
      });
    };
    window.addEventListener("scroll", save, { passive: true });
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", save);
    };
  }, [storageKey]);
}
