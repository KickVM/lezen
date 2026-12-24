/** Ingelogde apparaten (Instellingen › Account). Puur, zodat node-tests het kunnen controleren. */

export type DeviceSession = {
  id: string;
  device: string | null;
  method: string | null;
  created_at: string | null;
  last_seen_at: string | null;
  current: boolean;
};

/** Naam van een sessie in de lijst; oudere sessies hebben geen apparaatlabel. */
export function sessionName(session: Pick<DeviceSession, "device" | "current">): string {
  if (session.device) return session.device;
  return session.current ? "Dit apparaat" : "Onbekend apparaat";
}

/** Hoe er is ingelogd, voor de tweede regel. */
export function sessionMethod(method: string | null): string {
  if (method === "start") return "via Bonkbox Start";
  if (method === "password") return "met wachtwoord";
  return "";
}

/** Aantal andere apparaten in de lijst. */
export function otherSessions(items: Pick<DeviceSession, "current">[]): number {
  return items.filter((item) => !item.current).length;
}
