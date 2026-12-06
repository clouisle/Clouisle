'use client'

/**
 * Deletion policy for an agent result block.
 *
 * Removing a running block without cancelling the task would leave an
 * invisible run, so a running block may only be deleted after a confirmed
 * cancel. Viewers who cannot manage the task may not delete a running block at
 * all. Terminal results can be removed after confirmation.
 */

export type AgentTaskDeleteDecision = 'confirm' | 'delete' | 'blocked'

export function agentTaskDeleteDecision(input: {
  status: string | undefined
  canManage: boolean
  confirmed: boolean
}): AgentTaskDeleteDecision {
  if (!input.confirmed) return 'confirm'
  const active =
    input.status === 'queued' ||
    input.status === 'running' ||
    input.status === 'waiting_input' ||
    input.status === 'waiting_approval' ||
    input.status === 'cancelling'
  if (!active) return 'delete'
  return input.canManage ? 'delete' : 'blocked'
}
