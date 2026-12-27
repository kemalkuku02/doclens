import { createContext, useContext } from 'react'
import type { Account } from '../api/client'
export interface WorkspaceState {
  actor: Account
  notify: (text: string) => void
  importOrder: () => void
}
export const WorkspaceContext = createContext<WorkspaceState | null>(null)
export function useWorkspace() {
  const context = useContext(WorkspaceContext)
  if (!context) throw new Error('Войдите в DocLens')
  return context
}
