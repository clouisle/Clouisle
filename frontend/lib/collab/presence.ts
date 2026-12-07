export interface CollabUser {
  id: string
  name: string
  color: string
}

const PRESENCE_COLORS = [
  '#2563eb',
  '#16a34a',
  '#d97706',
  '#dc2626',
  '#7c3aed',
  '#0891b2',
  '#db2777',
  '#65a30d',
] as const

export function colorForUser(userId: string): string {
  let hash = 0
  for (let index = 0; index < userId.length; index += 1) {
    hash = (hash * 31 + userId.charCodeAt(index)) | 0
  }
  return PRESENCE_COLORS[Math.abs(hash) % PRESENCE_COLORS.length]
}

export function usersFromAwareness(
  states: Map<number, Record<string, unknown>>,
): CollabUser[] {
  const users = new Map<string, CollabUser>()
  for (const state of states.values()) {
    const info = state.user
    if (!info || typeof info !== 'object') continue
    const { id, name, color } = info as Record<string, unknown>
    if (typeof name !== 'string' || !name) continue
    const userId = typeof id === 'string' && id ? id : name
    users.set(userId, {
      id: userId,
      name,
      color: typeof color === 'string' && color ? color : '#64748b',
    })
  }
  return [...users.values()].sort((left, right) => left.id.localeCompare(right.id))
}
