export function isChannelConfirmed(state: string): boolean {
  return ["created", "reused", "synced"].includes(state);
}
